# -*- coding: utf-8 -*-
"""lint_intake — 新问题入口登记表的三条硬规则（方案 §5.3 / 表15 R09）。

R09 反例原话：填一条 INTAKE「想给审计加个热力图」，影响留出集填「无」，当波就动手
→ 8 小时冷静期 + 收工④ → 工时表与 INTAKE 时间戳矛盾，收工自检亮红。

三条规则（方案原话，CI 可查）
----------------------------
1. 「影响留出集用例」填「无」的条目，**禁止本波动手**，只能进停车场。
2. 决策四选一：`本波做`（须有留出集用例号）/ `下波做`（须写波次）/ `不做`（须写理由）/ `停车场`。
3. 从登记到动手 <8 小时视为违规，必须挂 `EXEMPT-xxx` 记明原因。

第 3 条为什么连"我认为判断对"也不行
----------------------------------
因为一旦允许"这次就算了"，规则就退化成"我心情好时遵守"。
机制的价值不在拦住每一次冲动，在于**每次破例都留痕**——留痕之后，
下一个人（含三个月后的你）才能判断"这个项目是不是在失控"。

用法：
    python scripts/lint_intake.py            # 违规 → 退出码 1
    python scripts/lint_intake.py --json out/intake.json
"""

import argparse
import datetime
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
INTAKE = os.path.join(ROOT, "docs", "02-执行", "INTAKE.md")
EXEMPT_DIR = os.path.join(ROOT, "docs", "exemptions")
COOLDOWN_H = 8.0

COLS = ["ID", "登记时间", "一句话现象", "来源", "属主线契约字段",
        "影响留出集用例", "决策", "捞起波次", "捞起时间", "关闭证据"]
DECISIONS = ("本波做", "下波做", "不做", "停车场")
NONE_WORDS = ("无", "—", "-", "", "none")
RE_DT = re.compile(r"^\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}$")


def _rows(text):
    """解析 INTAKE.md 的主表 → [{列名: 值}]，只收 ID 形如 N-\\d+ 的行。"""
    lines = [l.rstrip() for l in text.splitlines()]
    header = None
    out = []
    for i, l in enumerate(lines):
        if l.startswith("|") and "ID" in l and "登记时间" in l:
            header = [c.strip() for c in l.strip("|").split("|")]
            continue
        if header is None or not l.startswith("|"):
            continue
        if re.match(r"^\|[\s:\-|]+\|$", l.strip()):
            continue
        cells = [c.strip() for c in l.strip("|").split("|")]
        if len(cells) < len(header):
            cells += [""] * (len(header) - len(cells))
        row = dict(zip(header, cells))
        if re.match(r"^N-\d+$", row.get("ID", "")):
            out.append(row)
    return header, out


def _exempt_ids():
    ids = set()
    if not os.path.isdir(EXEMPT_DIR):
        return ids
    for fn in os.listdir(EXEMPT_DIR):
        if fn.endswith(".md") and "template" not in fn.lower():
            ids.add(fn[:-3])
    return ids


def _dt(s):
    try:
        return datetime.datetime.strptime((s or "").strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def lint(path=None):
    path = path or INTAKE
    text = io.open(path, encoding="utf-8").read()
    header, rows = _rows(text)
    bad = []

    if header is None:
        return {"violations": [{"id": "-", "why": "找不到登记表头（须含 ID/登记时间 列）"}],
                "n": 0, "header": None}
    missing_cols = [c for c in COLS if c not in header]
    if missing_cols:
        bad.append({"id": "-", "why": "表头缺列：%s" % "、".join(missing_cols)})

    exempts = _exempt_ids()
    waived = []
    for r in rows:
        rid = r.get("ID")
        ts = _dt(r.get("登记时间"))
        if ts is None:
            bad.append({"id": rid, "why": "登记时间不是 `YYYY-MM-DD HH:MM`"})
        dec = r.get("决策", "")
        if dec not in DECISIONS:
            bad.append({"id": rid, "why": "决策=%r 不在 %s 内" % (dec, list(DECISIONS))})
            continue

        if dec == "本波做":
            scope = (r.get("影响留出集用例") or "").strip()
            has_ex = any(e in (r.get("关闭证据") or "") for e in exempts)
            if scope in NONE_WORDS:
                if has_ex:
                    waived.append({"id": rid,
                                   "why": "影响留出集=「%s」仍判本波做，挂 EXEMPT 豁免"
                                          % (scope or "空")})
                else:
                    bad.append({"id": rid,
                                "why": "影响留出集=「%s」却判本波做——说不清改进哪个用例，"
                                       "就该进停车场（规则 1）" % (scope or "空")})
            start = _dt(r.get("捞起时间"))
            if start and ts and (start - ts).total_seconds() < COOLDOWN_H * 3600:
                gap = (start - ts).total_seconds() / 3600.0
                if not has_ex:
                    bad.append({"id": rid,
                                "why": "登记→动手仅 %.1fh（<%dh）且未挂 EXEMPT——"
                                       "破例可以，不留痕不行（规则 3）"
                                       % (gap, COOLDOWN_H)})
        elif dec == "下波做":
            if (r.get("捞起波次") or "").strip() in NONE_WORDS:
                bad.append({"id": rid, "why": "决策=下波做但没写波次"})
        elif dec == "不做":
            if (r.get("关闭证据") or "").strip() in NONE_WORDS:
                bad.append({"id": rid, "why": "决策=不做但没写一句理由"})
        elif dec == "停车场":
            pass

    # 规则 4（D-008 同批）：同一波标「本波做」的条目数。
    # 开工① 只许从停车场顶部捞 1 条：捞 2+ 条 = 承诺超载，主线≤1 的入口形态。
    # 用「捞起波次」分组（同一 W 编号算一波）。
    from collections import Counter
    by_wave = Counter()
    for r in rows:
        if (r.get("决策") or "").strip() == "本波做":
            wv = (r.get("捞起波次") or "").strip()
            if wv:
                by_wave[wv] += 1
    for wv, n in sorted(by_wave.items()):
        if n > 1:
            waived.append({"id": "—",
                           "why": "波次 %s 标『本波做』%d 条（开工①只捞 1 条）——"
                                  "承诺超载的入口形态，记一笔不算违规" % (wv, n)})

    return {"violations": bad, "waived": waived, "n": len(rows), "header": header,
            "exemptions": sorted(exempts)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=INTAKE)
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "intake.json"))
    args = ap.parse_args()

    r = lint(args.path)
    print("INTAKE 检查：%d 条登记，违规 %d 条，豁免 %d 条"
          % (r["n"], len(r["violations"]), len(r.get("waived") or [])))
    for v in r["violations"]:
        print("  ❌ %-8s %s" % (v["id"], v["why"]))
    for v in (r.get("waived") or []):
        print("  ⚠ %-8s %s（留痕，不算通过）" % (v["id"], v["why"]))
    if not r["violations"] and not (r.get("waived") or []):
        print("  ✅ 三条硬规则全过")

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    print("清单：%s" % args.json)
    return 0 if not r["violations"] else 1


if __name__ == "__main__":
    sys.exit(main())
