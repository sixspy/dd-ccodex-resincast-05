"""树脂料桶库存、配方绑定与扣减。"""
from __future__ import annotations

import sqlite3
from typing import Any

from backend.db import row_to_dict, utc_now
from backend.rules import RuleError, require_positive


def list_pails(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT p.*, r.recipe_code, r.resin_type
        FROM resin_pails p
        JOIN resin_recipes r ON r.id = p.recipe_id
        ORDER BY p.pail_code
        """
    ).fetchall()
    return [row_to_dict(r) for r in rows]  # type: ignore[misc]


def get_pail(conn: sqlite3.Connection, pail_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT p.*, r.recipe_code
        FROM resin_pails p
        JOIN resin_recipes r ON r.id = p.recipe_id
        WHERE p.id = ?
        """,
        (pail_id,),
    ).fetchone()
    if not row:
        raise RuleError("料桶不存在")
    return row_to_dict(row)  # type: ignore[return-value]


def deduct_remain(
    conn: sqlite3.Connection,
    pail_id: int,
    used_kg: float,
    operator: str,
    *,
    job_id: int | None = None,
    kind: str = "实称扣减",
    commit: bool = True,
) -> dict[str, Any]:
    """按实称用量扣减料桶余量。

    ``commit=False`` 时只在调用方事务内执行（动作写口把重量写入与扣减
    收进同一事务）；扣减流水带 ``kind`` 与 ``job_id``，料桶页据此区分
    「实称扣减」与任何估算来源，估算路径根本不会调用本函数。
    """
    used = require_positive(used_kg, "扣减量须为正")
    pail = get_pail(conn, pail_id)
    remain = float(pail["remain_kg"])
    if used > remain + 0.001:
        raise RuleError("料桶余量不足")
    new_remain = round(remain - used, 3)
    status = "用尽" if new_remain <= 0.05 else pail["status"]
    conn.execute(
        """
        UPDATE resin_pails
        SET remain_kg = ?, status = ?
        WHERE id = ?
        """,
        (new_remain, status, pail_id),
    )
    conn.execute(
        """
        INSERT INTO pour_events (job_id, event_type, detail, kind, recorded_at, operator)
        VALUES (?, '料桶扣减', ?, ?, ?, ?)
        """,
        (
            job_id if job_id is not None else 0,
            f"桶 {pail['pail_code']} {kind} {used}kg",
            kind,
            utc_now(),
            operator,
        ),
    )
    if commit:
        conn.commit()
    return get_pail(conn, pail_id)


def list_ledger(conn: sqlite3.Connection, limit: int = 120) -> list[dict[str, Any]]:
    """料桶扣减/事件台账（料桶页走查：每条减重都能看出是不是实称）。"""
    limit = max(1, min(int(limit), 500))
    rows = conn.execute(
        """
        SELECT e.id, e.job_id, j.job_code, e.event_type, e.kind,
               e.detail, e.recorded_at, e.operator
        FROM pour_events e
        LEFT JOIN casting_jobs j ON j.id = e.job_id
        WHERE e.event_type = '料桶扣减'
        ORDER BY e.id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [row_to_dict(r) for r in rows]  # type: ignore[misc]


def bind_pail_recipe(
    conn: sqlite3.Connection, pail_id: int, recipe_id: int
) -> dict[str, Any]:
    recipe = conn.execute(
        "SELECT id FROM resin_recipes WHERE id = ?", (recipe_id,)
    ).fetchone()
    if not recipe:
        raise RuleError("配方不存在")
    pail = get_pail(conn, pail_id)
    if int(pail["recipe_id"]) != int(recipe_id):
        raise RuleError("料桶号与配方绑定不符，禁止错源领用")
    return pail


def list_recipes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM resin_recipes ORDER BY recipe_code").fetchall()
    return [row_to_dict(r) for r in rows]  # type: ignore[misc]