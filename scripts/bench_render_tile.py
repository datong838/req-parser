# -*- coding: utf-8 -*-
"""渲染 + 切图 CPU 成本实测（P0 调研 §二十二）。

背景：§二十一 dry-run 指出 `RENDER_ONLY` 占 2/3，"主要矛盾是渲染+切图+OCR 算力"，
     但**这条主线上一分钱成本数据都没有**。本脚本只测 CPU 侧（渲染/切图/编码），
     不碰 GPU（L1/L2 引擎未接入），目的：给出批次规划的**分母**。

测什么（每件取首页，与 dry-run 口径一致）：
  A. 直读成本      get_texttrace() / get_drawings()  —— 对照"直读几乎免费"
  B. 整页渲染      page.get_pixmap(dpi=300, RGB, 无 alpha)
  C. 整页编码      pix.tobytes("png")  —— 落盘/入库的体积与时延
  D. 切图策略 A     每 tile 单独 get_pixmap(clip=...)  （16 次重跑显示列表）
  E. 切图策略 B     整页渲染一次 → numpy 裁切 → 逐 tile PNG 编码
  F. 内存          peak_wset 增量（每 worker 的规划输入）

判据：取 3 次最小值（缓存已热），报 min 与中位数；不报平均（偶发调度抖动会污染）。

用法：
    python scripts/bench_render_tile.py --dir "../../projects/工程实例" \
        --out out/bench_render_tile.json --md out/bench_render_tile.md
"""
import argparse
import glob
import io
import json
import os
import statistics
import sys
import time

import numpy as np
import psutil
import pymupdf
from PIL import Image

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))

from probe_tile_overlap import tiles_for  # noqa: E402

DPI = 300
N = 4
OVERLAP = 0.10


def _timed(fn, repeat=3):
    """返回 (min_s, median_s, last_result)。"""
    ts = []
    res = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        res = fn()
        ts.append(time.perf_counter() - t0)
    return min(ts), statistics.median(ts), res


