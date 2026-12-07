"""动作向 API：开浇注、占模具、状态推进。"""
from __future__ import annotations

import sqlite3
from typing import Any

from backend.casting import jobs as job_svc
from backend.config import (
    JOB_STATUS_CURING,
    JOB_STATUS_DEMOLD,
    JOB_STATUS_DRAFT,
    JOB_STATUS_POURING,
    JOB_STATUS_SCRAP,
    JOB_STATUS_SHADOW,
)
from backend.cure import bays as bay_svc
from backend.db import utc_now
from backend.inventory import pails as pail_svc
from backend.rules import RuleError, require_non_empty, require_positive
from backend import validators as vld
from backend.open_cuts import empty_scale_no_estimate as scale_cut
from backend import estimate_slips


def claim_mold(
    conn: sqlite3.Connection,
    *,
    mold_id: int,
    job_id: int,
    lane: str,
    operator: str,
) -> dict[str, Any]:
    lane_val = vld.lint_lane(require_non_empty(lane, "车道不能为空"))
    mold = conn.execute("SELECT * FROM molds WHERE id = ?", (mold_id,)).fetchone()
    if not mold:
        raise RuleError("模具不存在")
    job = job_svc.get_job(conn, job_id)
    if int(job["mold_id"]) != int(mold_id):
        raise RuleError("工单与模具不匹配")
    active = conn.execute(
        """
        SELECT * FROM mold_claims
        WHERE mold_id = ? AND active = 1 AND job_id <> ?
        """,
        (mold_id, job_id),
    ).fetchone()
    if active:
        raise RuleError("同模具双路抢占用：已有活动占用")
    own = conn.execute(
        """
        SELECT * FROM mold_claims
        WHERE mold_id = ? AND job_id = ? AND active = 1
        """,
        (mold_id, job_id),
    ).fetchone()
    if own:
        return {"ok": True, "claim_id": own["id"], "message": "已占用"}
    now = utc_now()
    cur = conn.execute(
        """
        INSERT INTO mold_claims (mold_id, job_id, lane, claimed_by, claimed_at, active)
        VALUES (?,?,?,?,?,1)
        """,
        (mold_id, job_id, lane_val, operator, now),
    )
    conn.execute(
        "UPDATE molds SET status = '占用', last_job_id = ? WHERE id = ?",
        (job_id, mold_id),
    )
    job_svc.append_timeline(conn, job_id, "占模", f"模具 {mold['mold_code']} 车道 {lane_val}")
    conn.commit()
    return {"ok": True, "claim_id": cur.lastrowid}


def release_mold_claim(conn: sqlite3.Connection, job_id: int, operator: str) -> None:
    rows = conn.execute(
        "SELECT * FROM mold_claims WHERE job_id = ? AND active = 1", (job_id,)
    ).fetchall()
    if not rows:
        return
    now = utc_now()
    for row in rows:
        conn.execute(
            """
            UPDATE mold_claims SET active = 0, released_at = ? WHERE id = ?
            """,
            (now, row["id"]),
        )
        conn.execute(
            "UPDATE molds SET status = '空闲' WHERE id = ?", (row["mold_id"],)
        )
    job_svc.append_timeline(conn, job_id, "释模", "模具占用已释放")
    conn.commit()


def start_pour(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    vacuum_kpa: float,
    clamp_ok: bool,
    operator: str,
) -> dict[str, Any]:
    job = job_svc.get_job(conn, job_id)
    if job["status"] not in (JOB_STATUS_DRAFT, JOB_STATUS_POURING):
        raise RuleError("当前状态不允许开浇注")
    mold = conn.execute("SELECT * FROM molds WHERE id = ?", (job["mold_id"],)).fetchone()
    if not mold:
        raise RuleError("模具不存在")
    if not int(mold["vacuum_line_ok"]):
        raise RuleError("真空未达线禁开浇注")
    vac = vld.check_vacuum_reading(require_positive(vacuum_kpa, "真空度读数无效"))
    claim = conn.execute(
        "SELECT id FROM mold_claims WHERE job_id = ? AND active = 1", (job_id,)
    ).fetchone()
    if not claim:
        raise RuleError("须先占模具再开浇注")
    if not clamp_ok or not int(mold["clamp_sensor_ok"]):
        raise RuleError("模具未合模到位禁开浇注")
    now = utc_now()
    conn.execute(
        """
        UPDATE casting_jobs
        SET status = ?, vacuum_kpa = ?, clamp_ok = 1, updated_at = ?, operator = ?
        WHERE id = ?
        """,
        (JOB_STATUS_POURING, vac, now, operator, job_id),
    )
    job_svc.append_timeline(conn, job_id, "开浇注", f"真空 {vac} kPa")
    conn.commit()
    return job_svc.get_job(conn, job_id)


