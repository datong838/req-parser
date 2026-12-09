# -*- coding: utf-8 -*-
"""shot_one.py — 单条 golden 截取证图（给用户人眼终审用）。

不做任何判定，只出图：
  ctx   —— 300dpi 页图 + 外扩上下文，画框
  hi    —— bbox 局部 PDF 重新光栅化（真超采样，不是插值放大）
同时把该 bbox 附近的各引擎 token 原样打出来（引擎产物，非 AI 读图）。

用法：
  python scripts/shot_one.py --req "2 M50" --no 11 --pdf <path> --run out/_lp2_m50
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

import pdf_channel as PC  # noqa: E402


def imread_cn(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def imwrite_cn(p, img):
    ok, buf = cv2.imencode(os.path.splitext(p)[1] or ".png", img)
    if ok:
        buf.tofile(p)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", default=None)
    ap.add_argument("--no", type=int, required=True)
    ap.add_argument("--page", default="p1")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--pad-ctx", type=int, default=380)
    ap.add_argument("--pad-hi", type=int, default=26)
    ap.add_argument("--dpi", type=int, default=900)
    a = ap.parse_args()

    gp = a.golden or os.path.join(ROOT, "golden", "2 M50.json")
    g = json.load(open(gp, encoding="utf-8"))
    e = [x for x in g["pages"][a.page] if x["no"] == a.no][0]
    fr = e["bbox"]
    print("golden #%d  text=%r  bbox=%s  note=%s"
          % (e["no"], e["text"], fr, e.get("note", "")))

    # 1) 上下文图（原 300dpi 页图，不缩放）
    pg = os.path.join(a.run, a.page, "pages")
    png = os.path.join(pg, sorted(f for f in os.listdir(pg) if f.endswith(".png"))[0])
    img = imread_cn(png)
    H, W = img.shape[:2]
    p = a.pad_ctx
    box = [max(0, fr[0] - p), max(0, fr[1] - p), min(W, fr[2] + p), min(H, fr[3] + p)]
    ctx = img[box[1]:box[3], box[0]:box[2]].copy()
    cv2.rectangle(ctx, (fr[0] - box[0], fr[1] - box[1]), (fr[2] - box[0], fr[3] - box[1]),
                  (0, 0, 230), 2)
    out1 = os.path.join(ROOT, "tmp", "shot_%d_ctx.png" % a.no)
    imwrite_cn(out1, ctx)
    print("ctx  %s  %dx%d  (页图 %dx%d)" % (out1, ctx.shape[1], ctx.shape[0], W, H))

    # 2) 局部真超采样（PDF 重新光栅化）
    pad = a.pad_hi
    rect = [fr[0] - pad, fr[1] - pad, fr[2] + pad, fr[3] + pad]
    r = PC.render_clip(a.pdf, int(a.page[1:]), rect, src_dpi=300, dpi=a.dpi,
                       outdir=os.path.join(ROOT, "tmp", "_clip"))
    out2 = os.path.join(ROOT, "tmp", "shot_%d_%ddpi.png" % (a.no, a.dpi))
    imwrite_cn(out2, imread_cn(r["png"]))
    print("hi   %s  %dx%d  dpi=%d (相对300dpi 提升 %.1fx)"
          % (out2, r["width"], r["height"], a.dpi, r["scale"]))

    # 3) 该 bbox 附近的各引擎 token 原样（引擎产物，不是读图）
    print("\n=== 附近 token（各引擎原样输出；坐标已统一到 300dpi 像素）===")
    pad2 = 70
    raw = os.path.join(a.run, a.page, "reads_raw_%s.json" % a.page)
    if not os.path.exists(raw):
        print("  (没有 %s)" % raw)
        return
    d = json.load(open(raw, encoding="utf-8"))
    # 各通道坐标口径：实测全部已是 300dpi 像素（pdf_text 最大 x=3266 > 页宽点数 842，
    # 若按点坐标解释必然越界）。早期误以为 pdf_text 是点坐标，乘 300/72 会把框放大 4.17 倍。
    SCALE = {}
    for name, toks in d.get("engines", {}).items():
        k = SCALE.get(name, 1.0)
        hit = []
        for t in toks:
            b = t.get("bbox") or []
            if len(b) != 4 or (b[2] - b[0]) <= 0:
                continue
            b = [v * k for v in b]
            if b[2] < fr[0] - pad2 or b[0] > fr[2] + pad2:
                continue
            if b[3] < fr[1] - pad2 or b[1] > fr[3] + pad2:
                continue
            hit.append((b, t))
        hit.sort(key=lambda x: (x[0][0], x[0][1]))
        print("  [%s] %d 条" % (name, len(hit)))
        for b, t in hit[:14]:
            extra = "" if t.get("vote_scope") is None else " vote_scope=%s" % t["vote_scope"]
            print("      %-16r bbox=%s%s"
                  % (t.get("text"), [int(v) for v in b], extra))


if __name__ == "__main__":
    main()
