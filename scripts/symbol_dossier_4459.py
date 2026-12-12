# -*- coding: utf-8 -*-
"""GB/T 4459.x / 4457.x「表示法」类标准的取证包（按核心章节建档）。

与 4458.4（符号表）/1182（符号表）/131（图形+规则）不同：
4459.x 讲的是**画法 + 标记写法**，核心不是"符号→语义"字典，而是：
  - 画法规则（牙顶圆粗实线、牙底圆细实线…）
  - 标记的注写位置与格式（M20×2LH-6H 各段含义）
所以按「章节」建档：整页图 + 该页原文。

配置驱动：每份标准列几个 (code, 名称, 起始页, 结束页, 要点, 依据)。
文本层可用的直接 get_text；不可用的走 OCR（--ocr）。
"""
import argparse
import json
import os
import re

import numpy as np
import pymupdf

STD_DIR = r"D:/work/projects/国标"
OUT_ROOT = os.path.join(STD_DIR, "符号清点_待确认")

# 每份标准：文件、目录名、条目、是否可直解
STDS = {
    "4459.1": dict(
        pdf="GBT_4459.1-1995_机械制图_螺纹及螺纹紧固件表示法.pdf",
        dir="GB_T_4459.1-1995_螺纹",
        text=True,
        items=[
            ("T01", "螺纹的表示法", 2, 3,
             "牙顶圆用粗实线、牙底圆用细实线；垂直于轴线的视图中细实线只画约 3/4 圈；倒角投影不画",
             "§3"),
            ("T02", "螺纹标记的注写位置", 6, 8,
             "标记注在尺寸线或引出线上；管螺纹由大径处引出；米制锥螺纹可注在基面尺寸线上",
             "§4.3 §4.4 §4.5"),
            ("T03", "螺纹标记示例（表）", 15, 15,
             "M / Tr / B / G / R / Rc / Rp / NPT / ZM 各代号的标记写法与公差带、旋向",
             "§5 螺纹标记"),
        ]),
    "4459.3": dict(
        pdf="GB-T_4459.3-2000_机械制图_花键表示法.pdf",
        dir="GB_T_4459.3-2000_花键",
        text=True,
        items=[
            ("H01", "花键的表示法", 3, 4,
             "花键的画法：外花键（轴）与内花键（孔）的粗细实线规则", "§3"),
            ("H02", "花键的标记", 5, 6,
             "花键标记的构成（齿数×小径×大径×键宽 + 公差带）", "§4"),
        ]),
    "4459.5": dict(
        pdf="GB-T_4459.5-1999_机械制图_中心孔表示法_full.pdf",
        dir="GB_T_4459.5-1999_中心孔",
        text=True,
        items=[
            ("C01", "中心孔的符号与标记", 3, 4,
             "中心孔用符号 + 标准号 + 规格表示（如 A2/4.25）", "§3 §4"),
        ]),
    "4459.7": dict(
        pdf="GB_T 4459.7-2017 机械制图 滚动轴承表示法.pdf",
        dir="GB_T_4459.7-2017_滚动轴承",
        text=True,
        items=[
            ("B01", "滚动轴承的表示法", 3, 4,
             "轴承的规定画法与简化画法（剖视中滚子的画法）", "§3"),
            ("B02", "滚动轴承的标记", 5, 6,
             "轴承代号的标注方式", "§4"),
        ]),
    "4459.8": dict(
        pdf="GB-T_4459.8-2009_机械制图_动密封圈_第1部分.pdf",
        dir="GB_T_4459.8-2009_动密封圈1",
        text=True,
        items=[
            ("S01", "动密封圈的表示法", 3, 4,
             "O 形圈等动密封圈的规定画法", "§3"),
        ]),
    "4459.9": dict(
        pdf="GB-T_4459.9-2009_机械制图_动密封圈_第2部分.pdf",
        dir="GB_T_4459.9-2009_动密封圈2",
        text=True,
        items=[
            ("S11", "动密封圈的表示法（第2部分）", 3, 4,
             "第 2 部分涉及的另一类动密封圈画法", "§3"),
        ]),
    "4457.5": dict(
        pdf="GBT_4457.5-2013_机械制图_剖面区域的表示法.pdf",
        dir="GB_T_4457.5-2013_剖面区域",
        text=False,
        items=[
            ("P01", "剖面区域的表示法", 3, 4,
             "剖面符号（金属材料等）与剖面线的画法", "§3 §4"),
        ]),
    "4459.2": dict(
        pdf="GBT_4459.2-2003_机械制图_齿轮表示法.pdf",
        dir="GB_T_4459.2-2003_齿轮",
        text=False,
        items=[
            ("E01", "齿轮的表示法", 3, 5,
             "齿轮的规定画法：齿顶圆粗实线、分度圆细点划线、齿根圆细实线", "§3"),
            ("E02", "齿轮的标记与参数表", 6, 8,
             "齿轮参数表（模数 m、齿数 z、压力角 α）的注写", "§4"),
        ]),
    "4459.4": dict(
        pdf="GBT_4459.4-2003_机械制图_弹簧表示法.pdf",
        dir="GB_T_4459.4-2003_弹簧",
        text=False,
        items=[
            ("R01", "弹簧的表示法", 3, 5,
             "螺旋压缩/拉伸/扭转弹簧的规定画法", "§3"),
        ]),
    "1800.1": dict(
        pdf="GB_T 1800.1-2020 产品几何技术规范（GPS） 线性尺寸公差ISO代号体系 第1部分：公差、偏差和配合的基础.pdf",
        dir="GB_T_1800.1-2020_线性尺寸公差",
        text=True,
        items=[
            ("G01", "标准公差数值表（表1）", 14, 16,
             "按「公称尺寸分段 × 标准公差等级 IT01~IT18」查公差值 —— 客户图上 `Φ20H7` 的 `7` 就是 IT7 级",
             "§4 表1"),
            ("G02", "孔的基本偏差（表2、表3）", 21, 24,
             "孔的基本偏差代号 A~ZC 对应的偏差数值 —— `H7` 的 `H` 是孔的基本偏差代号",
             "§4 表2 表3"),
            ("G03", "轴的基本偏差（表4、表5）", 24, 26,
             "轴的基本偏差代号 a~zc 对应的偏差数值 —— `g6` 的 `g` 是轴的基本偏差代号",
             "§4 表4 表5"),
        ]),
    "4458.5": dict(
        pdf="GBT_4458.5-2003_机械制图_尺寸公差与配合注法.pdf",
        dir="GB_T_4458.5-2003_公差与配合注法",
        text=False,
        items=[
            ("F01", "尺寸公差与配合的注法", 3, 5,
             "公差带代号（H7/g6）与上下偏差的注写形式：代号在尺寸数字右侧、偏差上下排列、配合用分数形式",
             "§3 §4"),
        ]),
    "4457.2": dict(
        pdf="GB_T 4457.2-2003 技术制图 图样画法 指引线和基准线的基本规定_.pdf",
        dir="GB_T_4457.2-2003_指引线与基准线",
        text=True,
        items=[
            ("L01", "指引线的基本规定", 2, 4,
             "指引线用细实线绘制，末端可用箭头/圆点/无终端指向被标注处；不得与其它线交叉过多",
             "§3 §4"),
            ("L02", "基准线的画法", 7, 7,
             "基准线用于标注基准要素，与指引线配合使用", "§5"),
        ]),
    "15754": dict(
        pdf="GBT 15754-2025 产品几何技术规范 尺寸和公差标注 圆锥.pdf",
        dir="GB_T_15754-2025_圆锥标注",
        text=False,
        items=[
            ("N01", "圆锥的尺寸与公差标注", 3, 5,
             "圆锥角/锥度（C）的标注方式与公差写法", "§3 §4"),
        ]),
    "4458.1": dict(
        pdf="GBT_4458.1-2002_机械制图_图样画法_视图.pdf",
        dir="GB_T_4458.1-2002_视图",
        text=True,
        items=[
            ("V01", "视图的基本画法", 5, 7,
             "基本视图/向视图/局部视图/斜视图的画法与标注（局部视图用大写字母 + 箭头指示）", "§4 §5"),
            ("V02", "简化画法与局部放大图", 8, 11,
             "相贯线简化、断开视图、局部放大图的画法与标注", "§5.6 §5.7"),
        ]),
    "4458.3": dict(
        pdf="GBT_4458.3-2013_机械制图_轴测图.pdf",
        dir="GB_T_4458.3-2013_轴测图",
        text=True,
        items=[
            ("A01", "轴测图的基本画法", 4, 6,
             "正等轴测图/斜二轴测图的轴间角与轴向伸缩系数", "§4"),
            ("A02", "轴测剖视图与轴测图上的尺寸注法", 8, 13,
             "轴测剖视的画法；轴测图上线性尺寸与角度尺寸的注法", "§5 §6"),
        ]),
    "4460": dict(
        pdf="GB-T_4460-2013_机械制图_机构运动简图用图形符号.pdf",
        dir="GB_T_4460-2013_机构运动简图符号",
        text=True,
        items=[
            ("M01", "表1 机构构件运动简图图形符号", 4, 6, "构件（杆、块、轴）的运动简图符号", "表1"),
            ("M02", "表3 构件及其连接的简图图形符号", 7, 8, "转动副/移动副/高副等连接符号", "表3"),
            ("M03", "表4 机构运动简图图形符号（续）", 9, 11, "各类机构的简图符号", "表4"),
            ("M04", "表5 摩擦机构与齿轮机构", 12, 16, "摩擦轮、齿轮、蜗杆等传动符号", "表5"),
            ("M05", "表6 凸轮机构", 16, 17, "凸轮与从动件的简图符号", "表6"),
            ("M06", "表7~表9 其他机构", 18, 23, "间歇机构、联轴器、制动器等符号", "表7~表9"),
        ]),
    "24739": dict(
        pdf="GBT_24739-2009_机械制图_机件上倾斜结构的表示法.pdf",
        dir="GB_T_24739-2009_倾斜结构",
        text=True,
        items=[
            ("I01", "斜面与斜视图的表示法", 5, 8,
             "线性尺寸与角度应标注在反映实形/实角的图形上；复斜面可用相交剖切面变换为单斜面", "§4 §5"),
            ("I02", "轴线与平面间实角、弯管尺寸", 9, 10,
             "轴线与平面间实角的标注；弯管上轴线间实角与尺寸的标注", "§7 §8"),
        ]),
    "4459.8": dict(
        pdf="GB-T_4459.8-2009_机械制图_动密封圈_第1部分.pdf",
        dir="GB_T_4459.8-2009_动密封圈1",
        text=True,
        items=[
            ("S01", "动密封圈的通用画法", 3, 5,
             "动密封圈的通用画法与涂黑画法（画出外形轮廓 / 嵌入元件涂黑）", "§3"),
        ]),
    "4459.9": dict(
        pdf="GB-T_4459.9-2009_机械制图_动密封圈_第2部分.pdf",
        dir="GB_T_4459.9-2009_动密封圈2",
        text=True,
        items=[
            ("S11", "密封圈的简化表示法（表1~表4）", 3, 7,
             "往复运动密封圈、迷宫式密封圈的详细简化画法", "§3.3"),
        ]),
    "4458.2": dict(
        pdf="GBT_4458.2-2003_机械制图_装配图中零、部件序号及其编排方法.pdf",
        dir="GB_T_4458.2-2003_序号编排",
        text=False,
        items=[
            ("Q01", "零部件序号的编排方法", 3, 5,
             "序号的形式（数字/字母）、编排规则、指引线画法", "§3 §4"),
        ]),
    "4458.6": dict(
        pdf="GBT_4458.6-2002_机械制图_图样画法_剖视图和断面图.pdf",
        dir="GB_T_4458.6-2002_剖视图与断面图",
        text=True,
        items=[
            ("K01", "剖视图的画法", 5, 7, "全剖/半剖/局部剖的画法与标注", "§4 §5"),
            ("K02", "断面图的画法", 8, 10, "移出断面/重合断面的画法与标注", "§6"),
        ]),
    "4457.4": dict(
        pdf="GBT_4457.4-2002_机械制图_图样画法_图线.pdf",
        dir="GB_T_4457.4-2002_图线",
        text=True,
        items=[
            ("W01", "图线的种类与应用", 3, 5,
             "粗实线/细实线/波浪线/双折线/虚线/点划线等的线宽与用途", "§3 §4"),
        ]),
}


