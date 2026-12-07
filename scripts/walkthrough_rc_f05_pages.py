#!/usr/bin/env python3
"""resincast-05 · 五页走查驱动（料桶 → 工单 → 指标台 → 硬度 → 固化）。

按班次顺序验证主链路「称重空读禁用估算树脂顶替」在真实 HTTP 栈上的表现：
  1. 前端五页静态资源包含空读/估算隔离/硬度不掩空读的语义标记；
  2. 料桶页：RC-251201-01 空读前后 PAIL-A01 余量 132.5kg 不减，台账可辨实称；
  3. 工单页：正式重量栏始终只认真实回传，来源徽章 空读未称 → 实称；
  4. 指标台：实称产量与影子估算分列，估算不拉动「在浇注」；
  5. 硬度页：本枪不采克数，硬度合格仍被固化/放行闸拦住，不能掩盖空读；
  6. 固化页：只有真实 1480g 落正后，工单才进入 BAY-N2 固化。

用法：.venv/bin/python scripts/walkthrough_rc_f05_pages.py
退出码 0 表示全部走查断言通过。
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from race_rc_f05_empty_duel import free_port, http_json, start_server  # noqa: E402

ROOT = SCRIPT_DIR.parent

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def http_text(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        return 0, f"{type(e).__name__}: {e}"


def main() -> int:
    port = free_port()
    proc, base, db_path = start_server(port)
    try:
        print(f"[WALK] 临时栈 {base} db={db_path}")
        status, login = http_json("POST", f"{base}/api/login",
                                  body={"username": "cast01", "password": "cast01"})
        token = login["token"]
        H = token

        print("\n== 0. 前端五页资源语义标记 ==")
        markers = {
            "/": ["树脂冷铸模具台"],
            "/js/app.js": ["地磅称重录入", "saveShadowSlip", "weightQuality", "submitWeight"],
            "/js/views/metric_dashboard.js": ["称重质量", "shadow_estimate_g", "非实称", "open-weight"],
            "/js/views/jobs_desk.js": ["正式重量栏", "空读未称 · 估算禁入"],
            "/js/views/inventory_desk.js": ["余量扣减台账", "实称扣减", "ledger"],
            "/js/views/qa_desk.js": ["硬度枪本枪只采", "硬度合格不得掩盖"],
            "/js/views/cure_desk.js": ["工单实称", "进入固化计时要求正式浇注重量"],
            "/assets/resincast.css": ["rc-badge-warn", "rc-banner-warn", "rc-wq-item"],
        }
        for path, words in markers.items():
            code, text = http_text(f"{base}{path}")
            missing = [w for w in words if w not in text]
            check(f"静态资源 {path}", code == 200 and not missing,
                  "全部语义标记在位" if not missing else f"缺标记 {missing}")

        print("\n== 1. 指标台（基线：实称 0 / 影子 0 / 在浇注 1） ==")
        _, m = http_json("GET", f"{base}/api/metrics/summary", H)
        wq = m["weight_quality"]
        check("指标台返回称重质量块", wq is not None)
        check("基线实称产量为 0", wq["actual_pour_g"] == 0.0, str(wq["actual_pour_g"]))
        check("基线影子估算为 0", wq["shadow_estimate_g"] == 0.0)
        check("在浇注 KPI = 1（RC-251201-01）", m["tiles"]["在浇注"] == 1, str(m["tiles"]))

        print("\n== 2. 工单页（RC-251201-01 正式重量栏零改） ==")
        _, jobs_resp = http_json("GET", f"{base}/api/jobs", H)
        job1 = next(j for j in jobs_resp["items"] if j["job_code"] == "RC-251201-01")
        check("工单 1 重量为 0", float(job1["pour_weight_g"]) == 0.0)
        check("工单 1 未验证/来源未称", int(job1["weight_verified"]) == 0 and job1["weight_source"] == "未称",
              job1.get("weight_source"))

        print("\n== 3. 料桶页（PAIL-A01 余量 132.5，台账空） ==")
        _, pails_resp = http_json("GET", f"{base}/api/inventory/pails", H)
        pail = next(p for p in pails_resp["items"] if p["pail_code"] == "PAIL-A01")
        check("PAIL-A01 余量 132.5kg", abs(float(pail["remain_kg"]) - 132.5) < 1e-9,
              str(pail["remain_kg"]))
        _, ledger0 = http_json("GET", f"{base}/api/inventory/ledger", H)
        check("扣减台账初始为空", ledger0["items"] == [])

        print("\n== 4. 硬度页（本枪不采克数；先回传合格） ==")
        s_code, sample = http_json("POST", f"{base}/api/qa/samples", H,
                                   {"sample_code": "HB-F05-WALK-01", "job_id": 1})
        check("硬度样采集 200", s_code == 200, str(s_code))
        sid = sample["item"]["id"]
        r_code, _ = http_json("POST", f"{base}/api/qa/samples/result", H,
                              {"sample_id": sid, "shored_hb": 78.5, "passed": True})
        check("硬度结果 78.5 合格回传", r_code == 200, str(r_code))
        _, samples = http_json("GET", f"{base}/api/qa/samples?job_id=1", H)
        srow = samples["items"][0]
        check("硬度行带回空读称重标记",
              int(srow["job_weight_verified"]) == 0 and float(srow["job_pour_weight_g"]) == 0.0,
              f"verified={srow.get('job_weight_verified')} weight={srow.get('job_pour_weight_g')}")

        print("\n== 5. 事故复现：空读 + 昨日 920g 估算打称重入口 ==")
        duel_body = {
            "job_id": 1, "screen_blank": True, "scale_reading_g": None, "pour_weight_g": None,
            "estimate_g": 920.0, "estimate_source": "昨日记录 RC-251130-T1",
        }
        code, body = http_json("POST", f"{base}/api/actions/pour-weight", H, duel_body)
        check("空读写入被拒 HTTP 400", code == 400, f"HTTP {code}")
        check("拒绝文案含空读与估算顶替",
              "空读" in body.get("error", "") and "估算" in body.get("error", ""), body.get("error", "")[:80])
        _, detail = http_json("GET", f"{base}/api/jobs/1", H)
        j = detail["job"]
        check("拒绝后正式重量仍为 0", float(j["pour_weight_g"]) == 0.0)
        check("拒绝后仍为未称", int(j["weight_verified"]) == 0 and j["weight_source"] == "未称")
        check("拒绝留审计 1 条",
              len([a for a in detail["scale_attempts"] if a["outcome"] == "拒绝-空读"]) == 1)
        _, pails_resp = http_json("GET", f"{base}/api/inventory/pails", H)
        pail = next(p for p in pails_resp["items"] if p["pail_code"] == "PAIL-A01")
        check("空读时料桶余量不得减（132.5）", abs(float(pail["remain_kg"]) - 132.5) < 1e-9,
              str(pail["remain_kg"]))

        print("\n== 6. 硬度合格不能掩盖空读：固化/放行双闸 ==")
        c1, b1 = http_json("POST", f"{base}/api/actions/enter-cure", H,
                           {"job_id": 1, "bay_id": 2})
        check("空读工单进固化被拦", c1 == 400 and "浇注重量" in b1.get("error", ""), b1.get("error", ""))
        c2, b2 = http_json("POST", f"{base}/api/qa/release/1", H)
        check("空读工单放行被拦", c2 == 400, b2.get("error", ""))

        print("\n== 7. 乙口径：920g 只存影子估算条，指标/报表不记实产 ==")
        sc, slip = http_json("POST", f"{base}/api/actions/estimate-slip", H, {
            "job_id": 1, "estimate_g": 920.0,
            "source_label": "昨日记录 RC-251130-T1", "note": "走查影子条"})
        check("影子估算条登记 200", sc == 200 and slip["slip"]["status"] == "影子"
              and int(slip["slip"]["is_actual"]) == 0, str(sc))
        _, m2 = http_json("GET", f"{base}/api/metrics/summary", H)
        wq2 = m2["weight_quality"]
        check("指标台影子估算单列 920", abs(wq2["shadow_estimate_g"] - 920) < 1e-6, str(wq2))
        check("指标台实称仍为 0（估算未冒充实重）", wq2["actual_pour_g"] == 0.0)
        check("影子条不拉动在浇注数", m2["tiles"]["在浇注"] == 1, str(m2["tiles"]))
        _, rep = http_json("GET", f"{base}/api/reports/shift", H)
        summ = rep["report"]["summary"]
        check("报表实产克数为 0", summ["actual_pour_g"] == 0.0)
        check("报表影子估算 920 单列", abs(summ["shadow_estimate_g"] - 920) < 1e-6)
        check("报表口径文案", summ["production_basis"] == "仅地磅实称正式重量计入实产；影子估算不计",
              summ["production_basis"])

        print("\n== 8. 真实读数跳出：1480g 原子升正，五页转实 ==")
        rc, rbody = http_json("POST", f"{base}/api/actions/pour-weight", H, {
            "job_id": 1, "scale_reading_g": 1480.0, "return_weight_g": 55.0})
        check("真实称重 200", rc == 200, f"HTTP {rc} {rbody.get('error', '')}")
        check("正式栏落 1480g 且标记实称",
              float(rbody["job"]["pour_weight_g"]) == 1480.0
              and int(rbody["job"]["weight_verified"]) == 1
              and rbody["job"]["weight_source"] == "实称")
        _, slips_resp = http_json("GET", f"{base}/api/estimate-slips?job_id=1", H)
        sl = slips_resp["items"][0]
        check("影子条同事务升正且保留估算身份",
              sl["status"] == "已升正" and float(sl["promoted_job_weight_g"]) == 1480.0
              and int(sl["is_actual"]) == 0, sl["status"])
        _, pails_resp = http_json("GET", f"{base}/api/inventory/pails", H)
        pail = next(p for p in pails_resp["items"] if p["pail_code"] == "PAIL-A01")
        check("料桶按实称扣 1.48kg → 131.02", abs(float(pail["remain_kg"]) - 131.02) < 1e-6,
              str(pail["remain_kg"]))
        _, ledger1 = http_json("GET", f"{base}/api/inventory/ledger", H)
        check("台账新增 1 条且标记实称扣减",
              len(ledger1["items"]) == 1 and ledger1["items"][0]["kind"] == "实称扣减"
              and ledger1["items"][0]["job_code"] == "RC-251201-01",
              str(ledger1["items"][:1]))
        _, m3 = http_json("GET", f"{base}/api/metrics/summary", H)
        wq3 = m3["weight_quality"]
        check("指标台实称产量 1480", wq3["actual_pour_g"] == 1480.0 and wq3["actual_jobs"] == 1)
        check("升正后待升影子估算归零、已升正 1",
              wq3["shadow_estimate_g"] == 0.0 and wq3["promoted_slips"] == 1)
        _, rep2 = http_json("GET", f"{base}/api/reports/shift", H)
        check("报表实产计 1480", rep2["report"]["summary"]["actual_pour_g"] == 1480.0)

        print("\n== 9. 固化页：真实重量后进入 BAY-N2 ==")
        cc, cb = http_json("POST", f"{base}/api/actions/enter-cure", H,
                           {"job_id": 1, "bay_id": 2})
        check("真实称重后进入固化 200", cc == 200, f"HTTP {cc} {cb.get('error', '')}")
        _, bays = http_json("GET", f"{base}/api/cure/bays", H)
        n2 = next(b for b in bays["items"] if b["bay_code"] == "BAY-N2")
        check("BAY-N2 挂 RC-251201-01 且显示实称 1480g",
              n2["job_code"] == "RC-251201-01" and float(n2["job_pour_weight_g"]) == 1480.0
              and int(n2["job_weight_verified"]) == 1, str({k: n2.get(k) for k in
              ("job_code", "job_pour_weight_g", "job_weight_verified", "status")}))

        print("\n== 五页走查结论 ==")
        page_summary = [
            ("料桶页", "空读不减（132.5）；实称后 131.02，台账标「实称扣减」"),
            ("工单页", "RC-251201-01 重量栏 0→1480，来源徽章 空读未称→实称"),
            ("指标台", "实称 1480g 与影子 920g 分列；估算全程未计入实产/未拉动浇注数"),
            ("硬度页", "HB-F05-WALK-01 合格仍被固化/放行闸拦截，不能掩盖空读"),
            ("固化页", "空读时进不去；真实 1480g 升正后入 BAY-N2 计时"),
        ]
        for name, conclusion in page_summary:
            print(f"  · {name}: {conclusion}")

        failed = [n for n, ok, _ in CHECKS if not ok]
        print(f"\n[WALK] 断言 {len(CHECKS) - len(failed)}/{len(CHECKS)} 通过")
        return 0 if not failed else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
