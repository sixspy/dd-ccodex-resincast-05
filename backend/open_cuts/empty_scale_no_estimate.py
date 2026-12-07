"""开切空桩：称重空读禁用估算树脂顶替（resincast-05 落地）。

口径（甲为主、乙严格隔离）：
  * 空读判定是纯策略：屏幕空白、回传缺失或非正，都算空读；
  * 动作写口 ``actions_svc.record_pour_weight`` 把「空读校验 + 实称写入 +
    料桶扣减 + 影子条升正」收进同一个 ``BEGIN IMMEDIATE`` 事务，
    空读即回滚拒绝，正式重量行零改、余量不扣，只留审计痕；
  * 估算克数的唯一合法栖身处是独立影子表 ``estimate_slips``
    （见 ``backend.estimate_slips``），真实读数到达后才在同事务原子升正，
    影子估算永远不被指标台/报表计成实产。

注册表保留切口锚点，规则本身在主链路服务中强制执行。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from backend.db import utc_now
from backend.open_cuts import register
from backend.rules import RuleError

RULE_SLUG = "empty_scale_no_estimate"

EMPTY_READ_MESSAGE = (
    "地磅屏幕空读、称重回传空白：禁止以估算纸条/昨日皮重顶替实称，"
    "本次称重整单作废，浇注工单正式重量零改"
)

AUDIT_REJECT_EMPTY = "拒绝-空读"
AUDIT_ACCEPT_REAL = "接受-实称"


@register(RULE_SLUG)
def enforce_stub(ctx: dict | None = None) -> None:
    """规则已在动作写口主链路落地；此处保留开切注册与策略导出。"""
    return None


def describe() -> str:
    return "称重空读禁用估算树脂顶替"


def is_empty_scale_reading(
    *,
    screen_blank: bool | None,
    scale_reading_g: float | None,
    pour_weight_g: float | None,
) -> bool:
    """判定一次称重回传是否为空读。

    任一信号成立即空读：地磅屏显空白标志；专用回传字段缺失/非正；
    兼容旧入口的 ``pour_weight_g`` 为 None/0/负数/不可解析。
    """
    if bool(screen_blank):
        return True
    reading = scale_reading_g if scale_reading_g is not None else pour_weight_g
    if reading is None:
        return True
    try:
        return float(reading) <= 0.0
    except (TypeError, ValueError):
        return True


def reject_empty_read(*, estimate_g: float | None = None) -> None:
    """空读即拒：抛出统一口径的 RuleError（写口与测试共用文案）。"""
    raise RuleError(EMPTY_READ_MESSAGE)


def log_scale_attempt(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    outcome: str,
    screen_blank: bool = False,
    raw_reading_g: float | None = None,
    offered_estimate_g: float | None = None,
    reason: str = "",
    operator: str = "",
    lane: str = "",
) -> int:
    """写一条称重尝试审计（拒绝/接受都留痕，便于五页走查与追责）。"""
    cur = conn.execute(
        """
        INSERT INTO scale_read_attempts
            (job_id, lane, screen_blank, raw_reading_g, offered_estimate_g,
             outcome, reason, operator, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_id,
            lane,
            1 if screen_blank else 0,
            None if raw_reading_g is None else float(raw_reading_g),
            None if offered_estimate_g is None else float(offered_estimate_g),
            outcome,
            reason,
            operator,
            utc_now(),
        ),
    )
    return int(cur.lastrowid)