def record_pour_weight(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    pour_weight_g: float | None = None,
    return_weight_g: float | None = None,
    operator: str,
    same_pen: bool = True,
    scale_reading_g: float | None = None,
    screen_blank: bool = False,
    estimate_g: float | None = None,
    estimate_source: str = "",
) -> dict[str, Any]:
    """称重写口（resincast-05 主链路）。

    甲口径落地：空读判定与实称写入在同一 ``BEGIN IMMEDIATE`` 事务内完成，
    并发称重被 SQLite 写锁串行化。地磅屏幕空白/回传空白（None/0/负）时，
    无论是否递来昨日皮重估算，一律拒绝并回滚 —— 正式重量行零改、
    料桶余量不扣、不写正式称重时间线，只留 scale_read_attempts 审计。

    真实回传到达时：写正式重量（weight_verified=1, source=实称）、
    同事务按实称扣料桶、并把该工单的影子估算条原子升正
    （乙口径的唯一升正路径；估算值本身不被改标为实称）。
    """
    job = job_svc.get_job(conn, job_id)
    if job["status"] != JOB_STATUS_POURING:
        raise RuleError("仅浇注中可记重量")
    if not int(job["clamp_ok"]):
        raise RuleError("模具未合模到位禁记浇注重量")
    if int(job["archived"]):
        raise RuleError("浇注归档后禁改配比点")

    raw_reading = scale_reading_g if scale_reading_g is not None else pour_weight_g
    empty_read = scale_cut.is_empty_scale_reading(
        screen_blank=screen_blank,
        scale_reading_g=scale_reading_g,
        pour_weight_g=pour_weight_g,
    )

    # 取即时写锁：与其它称重线的同模写入互斥，消除「无锁双双成功」。
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        # 事务内重读工单，防止校验与写入之间状态被并发推进。
        current = job_svc.get_job(conn, job_id)
        if current["status"] != JOB_STATUS_POURING or not int(current["clamp_ok"]):
            raise RuleError("工单状态已变化：仅浇注中且合模到位可记重量")

        if empty_read:
            # 空读：正式事务回滚（重量正式行零改、无扣减、无称重流水），
            # 审计作为独立落账保留，然后拒绝本次写入。
            if own_transaction:
                conn.rollback()
            scale_cut.log_scale_attempt(
                conn,
                job_id=job_id,
                outcome=scale_cut.AUDIT_REJECT_EMPTY,
                screen_blank=bool(screen_blank) or raw_reading is None or float(raw_reading or 0.0) <= 0,
                raw_reading_g=raw_reading if raw_reading is not None else None,
                offered_estimate_g=estimate_g,
                reason=scale_cut.EMPTY_READ_MESSAGE,
                operator=operator,
            )
            conn.commit()
            raise RuleError(scale_cut.EMPTY_READ_MESSAGE)

        pw = vld.check_pour_weight(require_positive(raw_reading, "浇注重量须为正"))
        rw = 0.0
        if return_weight_g is not None:
            rw = require_positive(return_weight_g, "回称重量须为正")
            if not same_pen:
                raise RuleError("浇注重量与余料回称须同笔对齐")

        now = utc_now()
        conn.execute(
            """
            UPDATE casting_jobs
            SET pour_weight_g = ?, return_weight_g = ?,
                weight_verified = 1, weight_source = '实称',
                scale_reading_g = ?, scale_blank = 0, weight_recorded_at = ?,
                updated_at = ?, operator = ?
            WHERE id = ?
            """,
            (pw, rw, pw, now, now, operator, job_id),
        )
        if current.get("pail_id"):
            pail_svc.deduct_remain(
                conn,
                int(current["pail_id"]),
                pw / 1000.0,
                operator,
                job_id=job_id,
                kind="实称扣减",
                commit=False,
            )
        job_svc.append_timeline(
            conn,
            job_id,
            "称重",
            f"实称浇注 {pw:g}g 回称 {rw:g}g（地磅回传，非估算）",
        )
        promoted = estimate_slips.promote_for_real_reading(
            conn, job_id=job_id, real_g=pw, promoted_at=now
        )
        for slip in promoted:
            job_svc.append_timeline(
                conn,
                job_id,
                "估算升正",
                f"影子估算 {float(slip['estimate_g']):g}g"
                f"（来源：{slip.get('source_label') or '估算纸条'}）"
                f"已由真实地磅读数 {pw:g}g 原子升正；估算身份保留，不冒充实称",
            )
        scale_cut.log_scale_attempt(
            conn,
            job_id=job_id,
            outcome=scale_cut.AUDIT_ACCEPT_REAL,
            screen_blank=False,
            raw_reading_g=pw,
            offered_estimate_g=estimate_g,
            reason="真实地磅回传",
            operator=operator,
        )
        conn.commit()
    except RuleError:
        if conn.in_transaction:
            conn.rollback()
        raise
    return job_svc.get_job(conn, job_id)


