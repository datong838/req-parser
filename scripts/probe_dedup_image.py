# -*- coding: utf-8 -*-
"""入口去重的**图像通道**实测（P0 调研，§十四 的下游验证之二）。

背景（第一轮文本通道实测得出的事实）：
  21 件真实图纸里 **只有 7 件有文本可嵌入**，其余 14 件 `chars=0`（文字全转曲线）。
  而 **T01~T05 的 10 件「正确/错误配对」全部在这 14 件里**。
  也就是说：入口去重对 2/3 的件，**文本通道完全失效，只能靠图像指纹**。

本节要回答的问题：
  **图像指纹会不会把「同零件的正确版/错误版」判成重复？**
  这是全链路里代价最高的误判：错误版图纸正是本该被审出来的那个件，
  把它当重复丢掉 = 审计失效且无人知晓。

方法：
  pHash（DCT 低频中位数）、dHash（梯度）、aHash（均值），三种都是 64bit，
  比较汉明距离。工程图有大量留白，所以同时测「整页」与「先裁内容 bbox」两种。

用法：
    python scripts/probe_dedup_image.py --dir "../../projects/工程实例" --json out/probe_dedup_img.json
"""
import argparse
import glob
import io
import json
import os
import re
import sys

import numpy as np

import pymupdf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PAIR_RE = re.compile(r"^(T\d\d)_(.+?)-(正确|错误)图纸$")


# ---------- 三种感知哈希 ----------
def _dct_matrix(n):
    """DCT-II 变换矩阵（n×n），避免依赖 scipy。"""
    k = np.arange(n).reshape(-1, 1)
    x = np.arange(n).reshape(1, -1)
    m = np.cos(np.pi * (2 * x + 1) * k / (2 * n))
    m[0, :] *= 1 / np.sqrt(2)
    return m * np.sqrt(2.0 / n)


_DCT32 = _dct_matrix(32)


def render_gray(page, size=32, dpi=72, clip=None):
    """渲染为 size×size 灰度浮点。先按原比例渲染再缩放到 size²，避免拉伸失真。"""
    mat = pymupdf.Matrix(1, 1)
    rect = page.rect if clip is None else pymupdf.Rect(clip)
    if rect.is_empty or rect.width <= 0 or rect.height <= 0:
        return None
    # 保持长宽比：短边缩到 size
    s = size / max(rect.width, rect.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(s, s), clip=rect, colorspace=pymupdf.csGRAY, alpha=False)
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).astype(np.float32)
    # 补白到 size²（居中），保证哈希可比
    out = np.full((size, size), 255.0, dtype=np.float32)
    h, w = a.shape[:2]
    y0, x0 = (size - h) // 2, (size - w) // 2
    out[max(0, y0):max(0, y0) + h, max(0, x0):max(0, x0) + w] = a[:max(0, size - max(0, y0)), :max(0, size - max(0, x0))]
    return out


def phash(g):
    d = _DCT32 @ g @ _DCT32.T
    low = d[:8, :8].flatten()
    med = np.median(low[1:])          # 排除 DC 分量
    return int("".join("1" if v > med else "0" for v in low), 2)


def dhash(g):
    r = g[:, ::-1] if False else g
    diff = r[:, 1:] > r[:, :-1]
    bits = diff[:8, :8].flatten() if diff.shape[0] >= 8 and diff.shape[1] >= 8 else diff.flatten()[:64]
    bits = np.pad(bits, (0, 64 - bits.size), constant_values=False)
    return int("".join("1" if b else "0" for b in bits), 2)


def ahash(g):
    med = g.mean()
    bits = (g > med).flatten()[:64]
    return int("".join("1" if b else "0" for b in bits), 2)


def ham(a, b):
    return bin(a ^ b).count("1")


