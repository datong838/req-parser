# -*- coding: utf-8 -*-
"""错误预算（方案 §4 SRE / §5.2 开工② / §5.5 熔断第 4 条 / §5.6 例外升级）。

核心不是"记个数"，是**三方对账**：

    本迭代 EXEMPT 文件数  ==  budget.used 条数

对不上就是失控的开始：
- 例外多、used 少 → 例外变免费（有人写了破例没扣预算）
- used 多、例外少 → 账是编的（扣了但找不到凭据）
- 两者都超 total → 方案 §5.6 升级为「分支解冻评审」

另一个易错点：预算耗尽的惩罚是**停止开新功能**，不是停止工作。
写错成"不许干活"会导致大家藏着不记——那样预算就成了装饰。
"""

import copy
import io
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import budget as bg  # noqa: E402
import circuit_breaker as cb  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


REAL = bg.load()
check("真实账本存在（state/budget.json）", REAL is not None)

# ============ 1. 真实账三方一致 ============
r = bg.check(REAL)
check("真实账：三方对账一致（EXEMPT 数 == used 数）", r["ok"], str(r["alerts"]))
check("真实账：已用 == EXEMPT 数（不硬编码次数，随迭代推进变化）",
      len(REAL["used"]) == r["n_exempts"], "%s vs %s" % (len(REAL["used"]), r["n_exempts"]))
check("真实账：余量 = 额度 - 已用，且不为负",
      r["remaining"] == max(0, REAL["total"] - len(REAL["used"])) and r["remaining"] >= 0,
      "%s" % r["remaining"])
check("真实账：未升级为解冻评审（已用 ≤ 额度）", r["escalate"] is False)

