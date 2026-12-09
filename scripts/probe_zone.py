# -*- coding: utf-8 -*-
"""probe_zone.py — 对**一处**标注做"分通道 + 多方向"探针，用来定位"到底是哪个通道、
在什么条件下"能读出某个符号（典型：竖排标注丢 Ø）。

## 为什么要这个工具（用户 2026-12-08 指令）
M50 p1 #11 `[16]Ø6±0.1`（竖排）三引擎都丢 Ø。此前只看了 hunyuan_l2 / paddle_l1 两路，
用户追问"Qwen2.5-VL 和 TeleOCR 的结果呢"——说明**只报两路是不够的**，必须五路齐。
且用户指示：**"当丢符号时"才走旋转归一**（A 路），不是无脑对所有条目转。

所以本工具输出"同一张图 × 全部 VLM 通道 × 4 种朝向/分辨率"的读数矩阵，
用数据决定：补读该在什么条件下触发、用哪个引擎。

## 变体（都为**真重采样**，不是插值放大）
  base300   : 300dpi 页图裁剪后 3x（= 链路现状的等价物，做基线对照）
  hi900     : PDF 局部 900dpi 重新光栅化（信息量 +3x）
  hi900_cw  : hi900 顺时针 90°（把竖排文字转成横排）
  hi900_ccw : hi900 逆时针 90°
  hi900_180 : hi900 旋转 180°（兜底）

## 用法
  python scripts/probe_zone.py --pdf <pdf> --page 1 --bbox 2551,1600,2668,1796 \
         --run out/_lp2_m50 --engines hunyuan_l2,qwen_l2b,teleocr_l3
  python scripts/probe_zone.py ... --golden-no 11        # 从 golden 取 bbox

注意：本工具**只出读数，不判对错**（D-01：判定由引擎批量结果 + 人眼终审）。
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

import pdf_channel as PC          # noqa: E402
import annot_grammar as AG        # noqa: E402

# 只问"写了什么"，不给字段模板（写模板会被 VLM 原样抄回来，实测两次）
PROMPT_VLM = "图中写了什么字和符号？照抄，一行写完。"
# TeleOCR 是任务分支模型，prompt 字面量决定任务（见 engines.TELEOCR_PROMPTS），前导换行不能丢
PROMPT_TELEOCR = "\nPlease output the text content from the image."

SYMBOLS = "Øø⌀∅ΦφR□◎⊕▱⌖⊥∥SR±"


def _gray(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def _write(path, img):
    ok, buf = cv2.imencode(".png", img)
    if ok:
        buf.tofile(path)
    return path


def build_variants(pdf, page, bbox, outdir, pad=30, hi_dpi=900):
    """返回 [(variant_name, png_path, w, h)]"""
    os.makedirs(outdir, exist_ok=True)
    rect = [bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad]
    out = []

    # base300：用 PDF 300dpi 重采样（与链路页图同源同口径），再 3x 放大
    r3 = PC.render_clip(pdf, page, rect, src_dpi=300, dpi=300,
                        outdir=os.path.join(outdir, "_r300"))
    g3 = _gray(r3["png"])
    g3 = cv2.resize(g3, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
    p = _write(os.path.join(outdir, "base300_x3.png"), g3)
    out.append(("base300_x3", p, g3.shape[1], g3.shape[0]))

    # hi900：真重采样
    r9 = PC.render_clip(pdf, page, rect, src_dpi=300, dpi=hi_dpi,
                        outdir=os.path.join(outdir, "_r900"))
    g9 = _gray(r9["png"])
    p = _write(os.path.join(outdir, "hi900.png"), g9)
    out.append(("hi900", p, g9.shape[1], g9.shape[0]))

    for name, flag in (("hi900_cw", cv2.ROTATE_90_CLOCKWISE),
                       ("hi900_ccw", cv2.ROTATE_90_COUNTERCLOCKWISE),
                       ("hi900_180", cv2.ROTATE_180)):
        g = cv2.rotate(g9, flag)
        # 旋转后补白边：VLM 对贴边字敏感（裁切处笔画缺失会被读成别的字）
        g = cv2.copyMakeBorder(g, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
        p = _write(os.path.join(outdir, name + ".png"), g)
        out.append((name, p, g.shape[1], g.shape[0]))
    return out


def run_engine(engine, variants, max_tokens=200):
    import gpu_lease
    prompt = PROMPT_TELEOCR if engine.startswith("teleocr") else PROMPT_VLM
    reqs = [{"image": p, "prompt": prompt, "max_tokens": max_tokens}
            for _n, p, _w, _h in variants]
    outs = gpu_lease.run_batch(engine, reqs)
    rows = []
    for (name, _p, w, h), o in zip(variants, outs):
        txt = (o.get("text") or "").strip().replace("\n", " ")
        rows.append({"variant": name, "w": w, "h": h, "text": txt,
                     "finish": o.get("finish_reason"), "trunc": bool(o.get("truncated")),
                     "sym": "".join(sorted({c for c in txt if c in SYMBOLS}))})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--bbox", default=None, help="x0,y0,x1,y1 @300dpi")
    ap.add_argument("--golden", default=os.path.join(ROOT, "golden", "2 M50.json"))
    ap.add_argument("--golden-no", type=int, default=None)
    ap.add_argument("--golden-page", default="p1")
    ap.add_argument("--engines", default="hunyuan_l2,qwen_l2b,teleocr_l3")
    ap.add_argument("--outdir", default=os.path.join(ROOT, "tmp", "probe"))
    ap.add_argument("--pad", type=int, default=30)
    ap.add_argument("--dpi", type=int, default=900)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.golden_no is not None:
        g = json.load(open(a.golden, encoding="utf-8"))
        e = [x for x in g["pages"][a.golden_page] if x["no"] == a.golden_no][0]
        bbox = [int(v) for v in e["bbox"]]
        print("golden #%d %r bbox=%s" % (e["no"], e["text"], bbox))
    else:
        bbox = [int(float(v)) for v in a.bbox.split(",")]

    variants = build_variants(a.pdf, a.page, bbox, a.outdir, a.pad, a.dpi)
    print("\n变体：")
    for n, p, w, h in variants:
        print("  %-11s %4dx%-4d %s" % (n, w, h, p))

    result = {}
    for eng in [x.strip() for x in a.engines.split(",") if x.strip()]:
        try:
            rows = run_engine(eng, variants)
        except Exception as ex:
            print("\n### %s 失败：%s" % (eng, ex))
            result[eng] = {"error": str(ex)}
            continue
        result[eng] = rows
        print("\n### %s" % eng)
        for r in rows:
            print("  %-11s %s  finish=%s%s"
                  % (r["variant"], ("%-28r" % r["text"])[:30], r["finish"],
                     "  SYM=" + r["sym"] if r["sym"] else ""))

    # 汇总矩阵：行=变体，列=引擎
    engs = [k for k, v in result.items() if isinstance(v, list)]
    if engs:
        print("\n=== 矩阵（哪一行读出了符号）===")
        vs = [n for n, _p, _w, _h in variants]
        print("| 变体 | 分辨率 | " + " | ".join(engs) + " |")
        print("|---|---|" + "---|" * len(engs))
        for i, vn in enumerate(vs):
            res = [result[e][i] for e in engs]
            wh = result[engs[0]][i]
            print("| %s | %dx%d | %s |"
                  % (vn, wh["w"], wh["h"],
                     " | ".join("`%s`" % (r["text"] or "—")[:22] for r in res)))

    mp = os.path.join(a.outdir, "matrix.json")
    json.dump({"pdf": a.pdf, "page": a.page, "bbox": bbox,
               "variants": [{"name": n, "png": p, "w": w, "h": h}
                            for n, p, w, h in variants],
               "engines": result}, open(mp, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n写出 %s" % mp)


if __name__ == "__main__":
    main()
