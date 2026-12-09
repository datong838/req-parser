# -*- coding: utf-8 -*-
"""L0 页级基线（§二十三）：21 件 = **27 页**，逐页判定。

为什么要有这个：§二十一 的 dry-run 只取首页，21 行里其实漏了 6 页
（`36111A00937`×2 / `26111A00257`×2 / `36111A00939`×2 / `26111A00262`×4）。
而 L0 **本来就是页级判据**（`DP36111A00935` 的 `-L-1`/`-L-2` 两页类别不同已证明这点），
拿"件级 21 行"当验收基线，等于给 M1b 一个错口径——多页件里非首页的判错不会被断言抓到。

输出：`out/l0_pages.json` + 控制台表格。与 `m1b_dryrun.py` 共用同一套 classify()，
不复制判据（判据只有一份，改一处两处同时变）。
"""
import argparse
import glob
import json
import os
import sys
from collections import Counter

import pymupdf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))

from probe_l0_textlayer import classify, probe_page  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join(BASE, "..", "..", "projects", "工程实例"))
    ap.add_argument("--out", default=os.path.join(BASE, "out", "l0_pages.json"))
    args = ap.parse_args()

    files = []
    for f in glob.glob(os.path.join(args.dir, "**", "*"), recursive=True):
        if os.path.isdir(f) or "__MACOSX" in f or not f.lower().endswith(".pdf"):
            continue
        files.append(f)
    files.sort()

    rows = []
    for f in files:
        doc = pymupdf.open(f)
        for i, pg in enumerate(doc, 1):
            agg = probe_page(pg)
            cls, why = classify(agg)
            rows.append({
                "file": os.path.basename(f), "page": i, "n_pages": len(doc),
                "cls": cls, "why": why,
                "chars": agg["chars"], "rb": agg["rb"],
                "read_ratio": round(agg["read_ratio"], 4),
                "imgs": agg["imgs"], "rot": pg.rotation,
            })
        doc.close()

    cnt = Counter(r["cls"] for r in rows)
    res = {"n_files": len(files), "n_pages": len(rows), "counts": dict(cnt), "rows": rows}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)

    print("%d 件 / %d 页  %s\n" % (len(files), len(rows), dict(cnt)))
    print("%-34s %-4s %-14s %5s %4s %6s  %s" % ("文件", "页", "类别", "chars", "rb", "read", "依据"))
    for r in rows:
        print("%-34s %d/%-2d %-14s %5d %4d %6.3f  %s"
              % (r["file"][:34], r["page"], r["n_pages"], r["cls"], r["chars"],
                 r["rb"], r["read_ratio"], r["why"][:44]))

    # 多页件里"同一件不同页类别不同"的，正是页级判定的必要性证据
    from collections import defaultdict
    by_file = defaultdict(list)
    for r in rows:
        by_file[r["file"]].append(r)
    mixed = {k: [x["cls"] for x in v] for k, v in by_file.items() if len({x["cls"] for x in v}) > 1}
    print("\n同件内类别不一致（页级判定必要性的直接证据）：%s" % (mixed or "无"))
    print("\n落盘：%s" % args.out)


if __name__ == "__main__":
    main()