def safe(s, n=26):
    s = re.sub(r'[\\/:*?"<>|(),\s]+', "_", s).strip("_")
    return s[:n].rstrip("_") or "x"


def page_text(doc, pno, use_ocr, ocr_cache):
    if not use_ocr:
        return doc[pno - 1].get_text().strip()
    key = str(pno)
    if key in ocr_cache:
        return ocr_cache[key]
    from paddleocr import PaddleOCR
    global _OCR
    if "_OCR" not in globals():
        _OCR = PaddleOCR(lang="ch", enable_mkldnn=False)
    pg = doc[pno - 1]
    pm = pg.get_pixmap(dpi=300)
    img = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    if pm.n == 4:
        img = img[:, :, :3]
    r = _OCR.predict(img)
    tx = (r[0].get("rec_texts") or []) if r else []
    ocr_cache[key] = "\n".join(tx)
    return ocr_cache[key]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--std", required=True, help="4459.1 / 4459.2 / ...")
    a = ap.parse_args()
    cfg = STDS[a.std]
    pdf = os.path.join(STD_DIR, cfg["pdf"])
    out_dir = os.path.join(OUT_ROOT, cfg["dir"])
    img_dir = os.path.join(out_dir, "img")
    os.makedirs(img_dir, exist_ok=True)
    import shutil
    shutil.copy2(pdf, os.path.join(out_dir, cfg["pdf"]))

    doc = pymupdf.open(pdf)
    ocr_cache = {}
    rows = []
    for code, name, p0, p1, point, clause in cfg["items"]:
        pages = list(range(p0, p1 + 1))
        imgs = []
        for pno in pages:
            pg = doc[pno - 1]
            pm = pg.get_pixmap(dpi=180)
            arr = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
            g = arr[:, :, :3].mean(axis=2) if pm.n >= 3 else arr[:, :, 0]
            if (g < 128).mean() < 0.003:      # 空白页（实测 4459.7 的 p4 墨迹 0.000%）
                print("    (跳过空白页 p%d)" % pno)
                continue
            fn = "%s_p%d.png" % (code, pno)
            pm.save(os.path.join(img_dir, fn))
            imgs.append(fn)
        kept = [int(f.rsplit("_p", 1)[1].split(".")[0]) for f in imgs]
        txts = [(pno, page_text(doc, pno, not cfg["text"], ocr_cache)) for pno in kept]

        L = []
        L.append("# %s · %s" % (code, name))
        L.append("")
        L.append("> ⚠ **待你确认。** 4459.x 讲的是**画法 + 标记写法**，不是「符号→语义」字典。")
        L.append("> 机器只给整页图与该页原文，**要点是我从条款文字归纳的，不是读图写的**。")
        L.append("")
        L.append("## 一、定位")
        L.append("")
        L.append("| 项 | 值 |")
        L.append("|---|---|")
        L.append("| 标准 | %s |" % cfg["pdf"].replace(".pdf", ""))
        L.append("| 条款 | `%s` |" % clause)
        L.append("| PDF | [`%s`](%s) |" % (cfg["pdf"], cfg["pdf"].replace(" ", "%20")))
        L.append("| 页 | **p%s** |" % (("-".join(str(p) for p in pages)) if len(pages) > 1 else str(pages[0])))
        L.append("| 提取方式 | %s |" % ("**文本层直解**（`get_text`）" if cfg["text"] else "**OCR**（无可用文本层）"))
        L.append("")
        for fn, pno in zip(imgs, kept):
            L.append("![p%d](img/%s)" % (pno, fn))
            L.append("")
        L.append("## 二、要点（**从条款文字归纳**，非读图）")
        L.append("")
        L.append("> %s" % point)
        L.append("")
        L.append("**依据**：`%s` ／ 原文见下。" % clause)
        L.append("")
        for pno, t in txts:
            L.append("### p%d 原文（%s）" % (pno, "get_text" if cfg["text"] else "OCR"))
            L.append("")
            L.append("```text")
            for line in (t or "").split("\n")[:60]:
                if line.strip():
                    L.append(line.rstrip())
            L.append("```")
            L.append("")
        L.append("## 三、待你确认")
        L.append("")
        L.append("**① 要点描述对不对？** ☐ 对 ／ ☐ 要改：____________________")
        L.append("")
        L.append("**② 这份标准里的哪些内容，是客户图纸上真会出现的？**（决定要不要进交付侧识别）")
        L.append("______________________________________________________________")
        L.append("")
        L.append("## 四、备注")
        L.append("")
        L.append("- 4459.x 是「表示法」标准：它规定**怎么画、标记怎么写**，")
        L.append("  **不提供代号语义**（如 M=米制普通螺纹、G=55°非密封管螺纹，在 GB/T 196/7307 等标准里）。")
        L.append("- 所以这类标准的产物是「画法规则 + 标记格式」，不能当符号字典用。")
        L.append("")
        fn = os.path.join(out_dir, "%s_%s.md" % (code, safe(name)))
        with open(fn, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(L) + "\n")
        rows.append(dict(code=code, name=name, pages=pages, clause=clause,
                         point=point, imgs=imgs))
        print("  %s p%s %s" % (code, "-".join(str(p) for p in pages), name))

    R = ["# 待确认 · %s" % cfg["pdf"].replace(".pdf", ""), "",
         "> 4459.x 是**表示法**标准：规定「怎么画、标记怎么写」，",
         "> **不提供代号语义**（M/G/Rc 的含义在 GB/T 196/7307 等标准里）。", "",
         "| 提取方式 | %s |" % ("**文本层直解**" if cfg["text"] else "**OCR**"),
         "", "## %d 条" % len(rows), "",
         "| # | 名称 | 页 | 条款 | 档案 |", "|---|---|---|---|---|"]
    for r in rows:
        R.append("| %s | %s | p%s | `%s` | [`%s`](%s_%s.md) |" % (
            r["code"], r["name"], "-".join(str(p) for p in r["pages"]), r["clause"],
            r["code"], r["code"], safe(r["name"])))
    R += ["", "## 需要你判断的", "",
          "**这些内容在客户图纸上真会出现吗？** 4459.x 讲的是「怎么画」，",
          "而客户图纸我们要读的是「怎么标」——两者的重叠部分才值得进知识库。", ""]
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(R) + "\n")
    json.dump({"std": cfg["pdf"], "text": cfg["text"], "items": rows},
              open(os.path.join(out_dir, "layout.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    doc.close()
    print("输出：%s（%d 条）" % (out_dir, len(rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
