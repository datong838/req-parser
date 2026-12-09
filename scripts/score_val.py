# -*- coding: utf-8 -*-
"""留出集评分：跑审核，统计"报了什么"。

注意边界
--------
本脚本**不打"准确率"**。留出集没有真值（客户图纸该解析出什么，没人标过），
所以这里只如实统计：每组切出几个图框、跑出几条发现、按等级/检查项怎么分布。
准确率要等人工核对后才有（模式 C：先图后答案）。

它做的事
--------
1. 对 manifest 里指定组的 internal 图纸跑完整审核
2. 记录：图框数 / 零件数 / 发现数（按 level、按 check）
3. 任何一组抛异常都记录，不跳过（失败也是分数的一部分）

用法
----
    python scripts/score_val.py --groups 3 4 5 6 7 8 9 10
"""

import argparse
import io
import json
import os
import subprocess
import sys
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--groups", nargs="*", default=None)
    ap.add_argument("--out", default=os.path.join(ROOT, "tests", "validate",
                                                  "val_score.json"))
    args = ap.parse_args()

    man_p = os.path.join(ROOT, "tests", "validate", "heldout_manifest.json")
    with io.open(man_p, encoding="utf-8") as f:
        man = json.load(f)
    rep_p = os.path.join(ROOT, "tests", "validate", "dxf", "convert_report.json")
    with io.open(rep_p, encoding="utf-8") as f:
        conv = json.load(f)["results"]

    want = set(args.groups) if args.groups else None
    jobs = []
    for r in conv:
        if r.get("side") != "internal" or not r.get("ok"):
            continue
        if want and r["group"] not in want:
            continue
        jobs.append(r)

    import run_audit as ra

    rows, fails = [], []
    for j in jobs:
        g = j["group"]
        rec = {"group": g, "file": os.path.basename(j["src"])}
        try:
            res = ra.collect(j["dst"])
            counts = res.get("counts") or {}
            by_check, by_level = {}, {}
            for p in res["parts"]:
                for fd in p["findings"]:
                    by_check[fd["check"]] = by_check.get(fd["check"], 0) + 1
                    lv = fd.get("level") or "?"
                    by_level[lv] = by_level.get(lv, 0) + 1
            rec.update({
                "ok": True,
                "frames": res.get("n_frames"),
                "parts": res.get("n_parts"),
                "findings": counts.get("total", 0),
                "by_level": dict(sorted(by_level.items())),
                "by_check": dict(sorted(by_check.items(), key=lambda kv: -kv[1])),
            })
        except Exception as ex:                  # noqa: BLE001
            rec.update({"ok": False, "error": "%s: %s" % (type(ex).__name__, ex),
                        "trace": traceback.format_exc().splitlines()[-3:]})
            fails.append(g)
        rows.append(rec)
        flags = ("图框%s 零件%s 发现%s" % (rec.get("frames"), rec.get("parts"),
                                        rec.get("findings"))
                 if rec["ok"] else "❌ " + rec["error"][:60])
        print("  组%-3s %-26s %s" % (g, rec["file"][:24], flags))

    n_ok = sum(1 for r in rows if r["ok"])
    tot_find = sum(r.get("findings", 0) for r in rows)
    lv = {}
    for r in rows:
        for k, v in (r.get("by_level") or {}).items():
            lv[k] = lv.get(k, 0) + v
    chk = {}
    for r in rows:
        for k, v in (r.get("by_check") or {}).items():
            chk[k] = chk.get(k, 0) + v

    print("\n跑通 %d/%d 件 ｜ 累计发现 %d 条 ｜ 按等级 %s"
          % (n_ok, len(rows), tot_find, dict(sorted(lv.items()))))
    print("按检查项：")
    for k, v in sorted(chk.items(), key=lambda kv: -kv[1]):
        print("   %-26s %d" % (k, v))

    doc = {"schema": "ValScore/1", "groups": sorted({r["group"] for r in rows}),
           "files": len(rows), "ok": n_ok, "failed": fails,
           "findings_total": tot_find, "by_level": lv, "by_check": chk,
           "detail": rows,
           "note": ("只统计『报了什么』，不含准确率——留出集无真值。"
                    "准确率需人工核对后另算。")}
    with io.open(args.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print("\n明细：%s" % args.out)
    return 0 if n_ok == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
