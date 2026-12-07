"""resincast-05 · 甲口径（空读事务闸）。

主链路：称重空读禁用估算树脂顶替（cut: empty_scale_no_estimate）。

甲写法的落地口径：
  实称克数与空读校验归入同一个数据库事务；地磅屏幕空白（回传空白/0/None）
  则本次称重整单作废、事务回滚，浇注工单正式重量行零改，料桶余量不扣。

本文件盯防的层：动作写口服务 ``backend.actions_svc.record_pour_weight``
（即 HTTP ``POST /api/actions/pour-weight`` 的服务端写口）。

事故锚点（fixtures/seed.json）：
  工单 RC-251201-01 = casting_jobs.id=1，status=在浇注，pour_weight_g=0，
  绑料桶 PAIL-A01（id=1，remain_kg=132.5），模具 MOLD-A-01（id=1）。
  班长想抄「昨日」同模具记录 RC-251130-T1（2025-11-30，MOLD-A-01，实称 920g）
  的克数到估算纸条上，顶替本次空读。

硬度页本枪不采克数：本文件末尾钉死「硬度合格不能掩盖空读」——
空读被拒后，即使硬度样回传合格，也进不了固化、到不了放行。
"""
from __future__ import annotations

import pytest

from backend import actions_svc
from backend.db import bootstrap
from backend.rules import RuleError

JOB_ID = 1
JOB_CODE = "RC-251201-01"
PAIL_ID = 1
PAIL_BEFORE_KG = 132.5
YESTERDAY_ESTIMATE_G = 920.0  # 昨日同模 RC-251130-T1 的实称克数，被抄上估算纸条


@pytest.fixture()
def conn(tmp_path):
    c = bootstrap(tmp_path / "rc_f05_jia.db")
    try:
        yield c
    finally:
        c.close()


def _job(conn, job_id: int = JOB_ID):
    return conn.execute("SELECT * FROM casting_jobs WHERE id = ?", (job_id,)).fetchone()


def _pail_remain(conn, pail_id: int = PAIL_ID) -> float:
    return float(
        conn.execute("SELECT remain_kg FROM resin_pails WHERE id = ?", (pail_id,)).fetchone()[0]
    )


def test_reproduce_rc_251201_01_zero_weight_blank_scale_seed_state(conn):
    """先复现工单：RC-251201-01 浇注重量为零、处于浇注段、料桶余量已知。"""
    job = _job(conn)
    assert job["job_code"] == JOB_CODE
    assert job["status"] == "在浇注"
    assert int(job["clamp_ok"]) == 1
    assert float(job["pour_weight_g"]) == 0.0
    assert _pail_remain(conn) == PAIL_BEFORE_KG


def test_cut_policy_detects_blank_reading_and_names_estimate_substitution():
    """空读判定策略本身必须落在 open_cuts/empty_scale_no_estimate 切口里。"""
    from backend.open_cuts.empty_scale_no_estimate import (
        is_empty_scale_reading,
        reject_empty_read,
    )

    assert is_empty_scale_reading(screen_blank=True, scale_reading_g=None, pour_weight_g=920)
    assert is_empty_scale_reading(screen_blank=False, scale_reading_g=None, pour_weight_g=None)
    assert is_empty_scale_reading(screen_blank=False, scale_reading_g=0, pour_weight_g=None)
    assert is_empty_scale_reading(screen_blank=False, scale_reading_g=None, pour_weight_g=0.0)
    # 真实回传（哪怕恰好等于昨日估算数）不是空读
    assert not is_empty_scale_reading(
        screen_blank=False, scale_reading_g=920.0, pour_weight_g=None
    )
    with pytest.raises(RuleError, match="空读"):
        reject_empty_read(estimate_g=YESTERDAY_ESTIMATE_G)