def bench_file(path, dpi=DPI, n=N, overlap=OVERLAP):
    doc = pymupdf.open(path)
    pg = doc[0]
    proc = psutil.Process()
    rss0 = proc.memory_info().rss
    peak0 = proc.memory_info().peak_wset

    rec = {
        "file": os.path.basename(path),
        "bytes": os.path.getsize(path),
        "pages": doc.page_count,
        "w_pt": round(pg.rect.width, 1),
        "h_pt": round(pg.rect.height, 1),
        "rotation": pg.rotation,
    }

    # A. 直读
    ta, _, trace = _timed(lambda: pg.get_texttrace())
    td, _, _ = _timed(lambda: pg.get_drawings())
    rec["n_spans_trace"] = len(trace)
    rec["t_texttrace_ms"] = round(ta * 1000, 1)
    rec["t_drawings_ms"] = round(td * 1000, 1)
    rec["path_pts"] = sum(len(sp["chars"]) for sp in trace if sp.get("chars"))

    # B. 整页渲染（含首次预热丢弃）
    pg.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    tr, _, pix = _timed(lambda: pg.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False))
    W, H, nc = pix.width, pix.height, pix.n
    rec.update({"t_render_ms": round(tr * 1000, 1), "px_w": W, "px_h": H, "mpix": round(W * H / 1e6, 2)})

    # C. 整页编码
    te, _, png = _timed(lambda: pix.tobytes("png"))
    rec["t_png_full_ms"] = round(te * 1000, 1)
    rec["png_full_kb"] = round(len(png) / 1024, 1)
    rec["t_jpg_full_ms"] = round(_timed(lambda: pix.tobytes("jpeg", jpg_quality=90))[0] * 1000, 1)

    # D/E. 切图
    tls = tiles_for(W, H, n, overlap)
    scale = 72.0 / dpi

    def per_tile_render():
        for (x0, y0, x1, y1) in tls:
            r = pg.get_pixmap(
                clip=pymupdf.Rect(x0 * scale, y0 * scale, x1 * scale, y1 * scale),
                dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
            _ = r.samples  # 强制落地
        return None

    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(H, W, nc)
    buf = io.BytesIO()
    tile_kb = [0]

    def crop_encode():
        total = 0
        for (x0, y0, x1, y1) in tls:
            sub = arr[int(y0):int(y1), int(x0):int(x1)]
            buf.seek(0)
            buf.truncate()
            Image.fromarray(sub).save(buf, "PNG")
            total += buf.tell()
        tile_kb[0] = total / 1024
        return None

    tA, _, _ = _timed(per_tile_render, repeat=2)
    tB, _, _ = _timed(crop_encode, repeat=2)

    def crop_only():
        """OCR 引擎直接吃数组：只裁切 + 转连续内存（引擎取行指针前必做），不编码。"""
        for (x0, y0, x1, y1) in tls:
            sub = np.ascontiguousarray(arr[int(y0):int(y1), int(x0):int(x1)])
            _ = sub.shape
        return None

    tC, _, _ = _timed(crop_only, repeat=3)

    rec.update({
        "n_tiles": len(tls),
        "tiles_pertile_render_ms": round(tA * 1000, 1),
        "tiles_crop_encode_ms": round(tB * 1000, 1),
        "tiles_crop_only_ms": round(tC * 1000, 1),
        "png_tiles_kb": round(tile_kb[0], 1),
        "redundancy_x": round(tile_kb[0] / max(1e-6, len(png) / 1024), 3),
    })

    # F. 内存（峰值增量，Windows 下 peak_wset 才准）
    peak = proc.memory_info().peak_wset
    rec["peak_delta_mb"] = round((peak - peak0) / 1048576, 1)
    rec["rss_delta_mb"] = round((proc.memory_info().rss - rss0) / 1048576, 1)

    doc.close()
    return rec


def summarize(rows):
    def agg(key):
        v = [r[key] for r in rows if r.get(key) is not None]
        return {"min": round(min(v), 1), "median": round(statistics.median(v), 1),
                "max": round(max(v), 1), "sum": round(sum(v), 1)} if v else None

    return {
        "n_files": len(rows),
        "n_pages": sum(r["pages"] for r in rows),
        "t_texttrace_ms": agg("t_texttrace_ms"),
        "t_drawings_ms": agg("t_drawings_ms"),
        "t_render_ms": agg("t_render_ms"),
        "t_png_full_ms": agg("t_png_full_ms"),
        "t_jpg_full_ms": agg("t_jpg_full_ms"),
        "tiles_pertile_render_ms": agg("tiles_pertile_render_ms"),
        "tiles_crop_encode_ms": agg("tiles_crop_encode_ms"),
        "tiles_crop_only_ms": agg("tiles_crop_only_ms"),
        "png_full_kb": agg("png_full_kb"),
        "png_tiles_kb": agg("png_tiles_kb"),
        "peak_delta_mb": agg("peak_delta_mb"),
        "mpix": agg("mpix"),
    }


def mem_probe(path, dpi=DPI, n=N, overlap=OVERLAP):
    """单个子进程内量 RSS：基线 → 整页渲染后 → 16 tile 转连续内存后。

    为什么必须开子进程：`peak_wset` 是**进程生命周期**高水位，主进程跑第 2 件起
    永远是 0 增量（第一件就把高水位顶满了），拿它算每 worker 内存是错的。
    """
    import subprocess
    child = r"""
import json, os, sys
import numpy as np, psutil, pymupdf
sys.path.insert(0, sys.argv[2])
from probe_tile_overlap import tiles_for
p = sys.argv[1]
proc = psutil.Process()
r = {"file": os.path.basename(p)}
r["rss0_mb"] = proc.memory_info().rss / 1048576
doc = pymupdf.open(p); pg = doc[0]
pix = pg.get_pixmap(dpi=%d, colorspace=pymupdf.csRGB, alpha=False)
r["rss_render_mb"] = proc.memory_info().rss / 1048576
W, H, nc = pix.width, pix.height, pix.n
arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(H, W, nc)
tiles = [np.ascontiguousarray(arr[int(y0):int(y1), int(x0):int(x1)])
         for (x0, y0, x1, y1) in tiles_for(W, H, %d, %f)]
r["rss_tiles_mb"] = proc.memory_info().rss / 1048576
r["hold_mb"] = sum(t.nbytes for t in tiles) / 1048576
r["pixmap_mb"] = pix.samples.__len__() / 1048576
print(json.dumps(r))
""" % (dpi, n, overlap)
    out = subprocess.run([sys.executable, "-c", child, path, os.path.join(BASE, "scripts")],
                         capture_output=True, text=True)
    line = [x for x in out.stdout.strip().splitlines() if x.startswith("{")]
    if not line:
        raise RuntimeError(out.stderr.strip()[-300:])
    return json.loads(line[-1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.join(BASE, "..", "..", "projects", "工程实例"))
    ap.add_argument("--out", default=os.path.join(BASE, "out", "bench_render_tile.json"))
    ap.add_argument("--md", default=os.path.join(BASE, "out", "bench_render_tile.md"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--mem", action="store_true", help="只跑内存探针（每件一个子进程）")
    ap.add_argument("--scan", action="store_true", help="只跑 dpi 缩放扫描（150/300/600）")
    args = ap.parse_args()

    files = []
    for f in glob.glob(os.path.join(args.dir, "**", "*"), recursive=True):
        if os.path.isdir(f) or "__MACOSX" in f or not f.lower().endswith(".pdf"):
            continue
        files.append(f)
    files.sort()
    if args.limit:
        files = files[: args.limit]

    rows = []
    if args.scan:
        srows = []
        for i, f in enumerate(files, 1):
            doc = pymupdf.open(f)
            pg = doc[0]
            n_paths = len(pg.get_drawings())
            r = {"file": os.path.basename(f), "paths": n_paths}
            for dpi in (150, 300, 600):
                # 每个 dpi 先预热一次：否则第一个 dpi 吃掉字体/图像解码缓存初始化，
                # 实测会把 150dpi 显示成比 300dpi 还慢（图像页尤其明显，纯属顺序效应）。
                pg.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
                pix = pg.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
                tr, _, _ = _timed(lambda: pg.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False), 2)
                tp, _, _ = _timed(lambda: pix.tobytes("png"), 2)
                r["dpi%d" % dpi] = {"ms": round(tr * 1000, 1), "png_ms": round(tp * 1000, 1),
                                    "mpix": round(pix.width * pix.height / 1e6, 2),
                                    "png_kb": round(len(pix.tobytes("png")) / 1024, 1)}
            doc.close()
            srows.append(r)
            print("[%2d/%d] %-44s p=%-6d 150:%6.1f 300:%6.1f 600:%6.1f ms"
                  % (i, len(files), r["file"][:44], n_paths, r["dpi150"]["ms"], r["dpi300"]["ms"], r["dpi600"]["ms"]),
                  flush=True)
        out_scan = args.out.replace(".json", "_dpiscan.json")
        with open(out_scan, "w", encoding="utf-8") as fh:
            json.dump(srows, fh, ensure_ascii=False, indent=1)
        print("\n落盘：%s" % out_scan)
        return

    if args.mem:
        mrows = []
        for i, f in enumerate(files, 1):
            r = mem_probe(f)
            mrows.append(r)
            print("[%2d/%d] %-44s 渲染后 +%5.1fMB  tile后 +%5.1fMB  (pixmap %5.1f / tiles %5.1f)"
                  % (i, len(files), r["file"][:44], r["rss_render_mb"] - r["rss0_mb"],
                     r["rss_tiles_mb"] - r["rss0_mb"], r["pixmap_mb"], r["hold_mb"]), flush=True)
        out_mem = args.out.replace(".json", "_mem.json")
        with open(out_mem, "w", encoding="utf-8") as fh:
            json.dump({"rows": mrows,
                       "peak_render_mb": max(r["rss_render_mb"] - r["rss0_mb"] for r in mrows),
                       "peak_tiles_mb": max(r["rss_tiles_mb"] - r["rss0_mb"] for r in mrows)},
                      fh, ensure_ascii=False, indent=1)
        print("\n落盘：%s" % out_mem)
        return

    for i, f in enumerate(files, 1):
        try:
            r = bench_file(f)
            rows.append(r)
            print("[%2d/%d] %-46s render %6.1fms  tiles %6.1fms  peak +%5.1fMB"
                  % (i, len(files), r["file"][:46], r["t_render_ms"],
                     r["tiles_crop_encode_ms"], r["peak_delta_mb"]), flush=True)
        except Exception as e:  # noqa: BLE001
            print("[%2d/%d] %-46s ERROR %s" % (i, len(files), os.path.basename(f)[:46], e), flush=True)

    s = summarize(rows)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"summary": s, "rows": rows}, fh, ensure_ascii=False, indent=1)

    with open(args.md, "w", encoding="utf-8") as fh:
        fh.write("# 渲染 + 切图 CPU 成本实测（%d 件 / 首页）\n\n" % len(rows))
        fh.write("| 文件 | 页 | pt | MPix | 直读ms | 渲染ms | 整页PNG ms/KB | tile渲染ms | tile裁编ms | tile裁切ms | tiles KB | peak+MB |\n")
        fh.write("|---|---|---|---|---|---|---|---|---|---|---|---|\n")
        for r in rows:
            fh.write("| `%s` | %d | %.0f×%.0f | %.2f | %.1f | %.1f | %.1f / %.0f | %.1f | %.1f | %.1f | %.0f | %.1f |\n" % (
                r["file"], r["pages"], r["w_pt"], r["h_pt"], r["mpix"], r["t_texttrace_ms"],
                r["t_render_ms"], r["t_png_full_ms"], r["png_full_kb"],
                r["tiles_pertile_render_ms"], r["tiles_crop_encode_ms"], r["tiles_crop_only_ms"],
                r["png_tiles_kb"], r["peak_delta_mb"]))
        fh.write("\n## 汇总\n\n```json\n%s\n```\n" % json.dumps(s, ensure_ascii=False, indent=1))

    print("\n=== 汇总 ===")
    print(json.dumps(s, ensure_ascii=False, indent=1))
    print("\n落盘：%s / %s" % (args.out, args.md))


if __name__ == "__main__":
    main()
