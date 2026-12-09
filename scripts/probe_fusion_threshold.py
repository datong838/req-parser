# -*- coding: utf-8 -*-
"""双通道融合判重口径实测：面积覆盖 vs 字符中心点命中。

背景
----
现口径：`cover = token bbox 被 char bbox 覆盖的面积 / token 面积`，>0.5 判"已被文本层覆盖"。
实测发现该口径**有系统性偏低**：char box 是逐字符紧框，不含字距与空格；而 OCR token
常把「含空格的整行」识别成一块（`X = 2514.59` 实测 cover 仅 0.624，明显已被覆盖却贴着阈值）。
本脚本用**字符中心点命中率**做对照口径，量化两者的分歧集。

用法
----
  python scripts/probe_fusion_threshold.py "<pdf>" --json out/probe_l0/hybrid_xxx.json [--page 1]
"""
import argparse
import json
import os

import pymupdf


def char_boxes_pt(page):
    out = []
    rm = page.rotation_matrix
    for sp in page.get_texttrace():
        for ch in sp.get("chars") or []:
            if ch[0] in (9, 10, 13, 32):
                continue
            bb = ch[3]
            if not bb:
                continue
            r = pymupdf.Rect(bb) * rm
            if not r.is_empty:
                out.append((r.x0, r.y0, r.x1, r.y1))
    return out


def area(a):
    return max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])


def cover_ratio(tok, cboxes):
    """面积口径（现实现）。"""
    a = area(tok)
    if a <= 0:
        return 0.0
    inter = 0.0
    for c in cboxes:
        ix0, iy0 = max(tok[0], c[0]), max(tok[1], c[1])
        ix1, iy1 = min(tok[2], c[2]), min(tok[3], c[3])
        if ix1 > ix0 and iy1 > iy0:
            inter += (ix1 - ix0) * (iy1 - iy0)
    return min(1.0, inter / a)


def center_hit(tok, cboxes, n=12):
    """中心点命中率：在 token 中心水平线上均匀取 n 点，落在任一 char box 内的比例。

    沿中心水平线取点的理由：字符位置在行内水平方向分布，垂直方向字号一致，
    取中心线能避开 ascender/descender 的框高差异。
    """
    cy = (tok[1] + tok[3]) / 2
    hits = 0
    for i in range(n):
        x = tok[0] + (tok[2] - tok[0]) * (i + 0.5) / n
        for c in cboxes:
            if c[0] <= x <= c[2] and c[1] <= cy <= c[3]:
                hits += 1
                break
    return hits / n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--json", required=True)
    ap.add_argument("--page", type=int, default=1)
    a = ap.parse_args()

    d = json.load(open(a.json, encoding="utf-8"))
    doc = pymupdf.open(a.pdf)
    page = doc[a.page - 1]
    cb = char_boxes_pt(page)

    toks = []
    for rec in d.get("matched", []) + d.get("only_ocr", []):
        toks.append(rec)
    print("token=%d  char_boxes=%d  dpi=%s" % (len(toks), len(cb), d.get("dpi")))

    rows = []
    for t in toks:
        bb = t["bbox_pt"]
        cv = cover_ratio(bb, cb)
        ch = center_hit(bb, cb)
        rows.append({"text": t["text"], "cover": round(cv, 3), "hit": round(ch, 3),
                     "conf": t.get("conf"), "nchar": len(t["text"].strip())})

    print()
    print("== 两种口径的阈值扫描（判 matched 的数量）==")
    print("%-8s | %-28s | %-28s" % ("阈值", "面积口径 cover>t", "中心命中口径 hit>t"))
    print("-" * 74)
    for t in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
        n1 = sum(1 for r in rows if r["cover"] > t)
        n2 = sum(1 for r in rows if r["hit"] > t)
        print("%-8.2f | matched=%-4d 缺口=%-4d        | matched=%-4d 缺口=%-4d" % (
            t, n1, len(rows) - n1, n2, len(rows) - n2))

    print()
    print("== cover 直方图（找自然分段，0.1 一档）==")
    for lo in [i / 10 for i in range(10)]:
        hi = lo + 0.1
        n = sum(1 for r in rows if lo <= r["cover"] < hi)
        bar = "#" * min(60, n)
        print("  [%.1f,%.1f) %4d %s" % (lo, hi, n, bar))
    n1 = sum(1 for r in rows if r["cover"] >= 1.0)
    print("  [1.0]     %4d" % n1)

    print()
    print("== 细扫 0.45~0.65（找断崖位置）==")
    for t in (0.45, 0.48, 0.50, 0.52, 0.55, 0.58, 0.60, 0.62, 0.65):
        n = sum(1 for r in rows if r["cover"] > t)
        print("  cover>%.2f -> matched=%d 缺口=%d" % (t, n, len(rows) - n))

    print()
    print("== 分歧集（现口径 cover>0.5 判缺口，但中心命中>0.9 说明其实已覆盖）==")
    bad = [r for r in rows if r["cover"] <= 0.5 and r["hit"] > 0.9]
    print("数量 %d" % len(bad))
    for r in bad[:25]:
        print("  %-26s cover=%.3f hit=%.2f conf=%s" % (r["text"][:26], r["cover"], r["hit"], r["conf"]))

    print()
    print("== 反分歧（cover>0.5 判匹配，但中心命中<0.5 说明是假匹配）==")
    rev = [r for r in rows if r["cover"] > 0.5 and r["hit"] < 0.5]
    print("数量 %d" % len(rev))
    for r in rev[:25]:
        print("  %-26s cover=%.3f hit=%.2f conf=%s" % (r["text"][:26], r["cover"], r["hit"], r["conf"]))

    print()
    print("== 高分真匹配的 cover 分布（应接近 1，实际偏低即证明口径有偏）==")
    hi = [r for r in rows if r["hit"] >= 0.99]
    if hi:
        cs = sorted(r["cover"] for r in hi)
        print("  n=%d  cover min=%.3f p25=%.3f median=%.3f p75=%.3f max=%.3f" % (
            len(cs), cs[0], cs[len(cs) // 4], cs[len(cs) // 2], cs[len(cs) * 3 // 4], cs[-1]))
        low = [r for r in hi if r["cover"] < 0.5]
        print("  其中 cover<0.5（会被现口径误判为缺口）: %d 条" % len(low))
        for r in low[:15]:
            print("    %-26s cover=%.3f hit=%.2f nchar=%d" % (r["text"][:26], r["cover"], r["hit"], r["nchar"]))

    doc.close()


if __name__ == "__main__":
    main()