def enter_curing(
    conn: sqlite3.Connection, job_id: int, bay_id: int, operator: str
) -> dict[str, Any]:
    job = job_svc.get_job(conn, job_id)
    if job["status"] != JOB_STATUS_POURING:
        raise RuleError("须先完成浇注段")
    if float(job["pour_weight_g"]) <= 0:
        raise RuleError("缺少浇注重量")
    now = utc_now()
    conn.execute(
        """
        UPDATE casting_jobs SET status = ?, updated_at = ?, operator = ? WHERE id = ?
        """,
        (JOB_STATUS_CURING, now, operator, job_id),
    )
    job_svc.append_timeline(conn, job_id, "固化", "进入固化计时")
    conn.commit()
    bay_svc.assign_job_to_bay(conn, bay_id=bay_id, job_id=job_id, operator=operator)
    return job_svc.get_job(conn, job_id)


def enter_demold(conn: sqlite3.Connection, job_id: int, operator: str) -> dict[str, Any]:
    job = job_svc.get_job(conn, job_id)
    if job["status"] != JOB_STATUS_CURING:
        raise RuleError("须固化完成后方可待脱模")
    now = utc_now()
    if job.get("bay_id"):
        bay_svc.release_bay(conn, int(job["bay_id"]), operator)
    conn.execute(
        """
        UPDATE casting_jobs SET status = ?, updated_at = ?, operator = ? WHERE id = ?
        """,
        (JOB_STATUS_DEMOLD, now, operator, job_id),
    )
    job_svc.append_timeline(conn, job_id, "待脱模", "固化结束等待脱模")
    conn.commit()
    return job_svc.get_job(conn, job_id)


def handle_wrong_pour(
    conn: sqlite3.Connection,
    job_id: int,
    *,
    mode: str,
    operator: str,
) -> dict[str, Any]:
    """错浇处置：整模报废或影子隔离择一。"""
    job = job_svc.get_job(conn, job_id)
    if job["status"] not in (JOB_STATUS_POURING, JOB_STATUS_CURING):
        raise RuleError("错浇处置仅适用于浇注或固化段")
    if mode not in ("scrap", "shadow"):
        raise RuleError("须选择整模报废或影子隔离")
    now = utc_now()
    st = JOB_STATUS_SCRAP if mode == "scrap" else JOB_STATUS_SHADOW
    conn.execute(
        """
        UPDATE casting_jobs SET status = ?, updated_at = ?, operator = ?, note = ?
        WHERE id = ?
        """,
        (st, now, operator, f"错浇处置:{mode}", job_id),
    )
    release_mold_claim(conn, job_id, operator)
    job_svc.append_timeline(conn, job_id, "错浇", st)
    conn.commit()
    return job_svc.get_job(conn, job_id)


def pre_demold_gate_for_next(
    conn: sqlite3.Connection, mold_id: int, operator: str
) -> None:
    """脱模未点检禁开下一模：检查同模具上一工单。"""
    mold = conn.execute("SELECT last_job_id FROM molds WHERE id = ?", (mold_id,)).fetchone()
    if not mold or not mold["last_job_id"]:
        return
    prev = conn.execute(
        "SELECT demold_checked, status FROM casting_jobs WHERE id = ?",
        (mold["last_job_id"],),
    ).fetchone()
    if not prev:
        return
    if prev["status"] == JOB_STATUS_DEMOLD and not int(prev["demold_checked"]):
        raise RuleError("脱模未点检禁开下一模")