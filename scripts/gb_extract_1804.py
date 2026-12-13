# -*- coding: utf-8 -*-
"""GB/T 1804-2000 表1/表3 提取（文本层 + 矢量表格线，不用 OCR、不等分）。

这份是 7 页、2722 汉字、每页都有 get_drawings 的矢量件，属于最好情况：
  文字用 get_text("words") 直接拿（带 bbox），表格用检测到的横竖线定格，
  再把词按 bbox 中心落进格子里。**不用等分**（等分在 IT 表上错位过）。

表1 = 线性尺寸的极限偏差（f 精密 / m 中等 / c 粗糙 / v 最粗 × 8 个尺寸段）
表3 = 角度尺寸的极限偏差（同四级 × 长度分段）
表2 = 倒圆半径和倒角高度（在第 5 章）
"""
import json
import os

import pymupdf

PDF = r"D:/work/projects/国标/GB／T+1804-2000+一般公差+未注公差的线性和角度尺寸的公差.pdf"
OUT = r"D:/work/projects/req-parser/docs/04-国标知识库/tables/gt1804.json"


def grid(page, min_w=40, min_h=30, tol=2.0):
    """返回 (横线列表, 竖线列表)，坐标取线段的公共范围。"""
    hs, vs = [], []
    for p in page.get_drawings():
        r = p["rect"]
        if r.height < 3 and r.width > min_w:
            hs.append(round((r.y0 + r.y1) / 2, 1))
        elif r.width < 3 and r.height > min_h:
            vs.append(round((r.x0 + r.x1) / 2, 1))
    def dedup(xs):
        out = []
        for x in sorted(xs):
            if not out or x - out[-1] > tol:
                out.append(x)
        return out
    return dedup(hs), dedup(vs)


def cell_text(words, x0, y0, x1, y1):
    """把中心落进格子的词拼起来（按 y 再按 x 排序）。"""
    hit = [(w[1], w[0], w[4]) for w in words
           if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1]
    hit.sort()
    return " ".join(t.strip() for _, _, t in hit if t.strip())


def extract(page, hs, vs, x_pad=0.0):
    rows = []
    for i in range(len(hs) - 1):
        y0, y1 = hs[i] + 1, hs[i + 1] - 1
        row = [cell_text(page.get_text("words"), vs[j], y0, vs[j + 1], y1)
               for j in range(len(vs) - 1)]
        if any(c.strip() for c in row):
            rows.append(row)
    return rows


def main():
    doc = pymupdf.open(PDF)

    # 表1：p4（物理第 4 页）
    p4 = doc[3]
    hs, vs = grid(p4)
    t1 = extract(p4, hs, vs)
    print("=== 表1（p4）%d 行 × %d 列 ===" % (len(t1), len(t1[0]) if t1 else 0))
    for r in t1:
        print("  " + " | ".join("%-10s" % c[:10] for c in r))

    # 表3：p5
    p5 = doc[4]
    hs3, vs3 = grid(p5)
    t3 = extract(p5, hs3, vs3)
    print("\n=== 表3（p5）%d 行 × %d 列 ===" % (len(t3), len(t3[0]) if t3 else 0))
    for r in t3:
        print("  " + " | ".join("%-12s" % c[:12] for c in r))

    json.dump({"std": "GB/T 1804-2000",
               "title": "一般公差 未注公差的线性和角度尺寸的公差",
               "pages": 7,
               "extract": "文本层 get_text('words') + 矢量表格线定位，无 OCR、不等分",
               "table1_linear": t1, "table3_angular": t3,
               "raw_grid": {"p4_h": hs, "p4_v": vs, "p5_h": hs3, "p5_v": vs3}},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n写入", OUT)


if __name__ == "__main__":
    main()
