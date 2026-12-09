# -*- coding: utf-8 -*-
"""preclose — 每波收工自检（方案 §5.2 表6 的收工①～⑤，机器能跑的那几项）。

开工 5 分钟、收工 10 分钟，打印贴显示器，不许凭记忆。

    收工① 门禁：release_gate --skip-slow（契约/指标/阈值/冻结/占比）
    收工② CLI 冒烟：scripts/smoke_cli.py（出结果或明确拒绝都算过）
    收工③ 金样人眼比对：**机器替不了**，这里只提醒，不算通过
    收工④ 工时三分：circuit_breaker 读 state/timesheet.csv
    收工⑤ 悬案清零：lint_intake 三条硬规则

退出码：① ② ④ ⑤ 任一不过 → 1；③ 永远不会自动通过，只在报告里标"待人工"。

用法：python scripts/preclose.py
"""
import io
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PY = sys.executable


def run(args, label):
    p = subprocess.run([PY] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=ROOT)
    tail = [l for l in (p.stdout or "").strip().splitlines() if l.strip()][-3:]
    return {"label": label, "rc": p.returncode, "tail": tail}


def main():
    items = []
    items.append(run([os.path.join(ROOT, "scripts", "release_gate.py"), "--skip-slow"],
                     "① 门禁"))
    items.append(run([os.path.join(ROOT, "scripts", "smoke_cli.py")], "② CLI 冒烟"))
    items.append(run([os.path.join(ROOT, "scripts", "budget.py")], "② 错误预算"))
    items.append(run([os.path.join(ROOT, "scripts", "circuit_breaker.py")], "④ 熔断/工时"))
    items.append(run([os.path.join(ROOT, "scripts", "lint_intake.py")], "⑤ INTAKE"))

    print("收工自检")
    print("=" * 70)
    bad = []
    for it in items:
        ok = it["rc"] == 0
        if not ok:
            bad.append(it["label"])
        print("%s %-14s rc=%s" % ("✅" if ok else "❌", it["label"], it["rc"]))
        for line in it["tail"]:
            print("      %s" % line[:110])
    print("%s %-14s %s" % ("👁", "③ 金样比对", "人工项：挑 1 张图逐字段对 `+0.6/-0` 类敏感字段；"
                                                "先把差异当『事实』记，别急着判『错误』"))
    print("=" * 70)
    if bad:
        print("❌ 未通过：%s —— 收工前处理掉，或写进 INTAKE 并挂 EXEMPT" % "、".join(bad))
        return 1
    print("✅ 机器项全过（③ 仍需人眼过一遍）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
