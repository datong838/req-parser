# -*- coding: utf-8 -*-
"""坐标不变量实测：tile 反算 + dpi 无关性（评审 P0 要求「150/300/600dpi IoU>0.99」的前置验证）。

原理
----
文本层 char bbox 是 **页面 pt 坐标**，与渲染 dpi 无关，可作真值。
把 pt 映射到某 dpi 的 px（`px = pt * dpi/72`），再按 tile 反算公式还原回 pt，
与原始 pt 比较 —— 误差只来自「tile 边界取整」与「px 取整」，全是确定性误差。

反算公式（§M2 定稿：携带 tile_origin/tile_scale/render_dpi 确定性反算）：
    page_pt = (tile_origin_px + local_px) / (dpi / 72)

用法
----
  python scripts/probe_coord_invariance.py "<pdf>" [--page 1] [--tiles 2] [--overlap 0.2]
"""
import argparse
import json
import os
import sys

import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def char_boxes_pt(page):
    """逐字符 bbox（页面 pt，已过 rotation_matrix）。"""
    out = []
    rm = page.rotation_matrix
    for sp in page.get_texttrace():
        for ch in sp.get("chars") or []:
            cp = ch[0]
            if cp in (9, 10, 13, 32):
                continue
            bb = ch[3]
            if not bb:
                continue
            r = pymupdf.Rect(bb) * rm
            if r.is_empty:
                continue
            out.append((r.x0, r.y0, r.x1, r.y1))
    return out


def span_boxes_pt(page):
    """整 span（一行内的同格式片段）bbox — 评审 IoU 口径的合理粒度。"""
    out = []
    rm = page.rotation_matrix
    for sp in page.get_texttrace():
        chars = [ch for ch in (sp.get("chars") or [])
                 if ch[0] not in (9, 10, 13, 32) and ch[3]]
        if not chars:
            continue
        r = pymupdf.Rect(
            min(c[3][0] for c in chars), min(c[3][1] for c in chars),
            max(c[3][2] for c in chars), max(c[3][3] for c in chars)) * rm
        if not r.is_empty:
            out.append((r.x0, r.y0, r.x1, r.y1))
    return out


def make_tiles(w_px, h_px, n, overlap):
    """n×n 切图，带 overlap。返回 [(x0,y0,x1,y1)]，px，整数边界。"""
    step = 1.0 / (1.0 + overlap * (n - 1))
    size_x = int(round(w_px * step))
    size_y = int(round(h_px * step))
    offs = []
    for i in range(n):
        offs.append((int(round(i * (w_px - size_x) / (n - 1))) if n > 1 else 0,
                     int(round(i * (h_px - size_y) / (n - 1))) if n > 1 else 0))
    tiles = []
    for oy, ox in offs:
        tiles.append((ox, oy, min(ox + size_x, w_px), min(oy + size_y, h_px)))
    return tiles


def iou(a, b):
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / area if area > 0 else 0.0


