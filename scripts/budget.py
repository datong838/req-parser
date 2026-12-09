# -*- coding: utf-8 -*-
"""budget — 错误预算（方案 §4 SRE 段 / §5.2 开工② / §5.5 熔断第 4 条）。

为什么要有预算
--------------
"尽量少破例"是口号，"每迭代 2 次"才是约束。方案 §5.4 的 EXEMPT 模板里
本来就有一行 `预算抵扣: 消耗错误预算 1 次`，但如果没有一本账，那行字只是装饰。

三个数必须能对上，对不上就是失控的开始：

    本迭代 EXEMPT 文件数  ==  budget.used 条数  ==  实际扣减次数

- `EXEMPT 多、used 少` → 有人写了例外没扣预算（例外变免费）
- `used 多、EXEMPT 少` → 扣了预算但找不到例外（账是编的）
- 两者都多但**超过 total** → 方案 §5.6：自动升级为「分支解冻评审」

余量为 0 之后
-------------
不是"不许干活"，是"本波只许还债"（方案 §5.2 开工②）。这条区分很重要：
预算耗尽的惩罚是**停止开新功能**，不是停止工作——否则大家会藏着不记。

用法：
    python scripts/budget.py                                  # 看余量 + 对账
    python scripts/budget.py --consume EXEMPT-001 --reason "…"  # 扣一次（自动查重）
    python scripts/budget.py --json out/budget.json
"""

import argparse
import datetime
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BUDGET = os.path.join(ROOT, "state", "budget.json")
EXEMPT_DIR = os.path.join(ROOT, "docs", "exemptions")


def load(path=None):
    p = path or BUDGET
    if not os.path.exists(p):
        return None
    with io.open(p, encoding="utf-8") as f:
        return json.load(f)


def save(b, path=None):
    p = path or BUDGET
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(b, f, ensure_ascii=False, indent=2)
        f.write("\n")


def remaining(b):
    return max(0, int(b.get("total") or 0) - len(b.get("used") or []))


def _exempt_meta(path):
    """读 EXEMPT 文件的 front-matter：id / 提出时间 / 涉及模块。"""
    txt = io.open(path, encoding="utf-8").read()
    m = re.search(r"^---\s*\n(.*?)\n---", txt, re.S | re.M)
    head = m.group(1) if m else ""
    out = {"file": os.path.basename(path)}
    for key, pat in (("id", r"^id\s*[:：]\s*(\S+)"),
                     ("time", r"^提出时间\s*[:：]\s*(.+)$"),
                     ("modules", r"^涉及模块\s*[:：]\s*(.+)$")):
        mm = re.search(pat, head, re.M)
        if mm:
            out[key] = mm.group(1).strip()
    return out


def iter_exempts(budget, exempt_dir=None):
    """本迭代时间窗内的 EXEMPT 文件（模板不算）。"""
    d = exempt_dir or EXEMPT_DIR
    it = budget.get("iteration") or {}
    start = it.get("start") or "0000-01-01"
    end = it.get("end") or "9999-12-31"
    out = []
    if not os.path.isdir(d):
        return out
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".md") or "template" in fn.lower():
            continue
        meta = _exempt_meta(os.path.join(d, fn))
        t = (meta.get("time") or "")[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", t):
            meta["out_of_range"] = "提出时间无法解析"
            out.append(meta)
            continue
        if start <= t <= end:
            out.append(meta)
    return out


def reconcile(budget, exempt_dir=None):
    """三方对账。→ {"exempts", "used", "uncharged", "orphan"}"""
    ex = iter_exempts(budget, exempt_dir)
    used = budget.get("used") or []
    ex_ids = {e.get("id") for e in ex}
    used_ids = {u.get("exempt") for u in used}
    return {"exempts": ex, "used": used,
            "uncharged": sorted(x for x in ex_ids - used_ids if x),
            "orphan": sorted(x for x in used_ids - ex_ids if x)}


def check(budget, exempt_dir=None):
    """→ {"ok", "alerts", "remaining", "n_exempts", "escalate"}"""
    alerts = []
    if budget is None:
        return {"ok": False, "remaining": None, "n_exempts": 0, "escalate": False,
                "alerts": ["state/budget.json 不存在：没有预算就等于额度无限"]}
    r = reconcile(budget, exempt_dir)
    rem = remaining(budget)
    if r["uncharged"]:
        alerts.append("有例外没扣预算：%s（例外变免费，等于取消预算）"
                      % "、".join(r["uncharged"]))
    if r["orphan"]:
        alerts.append("扣了预算却找不到对应例外：%s（账是编的）"
                      % "、".join(r["orphan"]))
    if rem <= 0 and not budget.get("in_cooldown"):
        alerts.append("错误预算耗尽（余 0）：本波进入还债期，只许还债；分支冻结含例外通道")
    escalate = len(r["exempts"]) > int(budget.get("total") or 0)
    if escalate:
        alerts.append("本迭代例外 %d 次 > 预算 %d 次 → 按方案 §5.6 升级为「分支解冻评审」"
                      % (len(r["exempts"]), budget.get("total") or 0))
    return {"ok": not alerts, "alerts": alerts, "remaining": rem,
            "n_exempts": len(r["exempts"]), "n_used": len(r["used"]),
            "escalate": escalate}


def consume(exempt_id, reason, path=None, today=None):
    b = load(path)
    if b is None:
        raise RuntimeError("state/budget.json 不存在，先建账再破例")
    today = today or datetime.date.today().isoformat()
    for u in b.get("used") or []:
        if u.get("exempt") == exempt_id:
            raise RuntimeError("%s 已扣过预算（%s），不允许重复扣" % (exempt_id, u.get("date")))
    b.setdefault("used", []).append({"exempt": exempt_id, "date": today,
                                     "reason": reason,
                                     "charged_by": "budget --consume"})
    if remaining(b) <= 0:
        b["in_cooldown"] = True
    save(b, path)
    return b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--consume", default=None, metavar="EXEMPT_ID")
    ap.add_argument("--reason", default="")
    ap.add_argument("--path", default=BUDGET)
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "budget.json"))
    args = ap.parse_args()

    if args.consume:
        if not (args.reason or "").strip():
            print("❌ 扣预算必须写 reason（不写理由的破例等于没破例）")
            return 1
        try:
            b = consume(args.consume, args.reason, args.path)
        except RuntimeError as e:
            print("❌ %s" % e)
            return 1
        print("已扣减：%s（本次理由：%s）" % (args.consume, args.reason[:40]))
        print("余量：%d / %d%s" % (remaining(b), b.get("total"),
                                   "（进入还债期）" if b.get("in_cooldown") else ""))
        return 0

    b = load(args.path)
    r = check(b)
    if b:
        it = b.get("iteration") or {}
        print("错误预算：%s（%s ~ %s）"
              % (it.get("name"), it.get("start"), it.get("end")))
        print("  额度 %s ｜ 已用 %d ｜ 余 %d ｜ 冷却期 %s"
              % (b.get("total"), len(b.get("used") or []), r["remaining"],
                 "是" if b.get("in_cooldown") else "否"))
        print("  本迭代 EXEMPT %d 个 ｜ 已扣 %d 条"
              % (r["n_exempts"], r["n_used"]))
    if r["alerts"]:
        print("")
        for a in r["alerts"]:
            print("  ⛔ %s" % a)
    else:
        print("  ✅ 三方对账一致")

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    print("清单：%s" % args.json)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
