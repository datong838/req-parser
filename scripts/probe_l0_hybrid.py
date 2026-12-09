# -*- coding: utf-8 -*-
"""probe_l0_hybrid.py — HYBRID 双通道必要性实测（P0 调研，配套 v2 §十五）

问题：`HYBRID` 类（文本层可信但标题栏区无文本）如果只走直读，会漏掉多少字？
方法：同页跑两条通道，比对到字符级——
  通道 1（直读）：pymupdf `get_texttrace()` 的**逐字符 bbox**
  通道 2（渲染 OCR）：300dpi 渲染 + PaddleOCR

判定：OCR token 的 bbox 与任一"直读字符 bbox"相交（面积交叠 > 50% 的 token 面积）
即算 `matched`，否则算 `only_ocr`（= 直读漏掉的）。反向 `only_text` = OCR 漏掉但文本层有的。

结论口径：
  - `only_ocr` 占比高 → 单通道直读会漏，双通道必要
  - `matched` 占比高 → 文本层优先融合可行（重合处用文本层，精度更高）

用法：
  python scripts/probe_l0_hybrid.py "<pdf>" [--page 1] [--dpi 300] [--lang ch]
"""
import argparse
import json
import os
import sys

import pymupdf

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


def text_char_boxes(page):
    """逐字符 bbox（**已过 rotation_matrix**，与渲染图同一坐标系）。

    坑（本机实测）：`get_texttrace()` / `get_text('dict')` 返回的是**未旋转**页面坐标
    （mediabox 空间），而 `page.get_pixmap()` 渲染的是**旋转后**的 `page.rect`。
    本批客户图纸里 `26111A00257` 就是 `rotation=90`——不过 rotation_matrix 换算，
    文本层 bbox 与渲染像素坐标会整体错位，比对结果会变成"0% 匹配"（假阴性）。
    """
    rm = page.rotation_matrix
    out = []
    for sp in page.get_texttrace():
        for ch in sp.get("chars") or []:
            cp = ch[0]
            if cp in (9, 10, 13, 32):
                continue
            bb = ch[3]
            if not bb:
                continue
            r = pymupdf.Rect(bb) * rm
            out.append((r.x0, r.y0, r.x1, r.y1))
    return out


def _area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0)


def match_tokens(tokens, char_boxes, scale):
    """OCR token bbox(px) → pt，与字符 bbox 求**面积覆盖**。返回 (matched, only_ocr)。

    坑（本机实测）：首版用"与任一字符 bbox 的最大交叠 / token 面积"，
    长 token（OCR 常把整行 NOTE 识别成一块）与单字符只交叠一点点 → 全判未匹配，
    得到"matched=1.6%"的假阴性。正确口径是**覆盖面积求和**：
        covered = Σ inter(token, char) / area(token)
    token 内一半以上面积有文本层字符 → matched。
    """
    matched, only = [], []
    for t in tokens:
        px = t["bbox"]
        bb = (px[0] / scale, px[1] / scale, px[2] / scale, px[3] / scale)
        a = _area(bb)
        covered = 0.0
        for cb in char_boxes:
            i = _inter(bb, cb)
            if i > 0:
                covered += i
        frac = min(covered / a, 1.0) if a > 0 else 0.0
        rec = {"text": t["text"], "conf": t["conf"], "bbox_pt": [round(v, 1) for v in bb],
               "cover": round(frac, 3)}
        (matched if frac > 0.5 else only).append(rec)
    return matched, only


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--lang", default="ch")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    doc = pymupdf.open(a.pdf)
    page = doc[a.page - 1]
    scale = a.dpi / 72.0

    cboxes = text_char_boxes(page)
    png = "out/probe_l0/_hybrid_p%d.png" % a.page
    os.makedirs(os.path.dirname(png), exist_ok=True)
    page.get_pixmap(dpi=a.dpi).save(png)
    print("render -> %s (%dx%d px, %d 直读字符)" % (
        png, page.get_pixmap(dpi=a.dpi).width, page.get_pixmap(dpi=a.dpi).height, len(cboxes)))

    from ocr_l1 import run, stats
    tokens = run(png, page=a.page, lang=a.lang)
    st = stats(tokens)
    print("OCR: n=%d mean_conf=%.3f low_conf(<0.9)=%d" % (st["n"], st["mean_conf"], st["low_conf"]))

    matched, only = match_tokens(tokens, cboxes, scale)
    print()
    print("=== 比对（token 级，交叠 >50%% 判 matched）===")
    print("matched      : %3d (%.1f%%)  ← 两通道都看到" %
          (len(matched), 100.0 * len(matched) / max(len(tokens), 1)))
    print("only_ocr     : %3d (%.1f%%)  ← **直读会漏**" %
          (len(only), 100.0 * len(only) / max(len(tokens), 1)))

    print()
    print("--- only_ocr 抽样（最多 25 条，按置信降序）---")
    for r in sorted(only, key=lambda x: -x["conf"])[:25]:
        print("  [%.3f] %-42s bbox=%s" % (r["conf"], r["text"][:42], r["bbox_pt"]))

    print()
    print("--- matched 抽样（最多 12 条）---")
    for r in sorted(matched, key=lambda x: -x["conf"])[:12]:
        print("  [%.3f] %-42s cover=%.2f" % (r["conf"], r["text"][:42], r["cover"]))

    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"pdf": a.pdf, "page": a.page, "dpi": a.dpi,
                       "n_char_boxes": len(cboxes), "ocr": st,
                       "matched": matched, "only_ocr": only}, f, ensure_ascii=False, indent=1)
        print("\njson -> %s" % a.out)
    doc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
