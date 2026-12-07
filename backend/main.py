"""树脂冷铸模具台 FastAPI 入口。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import actions_svc, estimate_slips, metrics_svc, ops_manual, ref_catalog, reports_svc
from backend.casting import jobs as job_svc
from backend.config import APP_TITLE, APP_VERSION, static_root
from backend.cure import bays as bay_svc
from backend.cure import telemetry as cure_telemetry
from backend.db import bootstrap, connect
from backend.inventory import pails as pail_svc
from backend.portal import auth
from backend.qa import hardness as qa_svc
from backend.rules import RuleError

# 注册开切空桩
import backend.open_cuts.dual_lane_bay_race  # noqa: F401
import backend.open_cuts.dual_lane_mold_race  # noqa: F401
import backend.open_cuts.archive_lock_ratio  # noqa: F401
import backend.open_cuts.clamp_before_weight  # noqa: F401
import backend.open_cuts.demold_check_next_mold  # noqa: F401
import backend.open_cuts.empty_scale_no_estimate  # noqa: F401
import backend.open_cuts.hardness_before_release  # noqa: F401
import backend.open_cuts.no_prefill_hardness  # noqa: F401
import backend.open_cuts.pail_recipe_mismatch  # noqa: F401
import backend.open_cuts.pour_return_same_pen  # noqa: F401
import backend.open_cuts.probe_ok_before_cure_timer  # noqa: F401
import backend.open_cuts.release_dual_stamp  # noqa: F401
import backend.open_cuts.trial_batch_retail_tag  # noqa: F401
import backend.open_cuts.vacuum_gate_pour  # noqa: F401
import backend.open_cuts.wrong_pour_scrap_or_shadow  # noqa: F401

_conn: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    """启动期/健康检查用的进程级连接（会触发建库与种子）。"""
    global _conn
    if _conn is None:
        _conn = bootstrap()
    return _conn


def get_db() -> sqlite3.Connection:
    """每请求一个独立连接：并发写请求各自持有连接，

    由动作写口内的 BEGIN IMMEDIATE 与 SQLite busy_timeout 串行化，
    避免共享单连接在多线程下交错，也让争用测试/双请求脚本打到真实锁。
    """
    db = connect()
    try:
        yield db
    finally:
        db.close()


app = FastAPI(title=APP_TITLE, version=APP_VERSION)


@app.on_event("startup")
def _startup() -> None:
    conn()


def _token(authorization: str | None = None, x_token: str | None = None) -> str | None:
    if x_token:
        return x_token
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return None


def _user(authorization: str | None = None, x_token: str | None = None, write: bool = False):
    try:
        return auth.require(_token(authorization, x_token), write=write)
    except PermissionError as e:
        raise HTTPException(401, str(e)) from e


@app.exception_handler(RuleError)
async def _rule_err(_: Request, exc: RuleError):
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.exception_handler(PermissionError)
async def _perm_err(_: Request, exc: PermissionError):
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=401)


class LoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def api_login(body: LoginBody):
    try:
        return {"ok": True, **auth.login(conn(), body.username, body.password)}
    except PermissionError as e:
        raise HTTPException(401, str(e)) from e


@app.post("/api/logout")
def api_logout(
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    auth.logout(_token(authorization, x_token))
    return {"ok": True}


@app.get("/api/me")
def api_me(authorization: str | None = Header(None), x_token: str | None = Header(None)):
    u = auth.current(_token(authorization, x_token))
    if not u:
        raise HTTPException(401, "未登录")
    return {"ok": True, "user": u}


@app.get("/api/health")
def api_health(db: sqlite3.Connection = Depends(get_db)):
    jobs = db.execute("SELECT COUNT(*) FROM casting_jobs").fetchone()[0]
    molds = db.execute("SELECT COUNT(*) FROM molds").fetchone()[0]
    return {"ok": True, "jobs": jobs, "molds": molds}


@app.get("/api/metrics/summary")
def api_metrics_summary(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    _user(authorization, x_token)
    return metrics_svc.summary(db)


@app.get("/api/jobs")
def api_jobs(
    status: str | None = None,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    _user(authorization, x_token)
    items = job_svc.list_jobs(db, status=status)
    return {"ok": True, "items": items}


@app.get("/api/jobs/{job_id}")
def api_job_detail(
    job_id: int,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    _user(authorization, x_token)
    job = job_svc.get_job(db, job_id)
    tl = job_svc.timeline(db, job_id)
    slips = estimate_slips.list_slips(db, job_id=job_id)
    attempts = db.execute(
        "SELECT * FROM scale_read_attempts WHERE job_id = ? ORDER BY id", (job_id,)
    ).fetchall()
    return {
        "ok": True,
        "job": job,
        "timeline": tl,
        "estimate_slips": slips,
        "scale_attempts": [{k: a[k] for k in a.keys()} for a in attempts],
    }


class DraftJobBody(BaseModel):
    job_code: str
    mold_id: int
    recipe_id: int
    pail_id: int | None = None
    is_trial: bool = False
    note: str = ""


@app.post("/api/jobs/draft")
def api_jobs_draft(
    body: DraftJobBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    job = job_svc.create_draft_job(
        db,
        job_code=body.job_code,
        mold_id=body.mold_id,
        recipe_id=body.recipe_id,
        pail_id=body.pail_id,
        is_trial=body.is_trial,
        operator=user["username"],
        note=body.note,
    )
    return {"ok": True, "job": job}


class ClaimMoldBody(BaseModel):
    mold_id: int
    job_id: int
    lane: str = Field(default="A", max_length=8)


@app.post("/api/actions/claim-mold")
def api_claim_mold(
    body: ClaimMoldBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    actions_svc.pre_demold_gate_for_next(db, body.mold_id, user["username"])
    result = actions_svc.claim_mold(
        db,
        mold_id=body.mold_id,
        job_id=body.job_id,
        lane=body.lane,
        operator=user["username"],
    )
    return {"ok": True, **result}


class PourBody(BaseModel):
    job_id: int
    vacuum_kpa: float
    clamp_ok: bool = True


@app.post("/api/actions/pour")
def api_pour(
    body: PourBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    job = actions_svc.start_pour(
        db,
        job_id=body.job_id,
        vacuum_kpa=body.vacuum_kpa,
        clamp_ok=body.clamp_ok,
        operator=user["username"],
    )
    return {"ok": True, "job": job}


class PourWeightBody(BaseModel):
    job_id: int
    # 兼容旧口径：直接给正的实称克数（视为地磅回传）
    pour_weight_g: float | None = None
    # resincast-05 称重入口的显式空读/回传/估算字段
    scale_reading_g: float | None = None
    screen_blank: bool = False
    estimate_g: float | None = None
    estimate_source: str = ""
    return_weight_g: float | None = None
    same_pen: bool = True


@app.post("/api/actions/pour-weight")
def api_pour_weight(
    body: PourWeightBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    job = actions_svc.record_pour_weight(
        db,
        job_id=body.job_id,
        pour_weight_g=body.pour_weight_g,
        return_weight_g=body.return_weight_g,
        operator=user["username"],
        same_pen=body.same_pen,
        scale_reading_g=body.scale_reading_g,
        screen_blank=body.screen_blank,
        estimate_g=body.estimate_g,
        estimate_source=body.estimate_source,
    )
    return {"ok": True, "job": job}


class EstimateSlipBody(BaseModel):
    job_id: int
    estimate_g: float
    source_label: str = ""
    slip_code: str | None = None
    note: str = ""


@app.post("/api/actions/estimate-slip")
def api_save_estimate_slip(
    body: EstimateSlipBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    """把估算克数存进影子估算条（永不进正式重量、永不扣余量）。"""
    user = _user(authorization, x_token, write=True)
    slip = estimate_slips.save_shadow_slip(
        db,
        job_id=body.job_id,
        estimate_g=body.estimate_g,
        source_label=body.source_label,
        slip_code=body.slip_code,
        note=body.note,
        operator=user["username"],
    )
    return {"ok": True, "slip": slip}


@app.get("/api/estimate-slips")
def api_list_estimate_slips(
    job_id: int | None = None,
    status: str | None = None,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    _user(authorization, x_token)
    return {"ok": True, "items": estimate_slips.list_slips(db, job_id=job_id, status=status)}


class VoidSlipBody(BaseModel):
    reason: str = ""


@app.post("/api/actions/estimate-slip/{slip_id}/void")
def api_void_estimate_slip(
    slip_id: int,
    body: VoidSlipBody | None = None,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    reason = body.reason if body else ""
    slip = estimate_slips.void_slip(db, slip_id, operator=user["username"], reason=reason)
    return {"ok": True, "slip": slip}


class CureBody(BaseModel):
    job_id: int
    bay_id: int


@app.post("/api/actions/enter-cure")
def api_enter_cure(
    body: CureBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    job = actions_svc.enter_curing(
        db, body.job_id, body.bay_id, user["username"]
    )
    return {"ok": True, "job": job}


@app.post("/api/actions/enter-demold/{job_id}")
def api_enter_demold(
    job_id: int,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    job = actions_svc.enter_demold(db, job_id, user["username"])
    return {"ok": True, "job": job}


@app.get("/api/qa/samples")
def api_qa_samples(
    job_id: int | None = None,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    _user(authorization, x_token)
    items = qa_svc.list_samples(db, job_id=job_id)
    return {"ok": True, "items": items}


class SampleBody(BaseModel):
    sample_code: str
    job_id: int


@app.post("/api/qa/samples")
def api_qa_take_sample(
    body: SampleBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    item = qa_svc.take_sample(
        db,
        sample_code=body.sample_code,
        job_id=body.job_id,
        operator=user["username"],
    )
    return {"ok": True, "item": item}


class SampleResultBody(BaseModel):
    sample_id: int
    shored_hb: float
    passed: bool


@app.post("/api/qa/samples/result")
def api_qa_sample_result(
    body: SampleResultBody,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    item = qa_svc.record_result(
        db,
        sample_id=body.sample_id,
        shored_hb=body.shored_hb,
        passed=body.passed,
        operator=user["username"],
    )
    return {"ok": True, "item": item}


@app.post("/api/qa/release/{job_id}")
def api_qa_release(
    job_id: int,
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None),
    x_token: str | None = Header(None),
):
    user = _user(authorization, x_token, write=True)
    job = qa_svc.try_mark_release(db, job_id, user["username"])
    return {"ok": True, "job": job}


@app.get("/api/cure/bays")
def api_bays(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    return {"ok": True, "items": bay_svc.list_bays(db)}


@app.get("/api/cure/telemetry")
def api_cure_telemetry(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    return {"ok": True, "items": cure_telemetry.all_live(db)}


@app.get("/api/inventory/pails")
def api_pails(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    return {
        "ok": True,
        "items": pail_svc.list_pails(db),
        "recipes": pail_svc.list_recipes(db),
    }


@app.get("/api/inventory/ledger")
def api_inventory_ledger(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    return {"ok": True, "items": pail_svc.list_ledger(db)}


@app.get("/api/molds")
def api_molds(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    rows = db.execute("SELECT * FROM molds ORDER BY mold_code").fetchall()
    items = [{k: r[k] for k in r.keys()} for r in rows]
    return {"ok": True, "items": items}


@app.get("/api/handbook")
def api_handbook(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    sections = ref_catalog.handbook_sections()
    for i, p in enumerate(ops_manual.chunk(12), start=1):
        sections.append({"id": f"ops-{i}", "title": f"班务口播 {i}", "body": p})
    return {"ok": True, "sections": sections}


@app.get("/api/reports/shift")
def api_reports_shift(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    return {"ok": True, "report": reports_svc.compose_shift_report(db)}


@app.get("/api/open-cuts")
def api_open_cuts(
    db: sqlite3.Connection = Depends(get_db),
    authorization: str | None = Header(None), x_token: str | None = Header(None)
):
    _user(authorization, x_token)
    from backend.open_cuts import CUT_HANDLERS, CUT_LABELS

    return {
        "ok": True,
        "cuts": [{"slug": k, "label": CUT_LABELS.get(k, k)} for k in CUT_HANDLERS],
    }


STATIC = static_root()
if STATIC.is_dir():
    app.mount("/assets", StaticFiles(directory=str(STATIC / "assets")), name="assets")
    if (STATIC / "js").is_dir():
        app.mount("/js", StaticFiles(directory=str(STATIC / "js")), name="js")


@app.get("/")
def index():
    index_path = STATIC / "index.html"
    if not index_path.is_file():
        raise HTTPException(404, "前端未构建")
    return FileResponse(index_path)


@app.get("/{full_path:path}")
def spa_fallback(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(404)
    return index()
