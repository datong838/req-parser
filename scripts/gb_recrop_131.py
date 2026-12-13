# -*- coding: utf-8 -*-
"""GB/T 131-2006 的 5 个表面结构符号 → 按符号裁（不是整页）。

用户指出上一版是整页截图（红框框住了页眉空白），要按符号裁。给了每图的内容说明。

131 是扫描件（无文本层），符号位置靠版面定位：
  p6：图1(√)、图2(√+短横)、图3(√+小圆)、图4(√+横线，a/b/c 三变体并排)
  p7：图6(完整符号 + a~e 五个注写位)
坐标先在 150dpi 下目测版面得到，再换 pt（1px@150 = 0.48pt）。

关键：p6 上有浅灰国徽印章（STANDARDS PRESS OF CHINA）压在 图2/图3 区域。
印章灰度约 180~220，符号笔画 <100 → 收紧墨迹时用阈值 140 把印章滤掉。
"""
import os

import cv2
import numpy as np
import pymupdf

PDF = r"D:/work/projects/国标/GB_T 131-2006 产品几何技术规范(GPS) 技术产品文件中表面结构的表示法.pdf"
LIB = r"D:/work/projects/req-parser/docs/04-国标知识库/figures"
DOS = r"D:/work/projects/国标/符号清点_待确认/GB_T_131-2006_表面结构/img"

PX2PT = 72.0 / 150.0     # 目测坐标是 px@150
DPI = 600
INK_TH = 120             # 只认黑色笔画：印章是浅灰(160~200)，阈值必须收紧
PAD = 14

# (页码1based, x0, y0, x1, y1) @150dpi；文件名里的序号



# 每个图的 y 区间来自 ocr_l1 的图注 bbox（@150dpi）：
#   图1 y387 / 图2 y731 / 图3 y1043 / 图4 y1418 / 图6 y1061（均在 p6，图6 在 p7）
# x 不预设 —— 区域内做列投影，取墨量最大的连续块（图4 是三个变体并排，取全宽）。
Y_BANDS = [
    (6, 212, 385, "ST01", False),   # 图1 基本图形符号 √
    (6, 592, 729, "ST02", False),   # 图2 去除材料 √+短横
    (6, 872, 1041, "ST03", False),  # 图3 不去除材料 √+小圆
    (6, 1236, 1416, "ST04", True),  # 图4 完整符号 a/b/c 三变体
    (7, 862, 1059, "ST05", False),  # 图6 a~e 注写位置
]


def symbol_x(bw, gap=18):
    """列投影找墨量最大的连续块，返回 (x0, x1)。"""
    cs = bw.sum(0)
    cols = np.where(cs > 0)[0]
    if len(cols) == 0:
        return None
    segs = []
    for c in cols:
        if segs and c - segs[-1][-1] <= gap:
            segs[-1].append(c)
        else:
            segs.append([c])
    best = max(segs, key=lambda s2: cs[s2[0]:s2[-1] + 1].sum())
    return best[0], best[-1]


def main():
    doc = pymupdf.open(PDF)
    for pno, y0, y1, code, full in Y_BANDS:
        page = doc[pno - 1]
        clip = pymupdf.Rect(0, y0 * PX2PT, page.rect.width, y1 * PX2PT)
        pix = page.get_pixmap(dpi=DPI, clip=clip)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        img = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if pix.n >= 3 else img[:, :, 0]

        bw = img < INK_TH          # 阈值：印章浅灰(180+)被滤掉，只留深色笔画
        if not full:
            xr = symbol_x(bw)
            if xr is None:
                print("  %s 无墨迹" % code); continue
            bx0, bx1 = max(0, xr[0] - PAD), min(img.shape[1], xr[1] + PAD)
            bw = bw[:, bx0:bx1]
            img = img[:, bx0:bx1]
        ys, xs = np.where(bw)
        if len(xs) == 0:
            print("  %s 无墨迹" % code); continue
        cy0 = max(0, ys.min() - PAD); cy1 = min(img.shape[0], ys.max() + PAD)
        cx0 = max(0, xs.min() - PAD); cx1 = min(img.shape[1], xs.max() + PAD)
        crop = img[cy0:cy1, cx0:cx1]
        # 漂白背景：印章是浅灰(160~200)，符号笔画 <100。
        # 二值化后印章消失，只剩符号 —— 否则每张图都带一层灰色斜纹，看着脏。
        crop = np.where(crop < 140, 0, 255).astype(np.uint8)

        # 找同名文件（ST0x_xxx.png），保持 symbols.json 的引用不变
        cand = [f for f in os.listdir(LIB) if f.startswith(code + "_")]
        if not cand:
            print("  %s 找不到目标文件" % code); continue
        out = os.path.join(LIB, cand[0])
        ok, buf = cv2.imencode(".png", crop)
        buf.tofile(out)
        import shutil
        shutil.copy2(out, os.path.join(DOS, cand[0].replace("ST0", "Q0").replace("ST1", "Q1")))
        print("  %s %-34s %dx%d  ink%%=%.1f" % (
            code, cand[0], crop.shape[1], crop.shape[0], (crop < 200).mean() * 100))


if __name__ == "__main__":
    main()
