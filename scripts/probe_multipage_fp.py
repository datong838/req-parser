# -*- coding: utf-8 -*-
"""多页件结构指纹实测（§二十三）：指纹该用首页还是全页串接？

背景：§二十一 待决 #3 —— `DP36111A00935` 同一图号 `-L-1` 是 TEXT_PARTIAL、`-L-2` 是 RENDER_ONLY，
而既有结构指纹（L3）只算首页。21 件里有 4 件是多页（2/2/2/4 页，共 27 页），
即 **19% 的件**的指纹只反映了部分内容。

本脚本对每件算三种指纹：
  P0  仅首页（现状）
  PALL 全部页 8 元组串接
  PCH  全页字符数/路径数等"页数敏感"分量单独列出，便于看差异来源

判据：若某件 P0 相同但 PALL 不同 → 现状会把它们判成同一件（漏杀/误杀取决于场景）。
"""
import argparse
import glob
import hashlib
import json
import os
import sys

import pymupdf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def page_sig(pg):
    items = pg.get_drawings()
    nc = sum(1 for it in items for x in it["items"] if x[0] == "c")
    d = {
        "w": round(pg.rect.width, 1), "h": round(pg.rect.height, 1),
        "paths": len(items),
        "chars": len("".join(pg.get_text().split())),
        "imgs": len(pg.get_images(full=True)),
        "fonts": len(pg.get_fonts(full=True)),
        "curve": nc,
    }
    s = "%s|%s|%d|%d|%d|%d|%d" % (d["w"], d["h"], d["paths"], d["chars"],
                                   d["imgs"], d["fonts"], d["curve"])
    d["h12"] = hashlib.sha256(s.encode()).hexdigest()[:12]
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join(BASE, "..", "..", "projects", "工程实例"))
    ap.add_argument("--out", default=os.path.join(BASE, "out", "multipage_fp.json"))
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
        sigs = [page_sig(pg) for pg in doc]
        fp0 = sigs[0]["h12"]
        fp_all = hashlib.sha256("||".join(s["h12"] for s in sigs).encode()).hexdigest()[:12]
        rows.append({
            "file": os.path.basename(f), "pages": len(sigs),
            "fp_page0": fp0, "fp_all": fp_all,
            "chars_all": [s["chars"] for s in sigs],
            "paths_all": [s["paths"] for s in sigs],
        })
        doc.close()

    # 只看"页级指纹相同但全页不同"的组：这些是现状会合并、全页口径不会合并的
    from collections import defaultdict
    g0 = defaultdict(list)
    ga = defaultdict(list)
    for r in rows:
        g0[r["fp_page0"]].append(r["file"])
        ga[r["fp_all"]].append(r["file"])
    collide0 = {k: v for k, v in g0.items() if len(v) > 1}
    collidea = {k: v for k, v in ga.items() if len(v) > 1}

    res = {"n_files": len(rows), "n_pages": sum(r["pages"] for r in rows),
           "multi_page": [r for r in rows if r["pages"] > 1],
           "collide_page0": collide0, "collide_all": collidea, "rows": rows}

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)

    print("件数 %d / 页数 %d / 多页件 %d" % (res["n_files"], res["n_pages"], len(res["multi_page"])))
    print("\n多页件：")
    for r in res["multi_page"]:
        print("  %-34s 页=%d  chars=%s  paths=%s  fp0=%s  fpAll=%s  %s"
              % (r["file"][:34], r["pages"], r["chars_all"], r["paths_all"],
                 r["fp_page0"], r["fp_all"], "变化" if r["fp_page0"] != r["fp_all"] else ""))
    print("\n首页指纹撞车组 %d 个：%s" % (len(collide0), collide0))
    print("全页指纹撞车组 %d 个：%s" % (len(collidea), collidea))
    print("\n落盘：%s" % args.out)


if __name__ == "__main__":
    main()