def test_empty_read_with_yesterday_estimate_is_rejected_and_formal_row_zero_change(conn):
    """甲核心红/绿断言：空读 + 昨日皮重估算 → 写口拒绝，正式重量行零改、余量不减。"""
    job_before = dict(_job(conn))
    pail_before = _pail_remain(conn)

    with pytest.raises(RuleError) as excinfo:
        actions_svc.record_pour_weight(
            conn,
            job_id=JOB_ID,
            operator="cast01",
            screen_blank=True,
            scale_reading_g=None,
            estimate_g=YESTERDAY_ESTIMATE_G,
            estimate_source="昨日记录 RC-251130-T1",
        )

    msg = str(excinfo.value)
    assert "空读" in msg, msg
    assert "估算" in msg and "顶替" in msg, msg

    job_after = _job(conn)
    # 重量正式行零改：克数仍是 0，且没有被标记成已实称
    assert float(job_after["pour_weight_g"]) == 0.0
    assert int(job_after["weight_verified"]) == 0
    assert job_after["weight_source"] == "未称"
    # 整行审计字段也不应被失败的称重尝试带动
    assert job_after["updated_at"] == job_before["updated_at"]
    assert job_after["operator"] == job_before["operator"]

    # 料桶余量不得按估算减重
    assert _pail_remain(conn) == pail_before == PAIL_BEFORE_KG

    # 时间线里不得出现把 920g 记成「称重」的正式流水
    timeline = conn.execute(
        "SELECT phase, message FROM job_timeline WHERE job_id = ?", (JOB_ID,)
    ).fetchall()
    assert not any(
        row["phase"] == "称重" and "920" in row["message"] for row in timeline
    ), [dict(r) for r in timeline]

    # 拒绝事件必须留审计痕（谁、空读、递进来的估算数、结果）
    attempts = conn.execute(
        "SELECT * FROM scale_read_attempts WHERE job_id = ? ORDER BY id", (JOB_ID,)
    ).fetchall()
    assert len(attempts) == 1
    audit = attempts[0]
    assert audit["outcome"] == "拒绝-空读"
    assert int(audit["screen_blank"]) == 1
    assert float(audit["offered_estimate_g"]) == YESTERDAY_ESTIMATE_G


def test_explicit_zero_weight_and_blank_return_also_rejected(conn):
    """回传空白以 0/None 形式落到 pour_weight_g 时，同样按空读拒绝。"""
    with pytest.raises(RuleError):
        actions_svc.record_pour_weight(
            conn,
            job_id=JOB_ID,
            pour_weight_g=0.0,
            return_weight_g=None,
            operator="cast01",
        )
    assert float(_job(conn)["pour_weight_g"]) == 0.0
    assert _pail_remain(conn) == PAIL_BEFORE_KG


def test_real_reading_still_lands_atomically_with_single_pail_deduction(conn):
    """对照面：真实地磅回传必须能正常落正式行，且重量写入与扣减同一事务一次提交。"""
    job = actions_svc.record_pour_weight(
        conn,
        job_id=JOB_ID,
        scale_reading_g=1500.0,
        return_weight_g=60.0,
        operator="cast01",
    )
    assert float(job["pour_weight_g"]) == 1500.0
    assert int(job["weight_verified"]) == 1
    assert job["weight_source"] == "实称"
    # 1500g = 1.5kg，PAIL-A01：132.5 - 1.5 = 131.0
    assert abs(_pail_remain(conn) - 131.0) < 1e-6
    deductions = conn.execute(
        "SELECT COUNT(*) FROM pour_events WHERE job_id = ? AND event_type = '料桶扣减'",
        (JOB_ID,),
    ).fetchone()[0]
    assert deductions == 1


def test_hardness_pass_cannot_mask_empty_scale_reading(conn):
    """硬度页本枪不采克数：硬度合格回传不得把空读工单推进固化/放行。"""
    from backend.qa import hardness as qa_svc

    # 空读顶替被甲闸拒绝
    with pytest.raises(RuleError):
        actions_svc.record_pour_weight(
            conn,
            job_id=JOB_ID,
            operator="cast01",
            screen_blank=True,
            estimate_g=YESTERDAY_ESTIMATE_G,
        )

    # 硬度页照常采样、回传合格（硬度数据本身有效，但它不证明树脂克数）
    sample = qa_svc.take_sample(
        conn, sample_code="HB-F05-JIA-01", job_id=JOB_ID, operator="qa02"
    )
    qa_svc.record_result(
        conn,
        sample_id=sample["id"],
        shored_hb=78.0,
        passed=True,
        operator="qa02",
    )
    sample_row = conn.execute(
        "SELECT result FROM hardness_samples WHERE id = ?", (sample["id"],)
    ).fetchone()
    assert sample_row["result"] == "合格"

    # 进固化要求正式浇注重量 > 0 —— 空读工单被拦在固化页之外
    with pytest.raises(RuleError, match="浇注重量"):
        actions_svc.enter_curing(conn, job_id=JOB_ID, bay_id=2, operator="cast01")

    # 放行链路以「待脱模」为前提，空读工单停在在浇注，绝无可能盖合格
    with pytest.raises(RuleError):
        qa_svc.try_mark_release(conn, JOB_ID, "qa02")

    assert _job(conn)["status"] == "在浇注"
    assert float(_job(conn)["pour_weight_g"]) == 0.0
