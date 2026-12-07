"""resincast-05 · 争用失败测：两条称重线对同一空读模具并发写入。

题面争用场景：两条称重线（两个并发请求/两个连接）同时对 RC-251201-01
（同一模具 MOLD-A-01、同一空读状态）提交「空读 + 昨日 920g 估算」写入。
无锁实现下的失败形态是：两边都通过旧校验、双双把估算克数写进正式重量、
料桶被重复扣减（假绿/双写）。

正确口径（甲事务闸 + 即时写锁）：
  * 每个写口在同一事务内完成空读判定与正式写入，事务以 BEGIN IMMEDIATE
    取得 SQLite 写锁，并发写入被数据库串行化；
  * 空读请求一律拒绝回滚，因此双打中不存在任何一次正式写入；
  * 正式重量保持 0、PAIL-A01 余量保持 132.5、料桶扣减流水为 0、
    两次拒绝各留一条审计。

本文件用真实线程 + 独立 sqlite 连接打同一个临时库文件，
与 scripts/race_rc_f05_empty_duel.py 的 HTTP 双请求对打互为服务层/接口层证据。
"""
from __future__ import annotations

import threading

import pytest

from backend import actions_svc
from backend.db import bootstrap, connect
from backend.rules import RuleError

JOB_ID = 1
PAIL_ID = 1
PAIL_BEFORE_KG = 132.5
YESTERDAY_ESTIMATE_G = 920.0


@pytest.fixture()
def db_path(tmp_path):
    path = tmp_path / "rc_f05_race.db"
    bootstrap(path)
    return path


def _empty_duel_worker(db_path, barrier, results, idx):
    """一条称重线：独立连接，屏障后同时发起空读估算写入。"""
    conn = connect(db_path)
    try:
        barrier.wait(timeout=30)
        try:
            job = actions_svc.record_pour_weight(
                conn,
                job_id=JOB_ID,
                operator=f"lane-{idx}",
                screen_blank=True,
                scale_reading_g=None,
                estimate_g=YESTERDAY_ESTIMATE_G,
                estimate_source="昨日记录 RC-251130-T1",
            )
            results[idx] = ("ok", float(job["pour_weight_g"]))
        except RuleError as exc:
            results[idx] = ("reject", str(exc))
        except Exception as exc:  # noqa: BLE001 - 并发下任何异常都要被断言看见
            results[idx] = ("error", f"{type(exc).__name__}: {exc}")
    finally:
        conn.close()


def test_two_weight_lines_duel_empty_read_both_rejected_no_double_write(db_path):
    barrier = threading.Barrier(2)
    results: list[tuple[str, str] | None] = [None, None]

    threads = [
        threading.Thread(
            target=_empty_duel_worker, args=(db_path, barrier, results, i), name=f"weigh-line-{i}"
        )
        for i in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=40)

    assert all(not t.is_alive() for t in threads), "并发称重线程超时未结束（可能死锁）"
    assert results[0] is not None and results[1] is not None
    # 两条线都必须被空读闸拒绝 —— 不允许「无锁双双成功」
    for i, r in enumerate(results):
        assert r[0] == "reject", f"称重线 {i} 结果异常: {r}"
        assert "空读" in r[1]

    check = connect(db_path)
    try:
        job = check.execute(
            "SELECT pour_weight_g, weight_verified, weight_source FROM casting_jobs WHERE id=?",
            (JOB_ID,),
        ).fetchone()
        assert float(job["pour_weight_g"]) == 0.0
        assert int(job["weight_verified"]) == 0
        assert job["weight_source"] == "未称"

        remain = check.execute(
            "SELECT remain_kg FROM resin_pails WHERE id=?", (PAIL_ID,)
        ).fetchone()[0]
        assert abs(float(remain) - PAIL_BEFORE_KG) < 1e-9

        deduction_count = check.execute(
            "SELECT COUNT(*) FROM pour_events WHERE event_type = '料桶扣减'"
        ).fetchone()[0]
        assert int(deduction_count) == 0, "空读对打不得产生任何料桶扣减流水"

        formal_weigh_timeline = check.execute(
            "SELECT COUNT(*) FROM job_timeline WHERE job_id=? AND phase='称重'", (JOB_ID,)
        ).fetchone()[0]
        assert int(formal_weigh_timeline) == 0

        audit_count = check.execute(
            "SELECT COUNT(*) FROM scale_read_attempts WHERE outcome = '拒绝-空读'",
        ).fetchone()[0]
        assert int(audit_count) == 2, f"两条线的拒绝都应留审计，实际 {audit_count}"

        # 估算纸条即便被并发递进来，也不得在正式重量或影子升正之外留下任何实重痕迹
        slip_tables = check.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='estimate_slips'"
        ).fetchone()
        if slip_tables is not None:
            bad = check.execute(
                "SELECT COUNT(*) FROM estimate_slips WHERE status='已升正' OR is_actual=1"
            ).fetchone()[0]
            assert int(bad) == 0
    finally:
        check.close()


def test_begin_immediate_write_lock_mutually_excludes_two_connections(db_path):
    """锁机制本身：一个连接持 BEGIN IMMEDIATE 写锁时，另一连接的即时事务必须等待。"""
    holder = connect(db_path)
    waiter = connect(db_path)
    try:
        holder.execute("BEGIN IMMEDIATE")
        acquired = threading.Event()

        def _grab():
            waiter.execute("BEGIN IMMEDIATE")
            acquired.set()

        t = threading.Thread(target=_grab, name="lock-waiter")
        t.start()
        assert not acquired.wait(timeout=0.8), "写锁未互斥：两个即时事务同时进入"

        holder.commit()
        t.join(timeout=10)
        assert acquired.is_set(), "持锁方提交后等待方仍未获得锁"
        waiter.commit()
        t.join(timeout=5)
    finally:
        holder.close()
        waiter.close()


def test_four_concurrent_empty_duels_stay_clean(db_path):
    """加重一档：4 条线同时空读对打，依旧零正式写入、零扣减、4 条审计。"""
    n = 4
    barrier = threading.Barrier(n)
    results: list[tuple[str, str] | None] = [None] * n
    threads = [
        threading.Thread(
            target=_empty_duel_worker, args=(db_path, barrier, results, i), name=f"weigh-line-{i}"
        )
        for i in range(n)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert all(not t.is_alive() for t in threads)
    assert all(r is not None and r[0] == "reject" for r in results), results

    check = connect(db_path)
    try:
        w = check.execute("SELECT pour_weight_g FROM casting_jobs WHERE id=1").fetchone()[0]
        assert float(w) == 0.0
        remain = check.execute("SELECT remain_kg FROM resin_pails WHERE id=1").fetchone()[0]
        assert abs(float(remain) - PAIL_BEFORE_KG) < 1e-9
        audits = check.execute(
            "SELECT COUNT(*) FROM scale_read_attempts WHERE outcome='拒绝-空读'"
        ).fetchone()[0]
        assert int(audits) == n
    finally:
        check.close()
