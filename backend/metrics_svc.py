"""指标台汇总投影（/api/metrics/summary 的服务层）。

KPI 状态桶仍只按工单状态计数；称重质量块把「实称正式重量」与
「影子估算条」严格分列，指标台不得把估算标成已称实重、不得让估算拉动浇注数。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from backend.casting import jobs as job_svc
from backend.cure import bays as bay_svc
from backend.inventory import pails as pail_svc


def summary(conn: sqlite3.Connection) -> dict[str, Any]:
    buckets = job_svc.metrics_buckets(conn)
    bays = bay_svc.list_bays(conn)
    busy_bays = sum(1 for b in bays if b["status"] != "空闲")
    pails = pail_svc.list_pails(conn)
    low_pails = sum(1 for p in pails if float(p["remain_kg"]) < 5)
    return {
        "ok": True,
        "tiles": {
            "在浇注": buckets["pouring"],
            "固化中": buckets["curing"],
            "待脱模": buckets["demold_pending"],
            "合格待出": buckets["release_ready"],
        },
        "buckets": buckets,
        "busy_bays": busy_bays,
        "low_pails": low_pails,
        "weight_quality": job_svc.weight_quality_summary(conn),
    }
