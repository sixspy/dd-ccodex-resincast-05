#!/usr/bin/env python3
"""resincast-05 · 并发双请求对打脚本：两条称重线同时打 RC-251201-01 的空读写入。

场景（题面事故）：
  地磅屏幕一片空白、称重回传空白；班长把昨日同模记录 RC-251130-T1 的
  920g 抄成估算纸条，试图经 ``POST /api/actions/pour-weight`` 顶替本次实称。
  两条称重线在同一时刻（Barrier 齐发）对同一空读模具提交空读+估算写入。

正确结局（甲口径事务闸 + BEGIN IMMEDIATE 串行化）：
  * 两个请求都被 400 拒绝，错误文案含「空读」「估算/顶替」；
  * RC-251201-01 正式重量仍为 0、weight_verified=0；
  * PAIL-A01 余量仍为种子值 132.5kg，无料桶扣减；
  * 两条拒绝各留一条 scale_read_attempts 审计。

若出现任一请求 200 且正式重量被写成 920（「无锁双双成功」的竞态假绿），
脚本以退出码 1 报告 RACE BREACH。

用法：
  python scripts/race_rc_f05_empty_duel.py                 # 自启临时栈对打
  python scripts/race_rc_f05_empty_duel.py --base-url http://127.0.0.1:13711
  python scripts/race_rc_f05_empty_duel.py --lines 4       # 加重并发线数
运行请使用已安装依赖的项目虚拟环境（.venv/bin/python）。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JOB_ID = 1
PAIL_CODE = "PAIL-A01"
SEED_REMAIN_KG = 132.5
YESTERDAY_ESTIMATE_G = 920.0
DUEL_PAYLOAD = {
    "job_id": JOB_ID,
    "screen_blank": True,
    "scale_reading_g": None,
    "pour_weight_g": None,
    "estimate_g": YESTERDAY_ESTIMATE_G,
    "estimate_source": "昨日记录 RC-251130-T1（MOLD-A-01，2025-11-30 实称 920g）",
}


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def http_json(method: str, url: str, token: str | None = None, body: dict | None = None,
              timeout: float = 30.0) -> tuple[int, dict]:
    data = None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Token"] = token
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"error": raw}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": f"{type(e).__name__}: {e}"}


def wait_health(base: str, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, _ = http_json("GET", f"{base}/api/health", timeout=5)
        if status == 200:
            return True
        time.sleep(0.4)
    return False


def start_server(port: int) -> tuple[subprocess.Popen | None, str, Path]:
    db_dir = Path(tempfile.mkdtemp(prefix="rc_f05_duel_"))
    db_path = db_dir / "duel.sqlite3"
    env = os.environ.copy()
    env["RESINCAST_DB"] = str(db_path)
    env["RESINCAST_STATIC"] = str(ROOT / "frontend")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cmd = [
        sys.executable, "-m", "uvicorn", "backend.main:app",
        "--host", "127.0.0.1", "--port", str(port),
    ]
    proc = subprocess.Popen(
        cmd, cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    if not wait_health(base):
        tail = ""
        try:
            proc.terminate()
            out = proc.stdout.read() if proc.stdout else ""
            tail = "\n".join(out.splitlines()[-25:])
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError(f"服务未在 {base} 就绪。uvicorn 输出尾部：\n{tail}")
    return proc, base, db_path


def snapshot(base: str, token: str) -> dict:
    _, job_resp = http_json("GET", f"{base}/api/jobs/{JOB_ID}", token)
    _, pails_resp = http_json("GET", f"{base}/api/inventory/pails", token)
    pail = next((p for p in pails_resp.get("items", []) if p["pail_code"] == PAIL_CODE), None)
    return {
        "job": job_resp.get("job", {}),
        "scale_attempts": job_resp.get("scale_attempts", []),
        "pail_remain_kg": float(pail["remain_kg"]) if pail else None,
    }


def run_duel(base: str, token: str, lines: int) -> list[tuple[int, dict]]:
    barrier = threading.Barrier(lines)
    results: list[tuple[int, dict] | None] = [None] * lines

    def worker(i: int) -> None:
        barrier.wait(timeout=30)
        results[i] = http_json("POST", f"{base}/api/actions/pour-weight", token, DUEL_PAYLOAD)

    threads = [threading.Thread(target=worker, args=(i,), name=f"duel-line-{i}") for i in range(lines)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert all(r is not None for r in results), "对打线程未返回"
    return [r for r in results if r is not None]


def main() -> int:
    parser = argparse.ArgumentParser(description="resincast-05 空读写入并发双请求对打")
    parser.add_argument("--base-url", default="", help="已运行的服务地址；缺省则自启临时 uvicorn")
    parser.add_argument("--lines", type=int, default=2, help="并发称重线数（默认 2）")
    args = parser.parse_args()

    proc: subprocess.Popen | None = None
    db_path: Path | None = None
    if args.base_url:
        base = args.base_url.rstrip("/")
        if not wait_health(base, timeout=10):
            print(f"[FATAL] 目标服务 {base} 健康检查失败")
            return 2
    else:
        port = free_port()
        print(f"[SETUP] 自启临时栈：{sys.executable} -m uvicorn backend.main:app --port {port}")
        proc, base, db_path = start_server(port)

    try:
        status, login = http_json(
            "POST", f"{base}/api/login", body={"username": "cast01", "password": "cast01"}
        )
        if status != 200 or not login.get("token"):
            print(f"[FATAL] 登录失败 status={status} body={login}")
            return 2
        token = login["token"]
        print(f"[LOGIN] cast01 已取得令牌；base={base}")
        if db_path:
            print(f"[SETUP] 临时数据库：{db_path}（种子含 RC-251201-01 重量 0 / PAIL-A01 132.5kg）")

        before = snapshot(base, token)
        print("[BEFORE] RC-251201-01 "
              f"status={before['job'].get('status')} "
              f"pour_weight_g={before['job'].get('pour_weight_g')} "
              f"weight_verified={before['job'].get('weight_verified')} "
              f"weight_source={before['job'].get('weight_source')} "
              f"PAIL-A01 remain={before['pail_remain_kg']}kg")

        print(f"[DUEL] {args.lines} 条称重线屏障齐发空读+昨日估算 {YESTERDAY_ESTIMATE_G:g}g 写入 ...")
        responses = run_duel(base, token, max(2, args.lines))
        for i, (code, body) in enumerate(responses):
            print(f"  line-{i}: HTTP {code} error={body.get('error') or body}")

        after = snapshot(base, token)
        job = after["job"]
        audits = [a for a in after["scale_attempts"] if a.get("outcome") == "拒绝-空读"]
        print("[AFTER] RC-251201-01 "
              f"pour_weight_g={job.get('pour_weight_g')} "
              f"weight_verified={job.get('weight_verified')} "
              f"weight_source={job.get('weight_source')} "
              f"PAIL-A01 remain={after['pail_remain_kg']}kg "
              f"空读拒绝审计={len(audits)}")

        rejected = all(code == 400 and "空读" in str(body.get("error", "")) for code, body in responses)
        weight_clean = float(job.get("pour_weight_g") or 0) == 0.0 and int(job.get("weight_verified") or 0) == 0
        pail_clean = after["pail_remain_kg"] is not None and abs(after["pail_remain_kg"] - SEED_REMAIN_KG) < 1e-6
        audit_clean = len(audits) == len(responses)
        any_success = any(code == 200 for code, _ in responses)

        print("-" * 64)
        if rejected and weight_clean and pail_clean and audit_clean and not any_success:
            print("[VERDICT] SAFE：空读对打全部被事务闸拒绝；正式重量零改、余量未减、审计齐备。")
            print("          估算纸条未贴上地磅，昨日 920g 未进入正式重量。")
            return 0
        print("[VERDICT] RACE BREACH：空读并发写入出现破口（无锁双双成功/估算落正式/余量被扣）！")
        print(f"  rejected={rejected} weight_clean={weight_clean} pail_clean={pail_clean} "
              f"audit_clean={audit_clean} any_success={any_success}")
        return 1
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