# ============ 2. 对账的三种破法 ============
tmp = tempfile.mkdtemp(prefix="budget_")
try:
    exdir = os.path.join(tmp, "exemptions")
    os.makedirs(exdir)
    io.open(os.path.join(exdir, "EXEMPT-801.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-801\n提出时间: 2026-11-26 10:00\n涉及模块: x.py\n---\n")
    io.open(os.path.join(exdir, "EXEMPT-000-template.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-000\n提出时间: 2026-11-20 10:00\n---\n")

    b = {"iteration": {"start": "2026-11-26", "end": "2026-12-10"},
         "total": 2, "used": [], "in_cooldown": False}
    r2 = bg.check(b, exdir)
    check("例外多、used 少 → 报『有例外没扣预算』",
          any("没扣预算" in a for a in r2["alerts"]), str(r2["alerts"]))
    check("模板文件不算例外（否则永远差一条）",
          r2["n_exempts"] == 1, str(r2["n_exempts"]))

    b2 = {"iteration": {"start": "2026-11-26", "end": "2026-12-10"},
          "total": 2,
          "used": [{"exempt": "EXEMPT-999", "date": "2026-11-26", "reason": "x"}],
          "in_cooldown": False}
    r3 = bg.check(b2, exdir)
    check("used 多、例外少 → 报『找不到对应例外』",
          any("找不到对应例外" in a for a in r3["alerts"]), str(r3["alerts"]))

    b3 = {"iteration": {"start": "2026-11-26", "end": "2026-12-10"},
          "total": 1,
          "used": [{"exempt": "EXEMPT-801", "date": "2026-11-26", "reason": "x"}],
          "in_cooldown": False}
    r4 = bg.check(b3, exdir)
    check("余量为 0 且未在冷却期 → 报『本波进入还债期』",
          any("还债期" in a for a in r4["alerts"]), str(r4["alerts"]))
    check("余量为 0 时不重复报『耗尽』以外的错（对账仍一致）",
          r4["n_exempts"] == r4["n_used"] == 1)

    # 升级：例外数 > total
    io.open(os.path.join(exdir, "EXEMPT-802.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-802\n提出时间: 2026-11-27 10:00\n---\n")
    io.open(os.path.join(exdir, "EXEMPT-803.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-803\n提出时间: 2026-11-28 10:00\n---\n")
    b4 = {"iteration": {"start": "2026-11-26", "end": "2026-12-10"}, "total": 2,
          "used": [{"exempt": "EXEMPT-801", "date": "2026-11-26", "reason": "x"},
                   {"exempt": "EXEMPT-802", "date": "2026-11-27", "reason": "x"},
                   {"exempt": "EXEMPT-803", "date": "2026-11-28", "reason": "x"}],
          "in_cooldown": True}
    r5 = bg.check(b4, exdir)
    check("例外 3 次 > 预算 2 次 → 报『升级为分支解冻评审』（方案 §5.6）",
          r5["escalate"] is True and any("解冻评审" in a for a in r5["alerts"]),
          str(r5["alerts"]))
    check("在冷却期时不重复报『还债期』（已进入）",
          not any("还债期" in a for a in r5["alerts"]), str(r5["alerts"]))

    # 迭代外的例外不算
    io.open(os.path.join(exdir, "EXEMPT-700.md"), "w", encoding="utf-8").write(
        "---\nid: EXEMPT-700\n提出时间: 2026-10-01 10:00\n---\n")
    r6 = bg.reconcile(b4, exdir)
    check("上一迭代的例外不计入本迭代（否则额度永远不够）",
          "EXEMPT-700" not in {e.get("id") for e in r6["exempts"]},
          str([e.get("id") for e in r6["exempts"]]))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 3. 扣减：查重 + 缺理由 ============
tmp = tempfile.mkdtemp(prefix="budget_use_")
try:
    bp = os.path.join(tmp, "budget.json")
    io.open(bp, "w", encoding="utf-8").write(json.dumps(
        {"iteration": {"start": "2026-11-26", "end": "2026-12-10"},
         "total": 2, "used": [], "in_cooldown": False}))
    b = bg.consume("EXEMPT-801", "第一次", bp, today="2026-11-26")
    check("扣减成功：余量 2→1", bg.remaining(b) == 1, str(bg.remaining(b)))
    check("扣满后自动进入冷却期",
          bg.consume("EXEMPT-802", "第二次", bp, today="2026-11-26")["in_cooldown"] is True)
    dup = None
    try:
        bg.consume("EXEMPT-801", "再来一次", bp, today="2026-11-26")
    except RuntimeError as e:
        dup = e
    check("同一 EXEMPT 重复扣 → 抛（不许刷额度）", dup is not None, str(dup))

    # 缺理由：CLI 层拒绝（函数层不检查，因为它服务于测试注入）
    import subprocess
    rc = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "budget.py"),
                         "--consume", "EXEMPT-901", "--path", bp],
                        capture_output=True, text=True, encoding="utf-8").returncode
    check("CLI 扣预算不写 reason → 退出码 1（不写理由的破例等于没破例）", rc == 1, str(rc))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 4. 熔断第 4 个信号 ============
import datetime  # noqa: E402
now = datetime.datetime(2026, 11, 26, 18, 0)
fresh = now.timestamp() - 600
a = cb.breaker(now, wip=1, ts={"mainline": 1, "branch": 0, "toil": 0}, last_main=fresh,
               budget={"remaining": 0, "in_cooldown": False, "total": 2})
check("熔断：预算耗尽且未冷却 → 告警『还债期』",
      any("还债期" in x for x in a), str(a))
a = cb.breaker(now, wip=1, ts={"mainline": 1, "branch": 0, "toil": 0}, last_main=fresh,
               budget={"remaining": 0, "in_cooldown": True, "total": 2})
check("熔断：已在冷却期（还债中）→ 不重复告警", not any("还债期" in x for x in a), str(a))
a = cb.breaker(now, wip=1, ts={"mainline": 1, "branch": 0, "toil": 0}, last_main=fresh,
               budget=None)
check("熔断：预算未建账 → 告警『额度无限』",
      any("额度无限" in x for x in a), str(a))

print("BUDGET TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
