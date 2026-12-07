"""resincast-05 · 乙口径（影子估算条 + 原子升正 + 指标/报表防误标）。

乙写法的落地口径：
  估算克数只许躺在独立的「影子估算条」里（显式标注 估算·非实称），
  绝不写浇注工单正式重量栏、绝不扣料桶余量；
  等真实地磅读数跳出来后，在同一事务里把正式重量落正并把影子条原子升正；
  升正之前，正式重量栏拒绝任何估算值。

本文件盯防的层（题面点名的三处假绿中的两处）：
  * 指标台投影 backend.metrics_svc.summary  —— 不得把影子估算误标成已称实重，
    更不得让「在浇注」KPI 数随估算条上涨；
  * 报表服务 backend.reports_svc.compose_shift_report —— 不得把估算计成实产。

甲/乙不混用的边界：正式列 casting_jobs.pour_weight_g 只由实称路径写入；
影子表 estimate_slips 与正式表物理分离，影子行 is_actual 恒为 0，
升正只是「真实读数落正式行 + 影子条状态翻转」在一个事务内完成。
"""
from __future__ import annotations

import pytest

from backend.db import bootstrap
from backend.rules import RuleError

JOB_ID = 1
YESTERDAY_ESTIMATE_G = 920.0
REAL_WEIGHT_G = 1480.0


@pytest.fixture()
def conn(tmp_path):
    c = bootstrap(tmp_path / "rc_f05_yi.db")
    try:
        yield c
    finally:
        c.close()


def _job(conn, job_id: int = JOB_ID):
    return conn.execute("SELECT * FROM casting_jobs WHERE id = ?", (job_id,)).fetchone()


def _pail_remain(conn, pail_id: int = 1) -> float:
    return float(
        conn.execute("SELECT remain_kg FROM resin_pails WHERE id = ?", (pail_id,)).fetchone()[0]
    )


def test_shadow_slip_lives_in_separate_table_and_never_touches_formal_weight(conn):
    """估算纸条只能进影子表：正式重量 0、未验证、余量 132.5 不减。"""
    from backend import estimate_slips

    slip = estimate_slips.save_shadow_slip(
        conn,
        job_id=JOB_ID,
        estimate_g=YESTERDAY_ESTIMATE_G,
        source_label="昨日记录 RC-251130-T1",
        operator="cast01",
        note="班长抄昨日克数，地磅空读，仅作草稿",
    )
    assert slip["status"] == "影子"
    assert int(slip["is_actual"]) == 0  # 影子条永远不会被改标成实称
    assert float(slip["estimate_g"]) == YESTERDAY_ESTIMATE_G

    job = _job(conn)
    assert float(job["pour_weight_g"]) == 0.0
    assert int(job["weight_verified"]) == 0
    assert job["weight_source"] == "未称"
    assert _pail_remain(conn) == 132.5

    # 影子条列表可查，且能按工单取回
    slips = estimate_slips.list_slips(conn, job_id=JOB_ID)
    assert len(slips) == 1 and slips[0]["id"] == slip["id"]


def test_formal_weight_port_rejects_estimate_before_promotion(conn):
    """升正前，正式重量写口遇到「空读+估算」必须拒绝（乙口径的正式栏闸门）。"""
    from backend import estimate_slips, actions_svc

    estimate_slips.save_shadow_slip(
        conn,
        job_id=JOB_ID,
        estimate_g=YESTERDAY_ESTIMATE_G,
        source_label="昨日记录 RC-251130-T1",
        operator="cast01",
    )
    with pytest.raises(RuleError, match="空读"):
        actions_svc.record_pour_weight(
            conn,
            job_id=JOB_ID,
            operator="cast01",
            screen_blank=True,
            estimate_g=YESTERDAY_ESTIMATE_G,
        )
    assert float(_job(conn)["pour_weight_g"]) == 0.0


def test_metrics_console_keeps_shadow_estimate_out_of_actual_weight_and_kpi(conn):
    """失败测乙·指标台：影子估算不得标成已称实重，在浇注数不得跟着涨。"""
    from backend import estimate_slips, metrics_svc

    estimate_slips.save_shadow_slip(
        conn,
        job_id=JOB_ID,
        estimate_g=YESTERDAY_ESTIMATE_G,
        source_label="昨日记录 RC-251130-T1",
        operator="cast01",
    )

    dash = metrics_svc.summary(conn)
    wq = dash["weight_quality"]

    # 影子估算被单列、显式标注
    assert float(wq["shadow_estimate_g"]) == YESTERDAY_ESTIMATE_G
    assert int(wq["shadow_slips"]) == 1
    assert int(wq["promoted_slips"]) == 0
    # 实称口径仍然是零 —— 920 绝不能混进实称克数
    assert float(wq["actual_pour_g"]) == 0.0
    assert int(wq["actual_jobs"]) == 0
    assert wq["estimate_counted_as_actual"] is False

    # KPI 状态桶不因为多了一张估算条而上涨：种子里在浇注只有 RC-251201-01 一单
    assert dash["tiles"]["在浇注"] == 1
    assert dash["buckets"]["pouring"] == 1

    # 指标台给前端的称重质量块必须带可读标签，杜绝「影子=实重」的误标
    assert "估算" in wq.get("shadow_label", "") or "影子" in wq.get("shadow_label", "")


