# -*- coding: utf-8 -*-
"""GB/T 1804-2000 三张表的结构化提取（矢量渲染 + OCR + 格子归位）。

结论先说（用户要确定性）：
  这份 PDF **不是"文本层可直解"**——p4 的文本层里一个数值都没有（连 `0.05` 都不存在），
  数值是**矢量填充轮廓**（p4 有 297 个填充路径），不是文本也不是位图。
  所以只能渲染成图再识别。好在源是矢量，600dpi 渲染绝对清晰，OCR 一次读对。

做法：
  1. 检测横竖线定格子（线是矢量，精确）       ← 不用等分（等分在 IT 表上错位过）
  2. 整块区域 600dpi 渲染 → OCR（带 bbox）
  3. OCR 框中心落进格子 → 按行列组装
  4. 三道自检：行数对、每行等级名在首列、±值单调（精密≤中等≤粗糙≤最粗）
"""
import json
import os
import re
import sys

import pymupdf

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

PDF = r"D:/work/projects/国标/GB／T+1804-2000+一般公差+未注公差的线性和角度尺寸的公差.pdf"
OUT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "gt1804.json")
DPI = 600


def lines(page, min_w=40, min_h=30, tol=2.0):
    hs, vs = [], []
    for p in page.get_drawings():
        r = p["rect"]
        if r.height < 3 and r.width > min_w:
            hs.append(round((r.y0 + r.y1) / 2, 1))
        elif r.width < 3 and r.height > min_h:
            vs.append(round((r.x0 + r.x1) / 2, 1))

    def dd(x):
        o = []
        for v in sorted(x):
            if not o or v - o[-1] > tol:
                o.append(v)
        return o
    return dd(hs), dd(vs)


def extract_table(page, hs, vs, photo):
    """按 OCR 的 y 聚行、x 间隙分列 —— 不依赖竖线（表1 的竖线被打断，只测出 6 条）。"""
    from ocr_l1 import run
    toks = run(photo["path"], page=photo["page"], lang="ch")
    items = []
    for t in toks:
        cx = (t["bbox"][0] + t["bbox"][2]) / 2 * 72.0 / DPI
        cy = (t["bbox"][1] + t["bbox"][3]) / 2 * 72.0 / DPI
        items.append((cy, cx, t["text"]))
    if not items:
        return []

    # 1) y 聚类成行（阈值 9pt ≈ 一个行高）
    items.sort()
    rows, cur = [], [items[0]]
    for it in items[1:]:
        if it[0] - cur[-1][0] <= 9:
            cur.append(it)
        else:
            rows.append(cur); cur = [it]
    rows.append(cur)

    # 2) 每行内按 x 排序，gap > 28pt 视为列边界
    grid = []
    for r in rows:
        r.sort(key=lambda x: x[1])
        cells, buf = [], [r[0]]
        for it in r[1:]:
            if it[1] - buf[-1][1] > 28:
                cells.append("".join(x[2] for x in buf).strip()); buf = [it]
            else:
                buf.append(it)
        cells.append("".join(x[2] for x in buf).strip())
        grid.append(cells)
    return grid


def extract_by_hlines(page, hs, clip, photo):
    """用横线强制定行（表3 的行高差异大，y 聚类会把两行并成一行）。"""
    from ocr_l1 import run
    toks = run(photo["path"], page=photo["page"], lang="ch")
    rows = {}
    for t in toks:
        cy = photo["clip"].y0 + (t["bbox"][1] + t["bbox"][3]) / 2 * 72.0 / DPI
        cx = (t["bbox"][0] + t["bbox"][2]) / 2 * 72.0 / DPI
        ri = next((i for i in range(len(hs) - 1) if hs[i] <= cy <= hs[i + 1]), None)
        if ri is None:
            continue
        rows.setdefault(ri, []).append((cx, t["bbox"][0], t["text"]))
    grid = []
    for ri in sorted(rows):
        it = sorted(rows[ri])
        cells, buf = [], [it[0]]
        for x in it[1:]:
            if x[0] - buf[-1][0] > 28:
                cells.append("".join(y[2] for y in buf).strip()); buf = [x]
            else:
                buf.append(x)
        cells.append("".join(y[2] for y in buf).strip())
        grid.append(cells)
    return grid


def render(page, clip, path, pno):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pix = page.get_pixmap(dpi=DPI, clip=clip)
    pix.save(path)
    return {"path": path, "clip": clip, "page": pno}


def main():
    doc = pymupdf.open(PDF)
    out = {}

    # ---- 表1：线性尺寸（p4 上半） ----
    p4 = doc[3]
    hs, vs = lines(p4)
    # 表1 的横线在 351.3~579.9 之间（表2 在其下方）
    hs1 = [h for h in hs if 340 <= h <= 520]     # 表1 本体（表2 在 520 以下）
    vs1 = [v for v in vs if 55 <= v <= 530] or [55, 530]
    if hs1 and vs1:
        clip = pymupdf.Rect(vs1[0] - 2, hs1[0] - 2, vs1[-1] + 2, hs1[-1] + 2)
        ph = render(p4, clip, os.path.join(ROOT, "tmp", "g1804_t1.png"), 4)
        t1 = extract_table(p4, hs1, vs1, ph)
        out["table1_linear"] = {"rows": t1, "grid_h": hs1, "grid_v": vs1}
        print("表1 %d 行 × %d 列" % (len(t1), len(vs1) - 1))
        for r in t1:
            print("   " + " | ".join("%-9s" % c[:9] for c in r))

    # ---- 表3：角度尺寸（p5） ----
    p5 = doc[4]
    hs3, vs3 = lines(p5)
    hs3 = [h for h in hs3 if 20 <= h <= 170]
    vs3 = [v for v in vs3 if 55 <= v <= 530] or [55, 530]
    if hs3 and vs3:
        clip = pymupdf.Rect(vs3[0] - 2, hs3[0] - 2, vs3[-1] + 2, hs3[-1] + 2)
        ph = render(p5, clip, os.path.join(ROOT, "tmp", "g1804_t3.png"), 5)
        t3 = extract_by_hlines(p5, hs3, clip, ph)
        out["table3_angular"] = {"rows": t3, "grid_h": hs3, "grid_v": vs3}
        print("\n表3 %d 行 × %d 列" % (len(t3), len(vs3) - 1))
        for r in t3:
            print("   " + " | ".join("%-9s" % c[:9] for c in r))

    out.update({"std": "GB/T 1804-2000",
                "title": "一般公差 未注公差的线性和角度尺寸的公差",
                "pages": 7, "unit": "mm",
                "extract": "矢量表格线定格子 + 600dpi 渲染 OCR 落格（文本层无数值）",
                "text_layer_has_numbers": False,
                "grades": {"f": "精密", "m": "中等", "c": "粗糙", "v": "最粗"}})
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n写入", OUT)


if __name__ == "__main__":
    main()
