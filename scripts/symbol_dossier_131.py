# -*- coding: utf-8 -*-
"""GB/T 131-2006 表面结构：按「图 + 条款原文」建档。

与 4458.4/1182 不同：131 的符号不是罗列表格，而是**图形 + 组合规则**
（基本符号 → 加短横 = 去除材料 → 加圆 = 不去除材料 → 长边加横线 = 完整符号）。
所以按「图」建档，图区用图题 y 反推（图在题上方，GB 惯例）。

几何描述**从条款原文转写**（不靠看图），并在档案里保留原文供核。
"""
import argparse
import json
import os
import re

import numpy as np
import pymupdf

STD_DIR = r"D:/work/projects/国标"
OUT_ROOT = os.path.join(STD_DIR, "符号清点_待确认")
PDF = "GB_T 131-2006 产品几何技术规范(GPS) 技术产品文件中表面结构的表示法.pdf"

# (code, 图号, 页, 图区 y0, y1, 名称, 几何描述-转写自条款, 依据条款)
FIGS = [
    ("Q01", "图1", 6, 0, 686, "表面结构的基本图形符号",
     "由两条不等长的、与标注表面成 60° 夹角的直线构成", "§4.2 + §3.1"),
    ("Q02", "图2", 6, 700, 1425, "表示去除材料的扩展图形符号",
     "在基本图形符号上加一短横（表示指定表面用去除材料的方法获得）", "§4.3.1"),
    ("Q03", "图3", 6, 1440, 2092, "表示不去除材料的扩展图形符号",
     "在基本图形符号上加一个圆圈（表示不去除材料）", "§4.3.2"),
    ("Q04", "图4", 6, 2110, 2889, "完整图形符号",
     "在基本图形符号或扩展图形符号的长边上加一横线", "§3.3 + §4.4"),
    ("Q05", "图6", 7, 1200, 2106, "补充要求的注写位置（a~e）",
     "在完整图形符号上规定 a~e 五个注写位置，分别写单一要求/附加要求等", "§5.2"),
]