def run_dpi(page, boxes_pt, dpi, n_tiles, overlap):
    scale = dpi / 72.0
    pm = page.get_pixmap(dpi=dpi)
    w_px, h_px = pm.width, pm.height
    tiles = make_tiles(w_px, h_px, n_tiles, overlap)

    def pick_tile(cx, cy):
        for t in tiles:
            if t[0] <= cx < t[2] and t[1] <= cy < t[3]:
                return t
        return None

    round_err = 0.0
    outside = 0
    zero_iou = 0
    ious = []
    maxdev = 0.0
    for b in boxes_pt:
        cx = (b[0] + b[2]) / 2 * scale
        cy = (b[1] + b[3]) / 2 * scale
        t = pick_tile(cx, cy)
        if t is None:
            outside += 1
            continue
        # tile 内取整坐标
        lx0 = int(round(b[0] * scale - t[0]))
        ly0 = int(round(b[1] * scale - t[1]))
        lx1 = int(round(b[2] * scale - t[0]))
        ly1 = int(round(b[3] * scale - t[1]))
        # 反算回 pt
        back = ((t[0] + lx0) / scale, (t[1] + ly0) / scale,
                (t[0] + lx1) / scale, (t[1] + ly1) / scale)
        v = iou(b, back)
        ious.append(v)
        if v <= 0:
            zero_iou += 1
        dev = max(abs(back[0] - b[0]), abs(back[1] - b[1]),
                  abs(back[2] - b[2]), abs(back[3] - b[3]))
        maxdev = max(maxdev, dev)
        # 理论取整误差上限：1px / scale
        round_err = max(round_err, dev)
    ious_sorted = sorted(ious)
    return {
        "dpi": dpi,
        "scale": round(scale, 4),
        "px": [w_px, h_px],
        "n_tiles": len(tiles),
        "n_boxes": len(boxes_pt),
        "outside_tiles": outside,
        "n_compared": len(ious),
        "iou_min": round(ious_sorted[0], 6) if ious_sorted else None,
        "iou_p01": round(ious_sorted[max(0, int(len(ious_sorted) * 0.01) - 1)], 6) if ious_sorted else None,
        "iou_mean": round(sum(ious) / len(ious), 6) if ious else None,
        "n_iou_below_099": sum(1 for v in ious if v < 0.99),
        "n_iou_zero": zero_iou,
        "max_abs_dev_pt": round(maxdev, 4),
        "px_quantum_pt": round(1.0 / scale, 4),
        "headroom_vs_2pt": round(2.0 / (1.0 / scale), 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--tiles", type=int, default=2, help="n×n 切图")
    ap.add_argument("--overlap", type=float, default=0.2)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()

    doc = pymupdf.open(a.pdf)
    page = doc[a.page - 1]
    boxes = char_boxes_pt(page)
    sboxes = span_boxes_pt(page)
    print("样本: %s  page=%d  rect=%s  rotation=%d  chars=%d  spans=%d" % (
        os.path.basename(a.pdf), a.page,
        [round(v, 1) for v in page.rect], page.rotation, len(boxes), len(sboxes)))
    print("切图: %dx%d  overlap=%.2f" % (a.tiles, a.tiles, a.overlap))
    print()
    hdr = "%-6s %-7s %-12s %6s %8s %8s %8s %9s %9s %8s" % (
        "dpi", "scale", "px", "tiles", "iou_min", "iou_p01", "iou_mean",
        "<0.99", "maxdev_pt", "量子pt")
    print(hdr)
    print("-" * len(hdr))
    rows = []
    for dpi in (150, 300, 400, 600):
        r = run_dpi(page, boxes, dpi, a.tiles, a.overlap)
        rs = run_dpi(page, sboxes, dpi, a.tiles, a.overlap)
        r["span"] = rs
        rows.append(r)
        print("%-6d %-7.4f %-12s %6d %8.5f %8.5f %8.5f %9d %9.4f %8.4f" % (
            r["dpi"], r["scale"], "%dx%d" % tuple(r["px"]), r["n_tiles"],
            r["iou_min"] or 0, r["iou_p01"] or 0, r["iou_mean"] or 0,
            r["n_iou_below_099"], r["max_abs_dev_pt"], r["px_quantum_pt"]))
    print()
    print("== 整 span 粒度（评审 IoU 口径的合理粒度）==")
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        rs = r["span"]
        print("%-6d %-7.4f %-12s %6d %8.5f %8.5f %8.5f %9d %9.4f %8.4f" % (
            rs["dpi"], rs["scale"], "%dx%d" % tuple(rs["px"]), rs["n_tiles"],
            rs["iou_min"] or 0, rs["iou_p01"] or 0, rs["iou_mean"] or 0,
            rs["n_iou_below_099"], rs["max_abs_dev_pt"], rs["px_quantum_pt"]))
    print()
    print("判读：")
    for r in rows:
        q = r["px_quantum_pt"]
        rs = r["span"]
        print("  %3ddpi: 1px=%.4fpt | 2pt=%.1fpx 余量 | 字符级 maxdev=%.4fpt IoU_min=%.4f | "
              "span 级 maxdev=%.4fpt IoU_min=%.4f IoU_mean=%.4f 未过0.99=%d/%d" % (
                  r["dpi"], q, r["headroom_vs_2pt"], r["max_abs_dev_pt"], r["iou_min"],
                  rs["max_abs_dev_pt"], rs["iou_min"], rs["iou_mean"],
                  rs["n_iou_below_099"], rs["n_compared"]))
    if a.json:
        json.dump({"pdf": a.pdf, "page": a.page, "tiles": a.tiles,
                   "overlap": a.overlap, "rows": rows},
                  open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("\nJSON -> %s" % a.json)
    doc.close()


if __name__ == "__main__":
    main()
