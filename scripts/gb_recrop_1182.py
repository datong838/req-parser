# -*- coding: utf-8 -*-
"""1182 的 19 个符号截图重裁（600dpi 局部渲染）。

为什么重做：
  原图是 300dpi 整页裁的，清晰度（Laplacian 方差）GT10=34 / GT12=75 / GT16=79，
  肉眼就是马赛克。1182 是 A0 幅面（2380×3364pt），整页 600dpi 会 1.4 亿像素超限
  （FzErrorLimit: Overly large image），所以必须**只渲染符号列那一块**。

做法：
  从档案读每行的 y 区间（px@300），换成 pt（1px = 0.24pt），
  用 clip 只渲染「符号列 x 范围 + 该行 y 范围」，局部 600dpi。
  300dpi→600dpi 后同样物理尺寸的像素数 ×4，清晰度应显著上升。
"""
import json
import os
import re

import pymupdf

STD = r"D:/work/projects/国标"
PDF = os.path.join(STD, "GB_T 1182-2018 产品几何技术规范（GPS） 几何公差 形状、方向、位置和跳动公差标注.pdf")
DOSSIER = os.path.join(STD, "符号清点_待确认", "GB_T_1182-2018_产品几何技术规范（GPS）_几何公差")
LIB_FIG = r"D:/work/projects/req-parser/docs/04-国标知识库/figures"

PAGE = 11                     # 1-based
PX2PT = 72.0 / 300.0          # 档案里的坐标是 px@300

# 符号列：300dpi 下竖线在 4128 / 5629。取内侧 18px 再收 ——
# 取 4128 本身会把竖线一起裁进来（实测墨迹占宽 100%，左右边缘是框线）。
SYM_X0, SYM_X1 = 4146, 5611
PAD_Y = 6                     # 行上下各留 6px@300，避免贴边
DPI_OUT = 600
INK_PAD = 36                  # 600dpi 下墨迹外留 36px（约 0.15cm）


def main():
    doc = pymupdf.open(PDF)
    page = doc[PAGE - 1]

    rows = []
    for fn in sorted(os.listdir(DOSSIER)):
        if not re.match(r"^G\d\d_.*\.md$", fn):
            continue
        t = open(os.path.join(DOSSIER, fn), encoding="utf-8").read()
        m = re.search(r"行区间（px@300）\s*\|\s*y\s*=\s*([\d.]+)\s*~\s*([\d.]+)", t)
        if not m:
            print("跳过（无行区间）", fn)
            continue
        rows.append((fn[:3], float(m.group(1)), float(m.group(2))))

    print("待重裁 %d 行" % len(rows))
    for code, y0, y1 in rows:
        y0 = max(0, y0 - PAD_Y)
        y1 = y1 + PAD_Y
        clip = pymupdf.Rect(SYM_X0 * PX2PT, y0 * PX2PT, SYM_X1 * PX2PT, y1 * PX2PT)
        pix = page.get_pixmap(dpi=DPI_OUT, clip=clip)
        # 文件名沿用已有的（GTxx_中文名.png），避免改 JSON 引用
        existing = [f for f in os.listdir(LIB_FIG) if f.startswith("GT" + code[1:] + "_")]
        if not existing:
            print("  找不到对应文件名", code)
            continue
        # 按墨迹收紧：先砍掉四周 24px（残留线头），再加 INK_PAD
        import numpy as np
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        if pix.n >= 3:
            import cv2
            img = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
        else:
            img = img[:, :, 0]
        m = 24
        inner = img[m:-m, m:-m] if img.shape[0] > 2 * m and img.shape[1] > 2 * m else img
        bw = inner < 200
        # 先剔「满宽行」= 表格横线（实测 G01 第 0~4 行宽 2930 占满，符号本身只有 267px）。
        # 不剔的话收紧会把整条横线框进来，图变成 2930 宽的细条。
        w = bw.shape[1]
        rowfill = bw.sum(1)
        line_rows = set(np.where(rowfill > w * 0.9)[0])
        colfill = bw.sum(0)
        line_cols = set(np.where(colfill > bw.shape[0] * 0.9)[0])
        for r in line_rows:
            bw[r, :] = False
        for c in line_cols:
            bw[:, c] = False
        ys, xs = np.where(bw)
        if len(xs) == 0:
            print("  %s  无墨迹，跳过收紧" % code)
            cropped = img
        else:
            y0i, y1i = ys.min() + m, ys.max() + m
            x0i, x1i = xs.min() + m, xs.max() + m
            y0i = max(0, y0i - INK_PAD); x0i = max(0, x0i - INK_PAD)
            y1i = min(img.shape[0], y1i + INK_PAD); x1i = min(img.shape[1], x1i + INK_PAD)
            cropped = img[y0i:y1i, x0i:x1i]
        out = os.path.join(LIB_FIG, existing[0])
        import cv2 as _cv
        ok, buf = _cv.imencode(".png", cropped)
        buf.tofile(out)                      # 中文路径：imencode + tofile
        print("  %s  %dx%d  %s  ink%%=%.1f" % (
            code, cropped.shape[1], cropped.shape[0], existing[0],
            (cropped < 200).mean() * 100))


if __name__ == "__main__":
    main()
