"""影子估算条服务（乙口径的隔离栖身处）。

铁律：
  * 估算克数只写 ``estimate_slips`` 这张独立影子表，并带显式「估算·非实称」身份；
  * 本服务绝不更新 ``casting_jobs.pour_weight_g`` 等正式重量列，
    也绝不调用料桶扣减 —— 空读时余量不得减；
  * 影子条 ``is_actual`` 恒为 0；真实地磅读数到达后，由动作写口在同一事务内
    调用 :func:`promote_for_real_reading` 原子升正（状态翻转 + 记录正式实重），
    估算值本身永远不会被改标成「已称实重」。
"""
from __future__ import annotations

import secrets
import sqlite3
from typing import Any

from backend.db import row_to_dict, utc_now
from backend.rules import RuleError, require_positive

SLIP_SHADOW = "影子"
SLIP_PROMOTED = "已升正"
SLIP_VOID = "已作废"


def _get_job_code(conn: sqlite3.Connection, job_id: int) -> str:
    row = conn.execute("SELECT job_code FROM casting_jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        raise RuleError("工单不存在")
    return str(row["job_code"])


def get_slip(conn: sqlite3.Connection, slip_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM estimate_slips WHERE id = ?", (slip_id,)).fetchone()
    if not row:
        raise RuleError("估算纸条不存在")
    return row_to_dict(row)  # type: ignore[return-value]


def list_slips(
    conn: sqlite3.Connection,
    *,
    job_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM estimate_slips WHERE 1=1"
    args: list[Any] = []
    if job_id is not None:
        sql += " AND job_id = ?"
        args.append(job_id)
    if status:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY id DESC"
    return [row_to_dict(r) for r in conn.execute(sql, args).fetchall()]  # type: ignore[misc]


def save_shadow_slip(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    estimate_g: float,
    operator: str,
    source_label: str = "",
    slip_code: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """把一张估算纸条放进影子条（不触碰正式重量与料桶余量）。"""
    job_code = _get_job_code(conn, job_id)
    est = require_positive(estimate_g, "估算克数须为正")
    code = (slip_code or f"EST-{job_code}-{secrets.token_hex(4)}").strip()
    if conn.execute("SELECT 1 FROM estimate_slips WHERE slip_code = ?", (code,)).fetchone():
        code = f"{code}-{secrets.token_hex(2)}"
    now = utc_now()
    cur = conn.execute(
        """
        INSERT INTO estimate_slips
            (slip_code, job_id, estimate_g, source_label, status, is_actual,
             promoted_job_weight_g, promoted_at, note, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, 0, NULL, '', ?, ?, ?)
        """,
        (code, job_id, float(est), source_label, SLIP_SHADOW, note, operator, now),
    )
    slip_id = int(cur.lastrowid)
    conn.execute(
        """
        INSERT INTO job_timeline (job_id, phase, message, at)
        VALUES (?, '影子估算条', ?, ?)
        """,
        (
            job_id,
            f"估算 {est:g}g（来源：{source_label or '估算纸条/昨日记录'}）"
            "仅存影子估算条：非地磅实称，不进正式重量栏、不扣料桶余量",
            now,
        ),
    )
    conn.commit()
    return get_slip(conn, slip_id)


def void_slip(
    conn: sqlite3.Connection,
    slip_id: int,
    *,
    operator: str,
    reason: str = "",
) -> dict[str, Any]:
    """作废影子估算条（空读屏亮着时，估算纸条不得贴上地磅——直接作废留痕）。"""
    slip = get_slip(conn, slip_id)
    if slip["status"] == SLIP_PROMOTED:
        raise RuleError("估算条已随实称升正，不能作废；正式重量以实称记录为准")
    now = utc_now()
    append_note = f"作废：{reason}" if reason else "作废"
    conn.execute(
        """
        UPDATE estimate_slips
        SET status = ?, note = CASE WHEN note = '' THEN ? ELSE note || ' | ' || ? END
        WHERE id = ?
        """,
        (SLIP_VOID, append_note, append_note, slip_id),
    )
    conn.execute(
        """
        INSERT INTO job_timeline (job_id, phase, message, at)
        VALUES (?, '估算条作废', ?, ?)
        """,
        (
            int(slip["job_id"]),
            f"影子估算条 {slip['slip_code']}（{float(slip['estimate_g']):g}g）已作废：{reason or '空读不得顶替'}",
            now,
        ),
    )
    conn.commit()
    return get_slip(conn, slip_id)


def promote_for_real_reading(
    conn: sqlite3.Connection,
    *,
    job_id: int,
    real_g: float,
    promoted_at: str,
) -> list[dict[str, Any]]:
    """在动作写口的同一事务内，把该工单所有未升正影子条原子升正。

    不提交事务、不写正式重量（正式行由调用方更新）；只翻转影子条状态并记录
    触发升正的真实克数。返回被升正的影子条（供时间线留痕）。
    """
    rows = conn.execute(
        "SELECT * FROM estimate_slips WHERE job_id = ? AND status = ? ORDER BY id",
        (job_id, SLIP_SHADOW),
    ).fetchall()
    promoted = [row_to_dict(r) for r in rows]  # type: ignore[misc]
    if not promoted:
        return []
    conn.execute(
        """
        UPDATE estimate_slips
        SET status = ?, promoted_job_weight_g = ?, promoted_at = ?
        WHERE job_id = ? AND status = ?
        """,
        (SLIP_PROMOTED, float(real_g), promoted_at, job_id, SLIP_SHADOW),
    )
    return promoted
