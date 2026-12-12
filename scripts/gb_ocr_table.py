# -*- coding: utf-8 -*-
"""扫描件表格 → 结构化 JSON（分格 600dpi OCR）。

为什么不用 PDF 文本层：
  4459.1 表A1 有文本层，但「标记示例」和「螺纹副标记示例」两列的文字被合成一个 word
  （`M20×2LH—6H/普通螺纹粗牙不注螺距`），同行不同列的 y 还交错（306/317/325）。
  按坐标拆列必然把两列缝在一起。

为什么分格 OCR 靠得住（4458.4 上验过）：
  600dpi 单格裁剪后，OCR 每格只面对一小块干净区域，没有跨列干扰。
  150dpi 整页会读成「用制品房吧」，600dpi 单格全对 —— 这是分辨率问题，不是模型能力问题。

切格方式：
  横线：水平投影（黑像素 > 55% 页宽）
  竖线：**逐行带**局部投影（黑像素 > 75% 行高）—— 表格有合并单元格，
        线在不同行带长度不同，全局投影会把所有竖线都筛掉（实测全局阈值 50% 得 0 条）
"""
import json
import os
import sys

import cv2
import numpy as np
import pymupdf

PDF_4459 = r"D:/work/projects/国标/GBT_4459.1-1995_机械制图_螺纹及螺纹紧固件表示法.pdf"
PAGE_4459 = 15          # 1-based
OUT_DIR = r"D:/work/projects/req-parser/docs/04-国标知识库/tables"
TMP = r"D:/work/projects/req-parser/tmp/gb_ocr"


def render(pdf, page, dpi=600):
    doc = pymupdf.open(pdf)
    pix = doc[page - 1].get_pixmap(dpi=dpi)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n >= 3:
        img = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    return img


def binarize(img):
    return cv2.threshold(img, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]


def group(a, gap=12):
    out = []
    for v in a:
        if out and v - out[-1][-1] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return [int(np.mean(g)) for g in out]


def h_lines(bw, frac=0.55):
    H, W = bw.shape
    rows = bw.sum(1) / 255
    return group([y for y in range(H) if rows[y] > W * frac])


def v_lines(bw, y0, y1, frac=0.75):
    sub = bw[y0:y1, :]
    h = y1 - y0
    cols = sub.sum(0) / 255
    return group([x for x in range(sub.shape[1]) if cols[x] > h * frac])


def ocr_cells(cells, lang="ch"):
    """cells: [(row, col, ndarray)] → {(row,col): text}"""
    from paddleocr import PaddleOCR
    ocr = PaddleOCR(use_doc_orientation_classify=False, use_doc_unwarping=False,
                    use_textline_orientation=False, lang=lang, enable_mkldnn=False)
    os.makedirs(TMP, exist_ok=True)
    out = {}
    for i, (r, c, im) in enumerate(cells):
        p = os.path.join(TMP, "c_%02d_%d.png" % (i, c))
        cv2.imwrite(p, im)
        res = ocr.predict(p)
        txts = []
        for rr in res:
            txts.extend(rr["rec_texts"])
        out[(r, c)] = " ".join(txts).strip()
        print("  [%02d] r%d c%d  %s" % (i, r, c, out[(r, c)][:50]))
    return out


def main():
    img = render(PDF_4459, PAGE_4459)
    bw = binarize(img)
    H, W = bw.shape
    hs = h_lines(bw)
    print("横线 %d: %s" % (len(hs), hs))

    # 表区 = 第 2 条横线到最后一条（首条是页眉线）
    y_top, y_bot = hs[1], hs[-1]
    bands = [(a, b) for a, b in zip(hs[1:], hs[2:])]
    print("行带 %d 个" % len(bands))

    # 最后一行带过高 → 内部再找横线（R/Rc/Rp 三行）
    final = []
    for y0, y1 in bands:
        if y1 - y0 > 900:
            mid = h_lines(bw[y0:y1, :], frac=0.25)
            mid = [y0 + m for m in mid if 50 < m < (y1 - y0) - 50]
            print("  行带 %d-%d 过高，内部再切：%s" % (y0, y1, mid))
            pts = [y0] + mid + [y1]
            final.extend(list(zip(pts, pts[1:])))
        else:
            final.append((y0, y1))
    print("细分后 %d 行" % len(final))

    # 固定 6 列边界：用表头行检测出的竖线一次定死。
    # 逐行带检测会让 R/Rc/Rp 三行（合并单元格，竖线位置与上排差 40px）整体错位，
    # 实测表现为 c1 列被裁到空白、读出 "000"、"o..ir"。
    head_vs = v_lines(bw, hs[1], hs[2])
    xs = [h for h in head_vs if 800 < h < 4400]
    xs = [820] + xs + [4700]
    xs = sorted(set(xs))
    print("固定列边界 %d 条：%s" % (len(xs), xs))

    cells = []
    grid = []
    for ri, (y0, y1) in enumerate(final):
        grid.append({"row": ri, "y": (y0, y1), "x": xs})
        for ci in range(len(xs) - 1):
            x0, x1 = xs[ci] + 8, xs[ci + 1] - 8
            if x1 - x0 < 20:
                continue
            cells.append((ri, ci, img[y0 + 8:y1 - 8, x0:x1]))

    print("待识别 %d 格" % len(cells))
    texts = ocr_cells(cells)

    # 按行组装
    rows = {}
    for (r, c), t in texts.items():
        rows.setdefault(r, {})[c] = t
    table = [{"row": r, "cells": [rows[r].get(c, "") for c in sorted(rows[r])]} for r in sorted(rows)]

    out = {
        "source": {"std": "GB/T 4459.1-1995", "table": "表A1 标准螺纹的标记",
                   "page": PAGE_4459, "pdf": PDF_4459},
        "method": "600dpi 渲染 + 横线投影切行 + 逐行带竖线投影切列 + 单格 OCR(lang=ch)",
        "grid": grid,
        "rows": table,
        "confirmed": False,
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    p = os.path.join(OUT_DIR, "thread_marks_raw.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("写入", p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