def test_shadow_slip_for_draft_job_does_not_inflate_pouring_tile(conn):
    """再给一张待开浇注工单挂影子条：在浇注 KPI 仍不得增加。"""
    from backend import estimate_slips, metrics_svc
    from backend.casting import jobs as job_svc

    estimate_slips.save_shadow_slip(
        conn, job_id=JOB_ID, estimate_g=YESTERDAY_ESTIMATE_G, operator="cast01"
    )
    draft = job_svc.create_draft_job(
        conn,
        job_code="RC-251201-09",
        mold_id=2,
        recipe_id=2,
        pail_id=2,
        is_trial=False,
        operator="cast01",
    )
    estimate_slips.save_shadow_slip(
        conn, job_id=draft["id"], estimate_g=1700.0, operator="cast01"
    )

    dash = metrics_svc.summary(conn)
    assert dash["tiles"]["在浇注"] == 1
    assert int(dash["weight_quality"]["shadow_slips"]) == 2
    assert float(dash["weight_quality"]["shadow_estimate_g"]) == 920.0 + 1700.0
    assert float(dash["weight_quality"]["actual_pour_g"]) == 0.0


def test_shift_report_does_not_count_shadow_estimate_as_real_production(conn):
    """失败测乙·报表服务：班次报表的实产克数只含正式实称，估算单列且带警示。"""
    from backend import estimate_slips, reports_svc

    estimate_slips.save_shadow_slip(
        conn,
        job_id=JOB_ID,
        estimate_g=YESTERDAY_ESTIMATE_G,
        source_label="昨日记录 RC-251130-T1",
        operator="cast01",
    )

    report = reports_svc.compose_shift_report(conn)
    summary = report["summary"]
    assert float(summary["actual_pour_g"]) == 0.0
    assert float(summary["shadow_estimate_g"]) == YESTERDAY_ESTIMATE_G
    assert summary["production_basis"] == "仅地磅实称正式重量计入实产；影子估算不计"
    # 报表顶层也带称重质量块，供报表页/导出对齐
    assert int(report["weight_quality"]["shadow_slips"]) == 1


def test_real_scale_reading_atomically_promotes_shadow_slip_and_then_counts(conn):
    """实称跳出来：真实读数落正式行 + 影子条原子升正 + 扣减 + 指标/报表转实产。"""
    from backend import estimate_slips, metrics_svc, reports_svc, actions_svc

    slip = estimate_slips.save_shadow_slip(
        conn,
        job_id=JOB_ID,
        estimate_g=YESTERDAY_ESTIMATE_G,
        source_label="昨日记录 RC-251130-T1",
        operator="cast01",
    )

    job = actions_svc.record_pour_weight(
        conn,
        job_id=JOB_ID,
        scale_reading_g=REAL_WEIGHT_G,
        return_weight_g=55.0,
        operator="cast01",
    )

    # 正式栏落的是真实读数，不是纸条上的 920
    assert float(job["pour_weight_g"]) == REAL_WEIGHT_G
    assert int(job["weight_verified"]) == 1

    # 影子条在同一事务里升正；但其 is_actual 仍为 0（估算身份不被改写）
    promoted = estimate_slips.get_slip(conn, slip["id"])
    assert promoted["status"] == "已升正"
    assert float(promoted["promoted_job_weight_g"]) == REAL_WEIGHT_G
    assert int(promoted["is_actual"]) == 0
    assert promoted["promoted_at"]

    # 余量按真实克数扣：132.5 - 1.48 = 131.02
    assert abs(_pail_remain(conn) - 131.02) < 1e-6

    # 时间线同时留下称重与升正两条可追溯记录
    phases = [
        (r["phase"], r["message"])
        for r in conn.execute(
            "SELECT phase, message FROM job_timeline WHERE job_id=? ORDER BY id", (JOB_ID,)
        )
    ]
    assert any(p == "称重" and "1480" in m for p, m in phases)
    assert any("升正" in m and "920" in m and "1480" in m for _, m in phases)

    # 指标台：实称产量上来，未升正影子估算归零，已升正数 +1
    wq = metrics_svc.summary(conn)["weight_quality"]
    assert float(wq["actual_pour_g"]) == REAL_WEIGHT_G
    assert int(wq["actual_jobs"]) == 1
    assert float(wq["shadow_estimate_g"]) == 0.0
    assert int(wq["shadow_slips"]) == 0
    assert int(wq["promoted_slips"]) == 1

    # 报表同步：1480 计实产，920 不再以影子估算挂账
    summary = reports_svc.compose_shift_report(conn)["summary"]
    assert float(summary["actual_pour_g"]) == REAL_WEIGHT_G
    assert float(summary["shadow_estimate_g"]) == 0.0


def test_voided_shadow_slip_excluded_from_shadow_totals(conn):
    """估算纸条作废（空读屏亮着时不得贴上地磅，纸条可直接作废留痕）。"""
    from backend import estimate_slips, metrics_svc

    slip = estimate_slips.save_shadow_slip(
        conn, job_id=JOB_ID, estimate_g=YESTERDAY_ESTIMATE_G, operator="cast01"
    )
    estimate_slips.void_slip(conn, slip["id"], operator="cast01", reason="地磅空读，纸条作废")
    got = estimate_slips.get_slip(conn, slip["id"])
    assert got["status"] == "已作废"

    wq = metrics_svc.summary(conn)["weight_quality"]
    assert int(wq["shadow_slips"]) == 0
    assert float(wq["shadow_estimate_g"]) == 0.0
    # 作废也绝不进正式重量
    assert float(_job(conn)["pour_weight_g"]) == 0.0