def safe(s, n=26):
    s = re.sub(r'[\\/:*?"<>|(),\s]+', "_", s).strip("_")
    return s[:n].rstrip("_") or "x"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ocr", default="tmp/ocr_131.json")
    a = ap.parse_args()
    ocr = json.load(open(a.ocr, encoding="utf-8"))
    out_dir = os.path.join(OUT_ROOT, "GB_T_131-2006_表面结构")
    img_dir = os.path.join(out_dir, "img")
    os.makedirs(img_dir, exist_ok=True)
    import shutil
    shutil.copy2(os.path.join(STD_DIR, PDF), os.path.join(out_dir, PDF))
    doc = pymupdf.open(os.path.join(STD_DIR, PDF))
    z = 300 / 72.0

    rows = []
    for code, fig, pno, y0, y1, name, geo, clause in FIGS:
        pg = doc[pno - 1]
        # 131 的符号很小、且与条款文字混排，图区裁剪容易贴边切错（实测 Q01 上下边距 0）。
        # 改为**只给整页图 + 红框**：人看整页，红框标位置，不会切错。
        crop = "%s_page.png" % code
        # 该页条款原文（按 y 排序，取同页全部，供人对照）
        items = sorted(ocr["pages"][str(pno)]["items"], key=lambda i: i["y0"])
        txt = [i["text"] for i in items if len(i["text"].strip()) > 3]
        # 整页图 + 红框
        pg2 = pymupdf.open(os.path.join(STD_DIR, PDF))[pno - 1]
        pg2.draw_rect(pymupdf.Rect(120 / z, (y0 + 8) / z, 2360 / z, (y1 - 8) / z),
                      color=(1, 0, 0), width=3)
        page_img = "%s_page.png" % code
        pg2.get_pixmap(dpi=180).save(os.path.join(img_dir, page_img))
        ink = 0.0

        L = []
        L.append("# %s · %s（%s）" % (code, name, fig))
        L.append("")
        L.append("> ⚠ **待你确认。** 131 的符号是**图形 + 组合规则**，不是罗列表格；")
        L.append("> 机器只给图区截图与条款原文，**几何描述是从条款文字转写的，不是我看图写的**。")
        L.append("")
        L.append("## 一、定位")
        L.append("")
        L.append("| 项 | 值 |")
        L.append("|---|---|")
        L.append("| 标准 | GB/T 131-2006/ISO 1302:2002 表面结构表示法 |")
        L.append("| 图号 | **%s** |" % fig)
        L.append("| 条款 | `%s` |" % clause)
        L.append("| PDF | [`%s`](%s) |" % (PDF, PDF.replace(" ", "%20").replace("(", "%28").replace(")", "%29")))
        L.append("| 页 | **p%d** |" % pno)
        L.append("| 图区（px@300） | y = %d ~ %d |" % (y0, y1))
        L.append("| 定位方式 | **整页图 + 红框**（131 的符号小且与文字混排，图区裁剪易贴边切错，故不裁） |")
        L.append("")
        L.append("![整页（红框 = 该图所在区域）](img/%s)" % page_img)
        L.append("")
        L.append("## 二、几何描述（**转写自条款原文**，非看图）")
        L.append("")
        L.append("> %s" % geo)
        L.append("")
        L.append("**依据条款**：`%s` ／ 原文见下「三」。" % clause)
        L.append("")
        L.append("## 三、本页条款原文（OCR，供你对照图核）")
        L.append("")
        L.append("```text")
        for t in txt[:40]:
            L.append(t)
        L.append("```")
        L.append("")
        L.append("## 四、待你确认")
        L.append("")
        L.append("**① 几何描述对不对？** ☐ 对 ／ ☐ 要改：____________________")
        L.append("")
        L.append("**② 这个符号在客户图纸上出现过吗？**（用于判断该条要不要进交付侧识别）")
        L.append("☐ 出现过 ／ ☐ 没见过 ／ ☐ 不确定")
        L.append("")
        L.append("## 五、备注")
        L.append("")
        L.append("- 131 的符号是**组合关系**：基本符号 → 加短横/加圆 → 长边加横线。")
        L.append("  所以知识库要记「基础 + 变形规则」，不能只记孤立图形。")
        L.append("- 客户图上那个「三角形内含 17」**不属于本标准**（131 的符号是两条 60° 直线，数值写在横线上方位置 a）。")
        L.append("")
        fn = os.path.join(out_dir, "%s_%s.md" % (code, safe(name)))
        with open(fn, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(L) + "\n")
        rows.append(dict(code=code, fig=fig, pno=pno, y0=y0, y1=y1, name=name, geo=geo,
                         clause=clause, crop=crop, page=page_img, ink=round(ink, 2)))
        print("  %s p%d %-22s 墨迹%.1f%%" % (code, pno, name[:20], ink))

    R = ["# 待确认 · GB/T 131-2006 表面结构表示法", "",
         "> 131 的符号**不是罗列表格**，而是「图形 + 组合规则」：", "",
         "```",
         "基本图形符号（两条不等长 60° 直线）",
         "   ├─ 加一短横  → 去除材料（图2）",
         "   ├─ 加一个圆圈 → 不去除材料（图3）",
         "   └─ 长边加横线 → 完整图形符号（图4）→ 在 a~e 位置注写参数（图6）",
         "```", "",
         "所以知识库要记「基础 + 变形规则」，不能只记孤立图形。", "",
         "## %d 条清单" % len(rows), "",
         "| # | 图号 | 名称 | 条款 | 页 | 截图 | 档案 |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        R.append("| %s | %s | %s | `%s` | p%d | ![](%s) | [`%s`](%s_%s.md) |" % (
            r["code"], r["fig"], r["name"], r["clause"], r["pno"],
            "img/" + r["page"], r["code"], r["code"], safe(r["name"])))
    R += ["", "## 需要你重点看的", "",
          "1. **几何描述**（我按条款文字转写，可能不准）—— 尤其图2/图3 的「短横」与「圆圈」位置；",
          "2. **这些符号在客户图纸上出现过吗** —— 决定该条要不要进交付侧识别；",
          "3. 客户图上那个「三角形内含 17」**不属于本标准**（131 是两条 60° 直线，数值写在横线上方）。", ""]
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(R) + "\n")
    json.dump({"std": PDF, "figs": rows}, open(os.path.join(out_dir, "layout.json"), "w",
              encoding="utf-8"), ensure_ascii=False, indent=1)
    doc.close()
    print("\n输出：%s（档案 %d / 图 %d）" % (out_dir, len(rows), len(os.listdir(img_dir))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
