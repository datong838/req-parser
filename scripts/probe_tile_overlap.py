# -*- coding: utf-8 -*-
"""tile 切分 overlap 实测（P0 调研，§M2 坐标系与切图纪律）。

要回答的问题：
  **overlap 取多少，才能保证"没有任何一个字符被 tile 边界腰斩"？**

背景：OCR 逐 tile 识别。若某字符的 bbox 跨越 tile 边界，则两侧 tile 里都只有它的残片，
两侧都可能识别失败或识别成错字。工程图上"⌀5±0.15"这种标注被切成"⌀5"+"±0.15"
还能拼，但切成"⌀"+"5±0.1"+"5"就会串到相邻标注上。

判据（硬约束，非概率）：每个字符的 bbox **至少被一个 tile 完整包含**。
  → 违反率必须为 0。这不是"尽量低"，是"必须零"。

同时给出成本：tile 总数、总像素面积相对整页的冗余倍率。

用法：
    python scripts/probe_tile_overlap.py --pdf "..." --page 1 --dpi 300
"""
import argparse
import json
import os
import sys

import pymupdf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def char_boxes_pt(page):
    """逐字符 bbox（页面 pt，已过 rotation_matrix）。(x0,y0,x1,y1,字高pt)"""
    out = []
    rm = page.rotation_matrix
    for sp in page.get_texttrace():
        for ch in sp.get("chars") or []:
            if ch[0] in (9, 10, 13, 32) or not ch[3]:
                continue
            r = pymupdf.Rect(ch[3]) * rm
            if not r.is_empty:
                out.append((r.x0, r.y0, r.x1, r.y1, r.height))
    return out


def tiles_for(W, H, n, overlap):
    """生成 n×n tile 的像素边界（左闭右开），带 overlap 外扩（裁剪到页面内）。"""
    tw, th = W / n, H / n
    ox, oy = tw * overlap, th * overlap
    out = []
    for iy in range(n):
        for ix in range(n):
            x0 = max(0.0, ix * tw - ox)
            y0 = max(0.0, iy * th - oy)
            x1 = min(W, (ix + 1) * tw + ox)
            y1 = min(H, (iy + 1) * th + oy)
            out.append((x0, y0, x1, y1))
    return out


