# -*- coding: utf-8 -*-
"""防偏离机制的三条反例（方案 §9 表15 R08/R09/R10）。

测的不是"脚本能跑"，是"**故意犯错时它叫不叫**"：

    R08 新建审计模块不带 EXEMPT        → 冻结检查必须红
    R09 填「影响留出集=无」却本波做    → INTAKE 检查必须红
    R10 主线连续 9 小时没被碰          → 熔断必须在第 8 小时告警

叫不出声的机制当场废除，别留着自我感动（方案原话）。
"""

import io
import json
import os
import shutil
import sys
import tempfile
import datetime

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import check_frozen as cf  # noqa: E402
import circuit_breaker as cb  # noqa: E402
import lint_intake as li  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ================= R08：冻结 =================
tmp = tempfile.mkdtemp(prefix="frozen_")
try:
    src = os.path.join(tmp, "src")
    os.makedirs(src)
    io.open(os.path.join(src, "probe_a.py"), "w", encoding="utf-8").write(
        "def f():\n    return 1\n")
    lineage = os.path.join(tmp, "lineage.json")
    io.open(lineage, "w", encoding="utf-8").write(json.dumps(
        {"mainline": ["main"], "audit": ["probe_a"], "tool": []}))
    base = os.path.join(tmp, "base.json")
    exdir = os.path.join(tmp, "exemptions")
    os.makedirs(exdir)

    r0 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("首次（无基线）所有审计模块都算新增 → 红",
          r0["n_violations"] == 1, str(r0["findings"]))

    # 写基线
    io.open(base, "w", encoding="utf-8").write(json.dumps(
        {"modules": r0["modules"]}, ensure_ascii=False))
    r1 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("基线建立后零违规", r1["n_violations"] == 0, str(r1["findings"]))

    # R08 反例 1：新建一个审计模块，没有 EXEMPT
    io.open(os.path.join(src, "probe_b.py"), "w", encoding="utf-8").write(
        "def g():\n    return 2\n")
    lineage_obj = {"mainline": ["main"], "audit": ["probe_a", "probe_b"], "tool": []}
    io.open(lineage, "w", encoding="utf-8").write(json.dumps(lineage_obj))
    r2 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("R08: 新建审计模块无 EXEMPT → 红",
          r2["n_violations"] == 1 and "新增" in r2["findings"][0]["reason"],
          str(r2["findings"]))

    # R08 反例 2：改内容
    io.open(os.path.join(src, "probe_a.py"), "w", encoding="utf-8").write(
        "def f():\n    return 99\n")
    r3 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("R08: 改动审计模块内容（哈希变）→ 红",
          any("哈希" in f["reason"] for f in r3["findings"]), str(r3["findings"]))

    # 写一条 EXEMPT 覆盖 probe_a / probe_b
    io.open(os.path.join(exdir, "EXEMPT-900.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-900\n涉及模块: probe_a.py, probe_b.py\n"
        "有效期至: 2099-01-01\n触发事实: 测试\n为何不能绕开: 测试\n"
        "最小改动: 测试\n回滚点: 测试\n---\n正文\n")
    r4 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("R08: 有未过期 EXEMPT → 绿，且标明是哪条",
          r4["n_violations"] == 0 and r4["findings"]
          and all(f["exempt"] == "EXEMPT-900" for f in r4["findings"]),
          str(r4["findings"]))

    # 过期例外
    io.open(os.path.join(exdir, "EXEMPT-900.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-900\n涉及模块: probe_a.py, probe_b.py\n"
        "有效期至: 2020-01-01\n---\n")
    r5 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("R08: EXEMPT 过期 → 重新变红（例外是时间盒，不是永久通行证）",
          r5["n_violations"] >= 1, str(r5["findings"]))

    # 行数暴涨（哈希也变了，理由里要带行数）
    io.open(os.path.join(exdir, "EXEMPT-900.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-900\n涉及模块: probe_a.py, probe_b.py\n"
        "有效期至: 2099-01-01\n---\n")
    io.open(os.path.join(src, "probe_a.py"), "w", encoding="utf-8").write(
        "\n".join("x%d = %d" % (i, i) for i in range(50)) + "\n")
    r6 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("R08: 行数增长 >5% 时理由里写出来（悄悄加功能看得见）",
          any("行数" in f["reason"] for f in r6["findings"]), str(r6["findings"]))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ================= R08b：改分类不能绕过冻结 =================
# 2026-11-26 实测踩到的后门：把模块从 audit 挪到 mainline，它就自动脱离冻结范围，
# 改 100 行冻结检查一句话不说。冻结集合必须是「当前 audit ∪ 基线」。
tmp = tempfile.mkdtemp(prefix="frozen2_")
try:
    src = os.path.join(tmp, "src")
    os.makedirs(src)
    io.open(os.path.join(src, "probe_x.py"), "w", encoding="utf-8").write("a = 1\n")
    lineage = os.path.join(tmp, "lineage.json")
    io.open(lineage, "w", encoding="utf-8").write(json.dumps(
        {"mainline": [], "audit": ["probe_x"], "tool": []}))
    base = os.path.join(tmp, "base.json")
    exdir = os.path.join(tmp, "exemptions")
    os.makedirs(exdir)
    r0 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    io.open(base, "w", encoding="utf-8").write(json.dumps({"modules": r0["modules"]},
                                                          ensure_ascii=False))

    # 把 probe_x 改成 mainline，同时改内容
    io.open(lineage, "w", encoding="utf-8").write(json.dumps(
        {"mainline": ["probe_x"], "audit": [], "tool": []}))
    io.open(os.path.join(src, "probe_x.py"), "w", encoding="utf-8").write(
        "a = 1\nb = 2\n")
    r1 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("R08b: 模块改成 mainline 后改内容 → 仍然报（改分类≠解冻）",
          r1["n_violations"] == 1 and "哈希" in r1["findings"][0]["reason"],
          str(r1["findings"]))

    io.open(os.path.join(exdir, "EXEMPT-901.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-901\n涉及模块: probe_x.py\n有效期至: 2099-01-01\n---\n")
    r2 = cf.check(src=src, baseline=base, exempt_dir=exdir, lineage=lineage)
    check("R08b: 挂 EXEMPT 后转绿（要解冻必须留痕）", r2["n_violations"] == 0,
          str(r2["findings"]))
finally:
    shutil.rmtree(tmp, ignore_errors=True)


# ================= R09：INTAKE =================
real = li.lint()
check("真实 INTAKE：0 违规", real["violations"] == [], str(real["violations"]))
# 规则 4 上线后 waived 有 2 条：N-003 的 EXEMPT + W1 波次捞 3 条的提醒。
# 提醒也是留痕（不算违规），与豁免共用 waived 通道。
check("真实 INTAKE：登记数与文档条目一致、0 违规、2 条留痕（EXEMPT + 波次超载提醒）",
      real["n"] >= 5 and len(real.get("waived") or []) == 2 and real["violations"] == [],
      "%s / %s" % (real["n"], real.get("waived")))

HEAD = ("| ID | 登记时间 | 一句话现象 | 来源 | 属主线契约字段 | 影响留出集用例 "
        "| 决策 | 捞起波次 | 捞起时间 | 关闭证据 |\n|---|---|---|---|---|---|---|---|---|---|\n")
tmp = tempfile.mkdtemp(prefix="intake_")
try:
    def run(rows, name="INTAKE.md"):
        p = os.path.join(tmp, name)
        io.open(p, "w", encoding="utf-8").write(HEAD + rows)
        return li.lint(p)

    r = run("| N-101 | 2026-11-26 09:00 | 想给审计加个热力图 | 自察 | 否 | 无 "
            "| 本波做 | W1 | 2026-11-26 09:10 | 做了 |\n")
    check("R09: 影响留出集=无 却本波做 → 红（规则 1）",
          any("规则 1" in v["why"] for v in r["violations"]), str(r["violations"]))

    r = run("| N-101 | 2026-11-26 09:00 | x | 自察 | 否 | 无 "
            "| 本波做 | W1 | 2026-11-26 09:10 | 见 EXEMPT-001 |\n")
    check("R09: 同上但挂了 EXEMPT → 记为豁免（留痕，不算通过）",
          r["violations"] == [] and len(r["waived"]) == 1, str(r))

    r = run("| N-102 | 2026-11-26 09:00 | x | 用户图#17 | 是 | VAL-014 "
            "| 本波做 | W1 | 2026-11-26 09:30 | 测试绿 |\n")
    check("R09: 登记→动手仅 0.5h 且无 EXEMPT → 红（规则 3 冷静期）",
          any("冷静期" in v["why"] or "EXEMPT" in v["why"] for v in r["violations"]),
          str(r["violations"]))

    r = run("| N-103 | 2026-11-26 09:00 | x | 用户图#17 | 是 | VAL-014 "
            "| 本波做 | W1 | 2026-11-26 18:00 | 测试绿 |\n")
    check("R09: 隔 9 小时才动手 → 绿", r["violations"] == [], str(r["violations"]))

    r = run("| N-104 | 2026-11-26 09:00 | x | 自察 | 是 | VAL-014 "
            "| 立刻做 | W1 | — | — |\n")
    check("R09: 决策不在四选一内 → 红", any("决策" in v["why"] for v in r["violations"]))

    r = run("| N-105 | 2026-11-26 09:00 | x | 自察 | 是 | VAL-014 "
            "| 下波做 | — | — | — |\n")
    check("R09: 下波做但没写波次 → 红", any("波次" in v["why"] for v in r["violations"]))

    r = run("| N-106 | 2026-11-26 09:00 | x | 自察 | 是 | VAL-014 "
            "| 不做 | — | — | — |\n")
    check("R09: 不做但没写理由 → 红", any("理由" in v["why"] for v in r["violations"]))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ================= R10：熔断 =================
now = datetime.datetime(2026, 11, 26, 18, 0, 0)
fresh = now.timestamp() - 0.5 * 3600
stale = now.timestamp() - 9 * 3600
BUD_OK = {"remaining": 1, "in_cooldown": False, "total": 2}   # 预算正常，单独在 test_budget 里测

# ================= D-008：主线 ≤ 1（两个 One Thing 同开，WIP 总数看不出） =================
a2 = cb.breaker(now, wip=2, ts={"mainline": 3.0, "branch": 0.0, "toil": 0.2},
                last_main=fresh, budget=BUD_OK, n_mainline=2)
check("D-008: 两条主线 → 告警（WIP=2 不超但主线 2>1）",
      any("主线" in x and "> 1" in x for x in a2), a2)
a3 = cb.breaker(now, wip=2, ts={"mainline": 3.0, "branch": 0.0, "toil": 0.2},
                last_main=fresh, budget=BUD_OK, n_mainline=1)
check("D-008: 一条主线 + 一条分支 → 不告（合法组合）",
      not any("主线 WIP" in x for x in a3), a3)
a4 = cb.breaker(now, wip=2, ts={"mainline": 3.0, "branch": 0.0, "toil": 0.2},
                last_main=fresh, budget=BUD_OK, n_mainline=None)
check("D-008: 主线数未标记（None）→ 不告也不装知道",
      not any("主线 WIP" in x for x in a4), a4)

# read_wip 的分类计数
_w, _i, _nm = cb.read_wip()
check("read_wip 返回三元组（含主线数）", isinstance(_nm, int) or _nm is None, _nm)



a = cb.breaker(now, wip=1, ts={"mainline": 3.0, "branch": 0.0, "toil": 0.2},
               last_main=fresh, budget=BUD_OK)
check("R10: 一切正常 → 无告警", a == [], str(a))

a = cb.breaker(now, wip=1, ts={"mainline": 0.5, "branch": 0.1, "toil": 0.0},
               last_main=stale, budget=BUD_OK)
check("R10: 主线 9 小时没被碰 → 告警含『你在分支里』",
      any("你在分支里" in x for x in a), str(a))

a = cb.breaker(now, wip=3, ts={"mainline": 1, "branch": 0, "toil": 0},
               last_main=fresh, budget=BUD_OK)
check("R10: WIP=3 > 2 → 告警", any("WIP=3" in x for x in a), str(a))

a = cb.breaker(now, wip=1, ts={"mainline": 1, "branch": 2.5, "toil": 0},
               last_main=fresh, budget=BUD_OK)
check("R10: 分支耗时 2.5h > 1h 配额 → 告警", any("配额" in x for x in a), str(a))

a = cb.breaker(now, wip=None, ts=None, last_main=fresh, budget=BUD_OK)
check("R10: WIP/工时未记录 → 报『未记录』而不是当成 0",
      any("未记录" in x for x in a) and len(a) == 2, str(a))

print("GOVERNANCE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