def content_bbox(page):
    """内容区 bbox：文本 bbox ∪ 绘制 bbox，去掉外围留白。"""
    rs = []
    for sp in page.get_texttrace():
        if sp.get("bbox"):
            rs.append(pymupdf.Rect(sp["bbox"]) * page.rotation_matrix)
    for it in page.get_drawings():
        r = it.get("rect")
        if r:
            rs.append(pymupdf.Rect(r))
    for it in page.get_image_info():
        if it.get("bbox"):
            rs.append(pymupdf.Rect(it["bbox"]))
    if not rs:
        return None
    u = rs[0]
    for r in rs[1:]:
        u |= r
    u &= page.rect
    return None if u.is_empty else u


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--json", default="")
    ap.add_argument("--page", type=int, default=0, help="取第几页（0 基），多页件默认首页")
    args = ap.parse_args()

    seen = {}
    for f in glob.glob(os.path.join(args.dir, "**", "*"), recursive=True):
        if os.path.isdir(f) or "__MACOSX" in f or not f.lower().endswith(".pdf"):
            continue
        seen.setdefault(os.path.realpath(f), f)
    files = sorted(seen.values())

    items = []
    print("=== 1. 三种哈希（整页 / 裁内容区）===")
    print("  %-40s %-6s %-18s %-18s" % ("file", "页", "整页 pHash(hex)", "内容区 pHash"))
    for f in files:
        name = os.path.basename(f)
        d = pymupdf.open(f)
        if args.page >= len(d):
            d.close()
            continue
        pg = d[args.page]
        pw, ph = pg.rect.width, pg.rect.height
        g_full = render_gray(pg)
        bb = content_bbox(pg)
        g_crop = render_gray(pg, clip=bb) if bb else None
        d.close()
        if g_full is None:
            continue
        rec = {
            "name": name, "path": f,
            "p_full": phash(g_full), "d_full": dhash(g_full), "a_full": ahash(g_full),
        }
        if g_crop is not None:
            rec.update({"p_crop": phash(g_crop), "d_crop": dhash(g_crop), "a_crop": ahash(g_crop),
                        "crop_ratio": round(bb.width * bb.height / max(pw * ph, 1e-6), 3)})
        items.append(rec)
        print("  %-40s %-6d %-18s %-18s" % (
            name[:40], args.page + 1,
            "%016x" % rec["p_full"], ("%016x" % rec.get("p_crop", 0)) if g_crop is not None else "—"))

    n = len(items)
    print("\n  共 %d 件" % n)

    # ---------- 2. 配对分析 ----------
    def grp(name):
        m = PAIR_RE.match(os.path.splitext(name)[0])
        return m.group(1) if m else None

    def kind(name):
        m = PAIR_RE.match(os.path.splitext(name)[0])
        return m.group(3) if m else None

    print("\n=== 2. T01~T05「正确/错误」配对：图像距离（**必须大于同件阈值**）===")
    print("  %-10s %-10s %-12s %-12s %-12s" % ("配对", "类型", "pHash距离", "dHash距离", "aHash距离"))
    pair_rows = []
    for i in range(n):
        for j in range(i + 1, n):
            gi, gj = grp(items[i]["name"]), grp(items[j]["name"])
            if gi and gi == gj:
                ki, kj = kind(items[i]["name"]), kind(items[j]["name"])
                r = {
                    "pair": gi, "a": items[i]["name"], "b": items[j]["name"],
                    "type": "%s↔%s" % (ki, kj),
                    "p_full": ham(items[i]["p_full"], items[j]["p_full"]),
                    "d_full": ham(items[i]["d_full"], items[j]["d_full"]),
                    "a_full": ham(items[i]["a_full"], items[j]["a_full"]),
                }
                if "p_crop" in items[i] and "p_crop" in items[j]:
                    r["p_crop"] = ham(items[i]["p_crop"], items[j]["p_crop"])
                pair_rows.append(r)
                print("  %-10s %-10s %-12d %-12d %-12d %s" % (
                    gi, r["type"], r["p_full"], r["d_full"], r["a_full"],
                    ("pHash(crop)=%d" % r["p_crop"]) if "p_crop" in r else ""))

    if pair_rows:
        pv = [r["p_full"] for r in pair_rows]
        print("\n  配对 pHash 距离：min=%d  mean=%.1f  max=%d" % (min(pv), sum(pv) / len(pv), max(pv)))
        # 差分配对里，改的是「几处尺寸/标注」；差异越小越危险
        worst = min(pair_rows, key=lambda r: r["p_full"])
        print("  **最危险的一对**（距离最小 = 最像）：%s %s  pHash=%d" % (
            worst["pair"], worst["type"], worst["p_full"]))

    # ---------- 3. 全矩阵：异类距离 vs 配对距离 ----------
    print("\n=== 3. 全矩阵距离分布（找阈值）===")
    print("  %-14s %-8s %-8s %-8s %-8s" % ("口径", "min", "p05", "median", "max"))
    all_p, all_d, all_a = [], [], []
    for i in range(n):
        for j in range(i + 1, n):
            all_p.append(ham(items[i]["p_full"], items[j]["p_full"]))
            all_d.append(ham(items[i]["d_full"], items[j]["d_full"]))
            all_a.append(ham(items[i]["a_full"], items[j]["a_full"]))
    for tag, arr in (("pHash", all_p), ("dHash", all_d), ("aHash", all_a)):
        a = np.array(arr)
        print("  %-14s %-8d %-8.1f %-8.1f %-8d" % (
            tag, a.min(), np.percentile(a, 5), np.median(a), a.max()))

    pair_p = [r["p_full"] for r in pair_rows]
    if pair_p:
        nonpair_p = []
        for i in range(n):
            for j in range(i + 1, n):
                gi, gj = grp(items[i]["name"]), grp(items[j]["name"])
                if not (gi and gi == gj):
                    nonpair_p.append(ham(items[i]["p_full"], items[j]["p_full"]))
        print("\n  同零件配对 pHash 距离：%s" % sorted(pair_p))
        print("  非配对   pHash 距离：min=%d  p05=%.1f  median=%.1f" % (
            min(nonpair_p), np.percentile(nonpair_p, 5), np.median(nonpair_p)))
        print("\n  → 若按 pHash 距离 <= X 判「疑似重复」，X 必须 **小于** 最小配对距离 %d" % min(pair_p))
        print("     否则「正确/错误」配对会被打成重复（=11 件里丢掉 5 件，且丢的是错误图纸）。")

    # ---------- 4. 阈值扫描：命中件数 + 是否误伤配对 ----------
    print("\n=== 4. 阈值扫描（pHash 整页）===")
    print("  %-8s %-10s %-10s %s" % ("距离<=", "簇数", "涉及件数", "误伤配对数"))
    for th in (2, 4, 6, 8, 10, 12, 14, 16):
        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for i in range(n):
            for j in range(i + 1, n):
                if ham(items[i]["p_full"], items[j]["p_full"]) <= th:
                    a, b = find(i), find(j)
                    if a != b:
                        parent[a] = b
        cl = {}
        for i in range(n):
            cl.setdefault(find(i), []).append(i)
        multi = [v for v in cl.values() if len(v) > 1]
        involved = sum(len(v) for v in multi)
        bad = sum(1 for v in multi for i in v for j in v
                  if i < j and grp(items[i]["name"]) and grp(items[i]["name"]) == grp(items[j]["name"]))
        print("  %-8d %-10d %-10d %s" % (th, len(cl), involved, ("⚠️ %d" % bad) if bad else "0"))

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        out = {"items": items, "pairs": pair_rows,
               "dist": {"pHash": all_p, "dHash": all_d, "aHash": all_a}}
        tmp = args.json + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1, default=int)
        os.replace(tmp, args.json)
        print("\n已写出 %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