def analyze(page, dpi, n, overlap):
    scale = dpi / 72.0
    W = page.rect.width * scale
    H = page.rect.height * scale
    tls = tiles_for(W, H, n, overlap)
    boxes = char_boxes_pt(page)

    cut = 0          # 被边界穿过（无任何 tile 完整包含）
    straddle = 0     # bbox 跨 tile 边界（但可能仍被某 tile 完整包含）
    gaps_px = []     # 字符到最近切缝的距离（px）
    gaps_h = []      # 同上，折算成「几个字高」
    eps = 1e-6
    for (x0, y0, x1, y1, hpt) in boxes:
        px0, py0, px1, py1 = x0 * scale, y0 * scale, x1 * scale, y1 * scale
        covered = False
        cross = False
        for (tx0, ty0, tx1, ty1) in tls:
            if tx0 - eps <= px0 and ty0 - eps <= py0 and px1 <= tx1 + eps and py1 <= ty1 + eps:
                covered = True
                break
        if not covered:
            cut += 1
        # 是否跨某条网格线（不含外扩）
        tw, th = W / n, H / n
        for k in range(1, n):
            gx, gy = k * tw, k * th
            if px0 < gx - eps < px1 or py0 < gy - eps < py1:
                cross = True
                break
        if cross:
            straddle += 1
        # 「上下文余量」= 在包含它的 tile 里，离 tile 边界最远的那个距离。
        # 注意不是"到网格线的距离"——字符恰好坐在网格线上时，overlap 会把
        # 相邻 tile 的外扩区让出来，它在另一侧离边很远，OCR 是能识别的。
        # 用错口径会得出"overlap 无效"的错误结论（首版就踩了这个坑）。
        if n > 1:
            best_margin = -1.0
            for (tx0, ty0, tx1, ty1) in tls:
                if tx0 - eps <= px0 and ty0 - eps <= py0 and px1 <= tx1 + eps and py1 <= ty1 + eps:
                    m = min(px0 - tx0, py0 - ty0, tx1 - px1, ty1 - py1)
                    if m > best_margin:
                        best_margin = m
            if best_margin >= 0:
                gaps_px.append(best_margin)
                gaps_h.append(best_margin / max(hpt * scale, 1e-6))

    area = sum((t[2] - t[0]) * (t[3] - t[1]) for t in tls)
    import numpy as _np
    gp = _np.array(gaps_px) if gaps_px else None
    gh = _np.array(gaps_h) if gaps_h else None
    return {
        "dpi": dpi, "n": n, "overlap": overlap,
        "px": (round(W), round(H)),
        "tiles": len(tls),
        "chars": len(boxes),
        "cut": cut,
        "cut_pct": round(100.0 * cut / max(len(boxes), 1), 3),
        "straddle": straddle,
        "straddle_pct": round(100.0 * straddle / max(len(boxes), 1), 2),
        "area_x": round(area / (W * H), 3),
        "gap_px": {"min": float(gp.min()), "p01": float(_np.percentile(gp, 1)),
                   "p05": float(_np.percentile(gp, 5)), "median": float(_np.median(gp))} if gp is not None else None,
        "gap_h": {"min": float(gh.min()), "p01": float(_np.percentile(gh, 1)),
                  "p05": float(_np.percentile(gh, 5)), "median": float(_np.median(gh))} if gh is not None else None,
        "lt_05h": int((gh < 0.5).sum()) if gh is not None else 0,
        "lt_1h": int((gh < 1.0).sum()) if gh is not None else 0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    d = pymupdf.open(args.pdf)
    pg = d[args.page - 1]
    print("样本: %s  page=%d  rect=%s  rotation=%d" % (
        os.path.basename(args.pdf), args.page,
        [round(v, 1) for v in pg.rect], pg.rotation))
    n_chars = len(char_boxes_pt(pg))
    print("字符数: %d   dpi=%d" % (n_chars, args.dpi))
    print()

    rows = []
    print("%-6s %-6s %-6s %-6s %-10s %-9s %-9s %-9s %-9s" % (
        "grid", "ovlp", "tiles", "冗余x", "腰斩数", "距缝min", "距缝p05", "近缝<.5h", "近缝<1h"))
    print("-" * 82)
    for n in (1, 2, 3, 4):
        for ov in (0.0, 0.02, 0.05, 0.08, 0.10, 0.15, 0.20):
            if n == 1 and ov > 0:
                continue
            r = analyze(pg, args.dpi, n, ov)
            rows.append(r)
            g = r["gap_h"]
            print("%-6s %-6s %-6d %-6.2f %-10d %-9s %-9s %-9d %-9d" % (
                "%dx%d" % (n, n), "%.0f%%" % (ov * 100), r["tiles"], r["area_x"],
                r["cut"],
                ("%.2fh" % g["min"]) if g else "-",
                ("%.2fh" % g["p05"]) if g else "-",
                r["lt_05h"], r["lt_1h"]))
        print()

    print("=== 判据A：腰斩零 的最小 overlap ===")
    for n in (2, 3, 4):
        ok = [r for r in rows if r["n"] == n and r["cut"] == 0]
        if ok:
            best = min(ok, key=lambda r: (r["overlap"], r["area_x"]))
            print("  %dx%d: 最小安全 overlap = %.0f%%  → tiles=%d 冗余 %.2fx" % (
                n, n, best["overlap"] * 100, best["tiles"], best["area_x"]))
        else:
            print("  %dx%d: **扫描范围内无安全 overlap**（即使 20%% 仍有腰斩）" % (n, n))

    print()
    print("=== 判据B：附加安全边距（字符离切缝 >= 1 字高，留给 OCR 上下文）===")
    for n in (2, 3):
        ok = [r for r in rows if r["n"] == n and r["cut"] == 0 and r["lt_1h"] == 0]
        if ok:
            best = min(ok, key=lambda r: (r["overlap"], r["area_x"]))
            print("  %dx%d: 同时满足 A+B 的最小 overlap = %.0f%%  → 冗余 %.2fx" % (
                n, n, best["overlap"] * 100, best["area_x"]))
        else:
            cand = [r for r in rows if r["n"] == n]
            best = min(cand, key=lambda r: r["lt_1h"])
            print("  %dx%d: 20%% 内无法同时满足 A+B；最好情况 overlap=%.0f%% 仍有 %d 个字符离缝 <1 字高" % (
                n, n, best["overlap"] * 100, best["lt_1h"]))

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        tmp = args.json + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pdf": args.pdf, "page": args.page, "rows": rows}, f,
                      ensure_ascii=False, indent=1)
        os.replace(tmp, args.json)
        print("\n已写出 %s" % args.json)
    d.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
