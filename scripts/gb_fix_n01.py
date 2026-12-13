# -*- coding: utf-8 -*-
"""重建 N01 档案（15754 圆锥标注）—— 原档案截错了页。

用户指出：N01 里只有「3.1」，而 PDF 是连续完整的清晰文档。
查实：原档案取 p3~p5，那三页**全是前言**（前言里顺带提了一句「见第3章」），
正文在 p7 起：p7「5 圆锥的尺寸和标注」、p10「6 圆锥的公差标注」。

修法：页改 p7~p10，条款改 §5 §6，原文换成这四页，图片重渲。
"""
import json
import os
import re

import pymupdf

STD = r"D:/work/projects/国标"
import glob
_c = glob.glob(os.path.join(STD, "*15754-2025*.pdf"))
PDF = _c[0] if _c else ""
ARCH = os.path.join(STD, "符号清点_待确认", "GB_T_15754-2025_圆锥标注")
TXT = os.path.join(STD, "解析文本")
PAGES = [7, 8, 9, 10]


def main():
    t = open(os.path.join(TXT, "GBT 15754-2025 产品几何技术规范 尺寸和公差标注 圆锥.txt"),
             encoding="utf-8").read()
    pm, cur, buf = {}, None, []
    for line in t.split("\n"):
        m = re.match(r"^===== PAGE (\d+) =====$", line)
        if m:
            if cur:
                pm[cur] = "\n".join(buf)
            cur, buf = int(m.group(1)), []
        elif cur:
            buf.append(line)
    if cur:
        pm[cur] = "\n".join(buf)

    # 重渲这四页图
    img_dir = os.path.join(ARCH, "img")
    os.makedirs(img_dir, exist_ok=True)
    for p in PAGES:
        pix = pymupdf.open(PDF)[p - 1].get_pixmap(dpi=150)
        pix.save(os.path.join(img_dir, "N01_p%d.png" % p))
    for old in os.listdir(img_dir):
        m = re.match(r"N01_p(\d+)\.png$", old)
        if m and int(m.group(1)) not in PAGES:
            os.remove(os.path.join(img_dir, old))

    L = ["# N01 · 圆锥的尺寸与公差标注", "",
         "> ⚠ **待你确认。** 机器只给整页图与该页原文，要点是从条款文字归纳的，**不是读图写的**。",
         "> 2026-12-13 修正：原档案取 p3~p5，那三页**全是前言**（前言里顺带提了一句「见第3章」，"
         "所以只看到 3.1）。正文在 p7 起。", "",
         "## 一、定位", "",
         "| 项 | 值 |", "|---|---|",
         "| 标准 | GB/T 15754-2025 产品几何技术规范 尺寸和公差标注 圆锥 |",
         "| 条款 | `§5`（圆锥的尺寸和标注）`§6`（圆锥的公差标注） |",
         "| PDF | [`GBT 15754-2025 …圆锥.pdf`](GBT%2015754-2025%20产品几何技术规范%20尺寸和公差标注%20圆锥.pdf) |",
         "| 页 | **p7-8-9-10**（物理页） |",
         "| 提取方式 | OCR（无文本层，识别的） |", ""]
    for p in PAGES:
        L.append("![p%d](img/N01_p%d.png)" % (p, p))
    L += ["", "## 二、要点（**从条款文字归纳**，非读图）", "",
          "> 圆锥的尺寸用「锥度 C」「锥角 α」「给定截面直径」标注；公差标注在第 6 章。", "",
          "| 页 | 本章内容 |", "|---|---|",
          "| p7 | **5 圆锥的尺寸和标注** / 5.1 圆锥的尺寸（各类尺寸见表1）；图3 圆锥锥度的图形符号 |",
          "| p8 | 图4 圆锥尺寸的典型组合 1 |",
          "| p9 | 图7 圆锥尺寸的典型组合 4 |",
          "| p10 | 图9 莫氏锥度的图样表示；**6 圆锥的公差标注** |", ""]
    for p in PAGES:
        L += ["### p%d 原文（OCR）" % p, "", "```text", pm.get(p, "").strip(), "```", ""]

    L += ["## 三、待确认", "",
          "- [ ] 页号 p7~p10 是否覆盖了「圆锥的尺寸与公差标注」全部内容",
          "- [ ] 要点那一句归纳是否准确",
          ""]
    open(os.path.join(ARCH, "N01_圆锥的尺寸与公差标注.md"), "w", encoding="utf-8").write("\n".join(L))
    print("重建 N01 档案，页 p%s" % ",".join(map(str, PAGES)))


if __name__ == "__main__":
    main()
