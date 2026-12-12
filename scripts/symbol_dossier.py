# -*- coding: utf-8 -*-
"""符号清点 · 人确认清单生成器（仿 docs/03-剩余问题详查 的逐条建档方式）。

流程（对应三级取数纪律）：
  1. PDF 有文本层        → get_text 拿原文
  2. PDF 无文本层        → 先查 word 版能否定位章节，标注「来自 word，待原文核对」
  3. 符号形状            → 一律渲 PDF 原页图，**人确认**（OCR 与 word 都会错）

本脚本只做「渲图 + 建档」，**不对符号形状下任何结论**：
文档里的「候选符号」明确标为建议项，真值以人眼确认为准（纪律 D-01）。

用法：
  python scripts/symbol_dossier.py --std 4458.4
"""
import argparse
import json
import os
import re
import sys

import numpy as np
import pymupdf

STD_DIR = r"D:/work/projects/国标"
OUT_ROOT = os.path.join(STD_DIR, "符号清点_待确认")
DPI = 300

# ── 表 A.1 的 16 条语义（来源：赠送 word 版骨架，**仅用于定位与命名**，
#    含义原文待 PDF 原页核对；符号形状全部待图确认）
T_44584 = [
    ("S01", "直径", ["⌀ (U+2300 技术制图正规)", "Ø (U+00D8 通用写法)", "∅ (U+2205 空集，被借用)", "φ/Φ (希腊字母，被借用)"]),
    ("S02", "半径", ["R", "SR 是球半径，不在此条"]),
    ("S03", "球直径", ["S⌀", "SØ"]),
    ("S04", "球半径", ["SR"]),
    ("S05", "厚度", ["t"]),
    ("S06", "均布", ["EQS"]),
    ("S07", "45°倒角", ["C", "C1 表示 1×45°"]),
    ("S08", "正方形", ["□ (U+25A1)", "▢"]),
    ("S09", "深度", ["图形符号（向下箭头 + 横线），无标准字符", "OCR 常读成「工」「↓」"]),
    ("S10", "沉孔或锪平", ["图形符号（U 形 + 箭头），无标准字符", "OCR 常读成「口」「⌴」"]),
    ("S11", "埋头孔", ["图形符号（V 形），无标准字符", "OCR 常读成「∨」「V」"]),
    ("S12", "弧长", ["⌒ (U+2312 ARC)", "OCR 常读成「n」「∩」「C」"]),
    ("S13", "斜度", ["∠ + 比值（1:10）", "图形符号"]),
    ("S14", "锥度", ["三角/▷ + 比值", "图形符号"]),
    ("S15", "展开长", ["图形符号（圆弧），无标准字符", "OCR 常读成「Q」「○」"]),
    ("S16", "型材截面形状", ["按 GB/T 4656.1 规定的图形"]),
]

STDS = {
    "4458.4": dict(
        pdf="GBT_4458.4-2003_机械制图_尺寸注法.pdf",
        page=15,                 # 表 A.1 所在页（1 基）
        title="GB/T 4458.4-2003 机械制图 尺寸注法 · 表 A.1 标注尺寸的符号及缩写词",
        clause="§5 标注尺寸的符号及缩写词 / 附录 A（规范性附录）表 A.1",
        rows=T_44584,
        how="ocr",               # 该 PDF 无可用文本层（假文本层，见 00-标准清单与可解析性.md）
        word="GB_T 4458.4-2003 机械制图  尺寸注法_扫描版.docx",
    ),
}


def safe(s, n=28):
    s = re.sub(r'[\\/:*?"<>|\s]+', "_", s).strip("_")
    return s[:n] or "x"


def find_rows(page, page_px, col_x_range, want, pad_ratio=0.5):
    """用「含义列」的文字 y 中心定位各行，再按相邻中点切分。

    为什么不用表格线：本 PDF 的表格线是矢量层、文字是扫描图层，两者错位
    最多约 80px（实测：型材行文字 y=3062~3128，而它对应的线区间是 2917~3042）。
    用文字位置定行、用相邻中点定边界，每条切图必然包含自己的文字。
    """
    blocks = page.get_text("blocks") or []
    cand = []
    for b in blocks:
        x0, y0, x1, y1, txt = b[0] * 300 / 72, b[1] * 300 / 72, b[2] * 300 / 72, b[3] * 300 / 72, b[4]
        if not (txt or "").strip():
            continue
        xc = (x0 + x1) / 2
        if col_x_range[0] <= xc <= col_x_range[1]:
            cand.append(((y0 + y1) / 2, y0, y1, (txt or "").strip()))
    cand.sort()
    # 文字只能从 get_text 拿到；该 PDF 是假文本层，块会是乱码 → 回退到 OCR 版面
    return cand


def rows_from_ocr_layout(layout_json, col_x_range, want, page_h):
    """从已落盘的 OCR 版面（tmp/layout_*.json 格式）取含义列 16 个文字块。"""
    lay = json.load(open(layout_json, encoding="utf-8"))
    hits = []
    for L in lay["lines"]:
        for x0, x1, y0, y1, t in L["items"]:
            xc = (x0 + x1) / 2
            if col_x_range[0] <= xc <= col_x_range[1]:
                hits.append(((y0 + y1) / 2, y0, y1, t))
                break
    # 同时收「符号列」的文字 bbox（有则用它定裁剪范围，比固定列宽准得多）
    symbox = []
    for L in lay["lines"]:
        for x0, x1, y0, y1, t in L["items"]:
            if x0 > 1600:
                symbox.append(((y0 + y1) / 2, x0, x1, t))
    # 同时收「符号列」的文字 bbox（有则用它定裁剪范围，比固定列宽准得多）
    symbox = []
    for L in lay["lines"]:
        for x0, x1, y0, y1, t in L["items"]:
            if x0 > 1600:
                symbox.append(((y0 + y1) / 2, x0, x1, t))
    hits.sort()
    # 去掉表头（"含" / "义" 各成一个块）与页眉/附录标题
    hits = [h for h in hits if h[0] > 950]
    if len(hits) < len(want):
        raise SystemExit("含义列只找到 %d 块，少于 %d 条，需人工检查版面" % (len(hits), len(want)))
    # 顺序固定，取前 N 个（OCR 文本可能读错字，但位置顺序可靠）
    hits = hits[:len(want)]
    bounds = []
    for i, (yc, y0, y1, t) in enumerate(hits):
        top = (hits[i - 1][0] + yc) / 2 if i else max(0, y0 - 60)
        bot = (hits[i + 1][0] + yc) / 2 if i < len(hits) - 1 else min(page_h, y1 + 70)
        # 该行的符号列 bbox（取 y 中心落在本行内的）
        sb = [(x0, x1, tx) for (ys, x0, x1, tx) in symbox if top <= ys <= bot and x1 - x0 < 500]
        bounds.append((int(top), int(bot), yc, t,
                       (min(a for a, _, _ in sb), max(b for _, b, _ in sb), " ".join(c for _, _, c in sb))
                       if sb else None))
    return bounds


def crop(page, clip_px, zoom):
    z = 300 / 72.0
    r = pymupdf.Rect(clip_px[0] / z, clip_px[1] / z, clip_px[2] / z, clip_px[3] / z)
    r = pymupdf.Rect(max(0, r.x0), max(0, r.y0),
                     min(page.rect.x1, r.x1), min(page.rect.y1, r.y1))
    pm = page.get_pixmap(clip=r, dpi=int(300 * zoom))
    return pm


def tight_x(page, y0, y1, x0, x1, zoom=3.0, pad=80):
    """把裁剪框按墨迹收紧到符号实际所在列（否则符号只占中间一小块，两边全空白）。

    只在给定的符号列范围内找墨迹，**不改变纵向行边界**，也不判内容。
    """
    pm = crop(page, (x0, y0, x1, y1), zoom)
    a = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    g = a[:, :, :3].mean(axis=2) if pm.n >= 3 else a[:, :, 0]
    cols = (g < 160).any(axis=0)
    idx = np.flatnonzero(cols)
    if len(idx) == 0:
        return x0, x1
    z = 300 / 72.0
    left = x0 + idx[0] / zoom
    right = x0 + idx[-1] / zoom
    return (max(x0, int(left - pad)), min(x1, int(right + pad)))


def tight_x(page, y0, y1, x0, x1, zoom=3.0, pad=80):
    """把裁剪框按墨迹收紧到符号实际所在列（否则符号只占中间一小块，两边全空白）。

    只在给定的符号列范围内找墨迹，**不改变纵向行边界**，也不判内容。
    """
    pm = crop(page, (x0, y0, x1, y1), zoom)
    a = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    g = a[:, :, :3].mean(axis=2) if pm.n >= 3 else a[:, :, 0]
    cols = (g < 160).any(axis=0)
    idx = np.flatnonzero(cols)
    if len(idx) == 0:
        return x0, x1
    z = 300 / 72.0
    left = x0 + idx[0] / zoom
    right = x0 + idx[-1] / zoom
    return (max(x0, int(left - pad)), min(x1, int(right + pad)))


def ink_ratio(pm):
    a = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    if pm.n >= 3:
        g = a[:, :, :3].mean(axis=2)
    else:
        g = a[:, :, 0]
    return float((g < 128).mean())


def write_item(d, code, name, cands, row, geom, std, img, out_dir, ink):
    top, bot, yc, name_ocr = row
    crop_path, row_path, page_path = img

    L = []
    L.append("# %s · %s" % (code, name))
    L.append("")
    L.append("> ⚠ **本页全部内容待你确认。** 机器只提供几何位置与渲染图，"
             "**不对符号形状下任何结论**（符号形状只认人眼，OCR 与 word 都会错）。")
    L.append("")
    L.append("## 一、定位")
    L.append("")
    L.append("| 项 | 值 |")
    L.append("|---|---|")
    L.append("| 标准 | %s |" % std["title"])
    L.append("| 条款 | %s |" % std["clause"])
    L.append("| PDF | [`%s`](%s) |" % (std["pdf"], std["pdf"].replace(" ", "%20")))
    L.append("| 页 | **p%d** |" % std["page"])
    L.append("| 表格行号 | 第 %d 条（共 %d 条） |" % (int(code[1:]), len(std["rows"])))
    L.append("| 行区间（px@300） | y = %d ~ %d（中心 %d） |" % (top, bot, yc))
    L.append("| 含义列 | x = %d ~ %d |" % (geom["col_name"][0], geom["col_name"][1]))
    L.append("| 符号列（表格） | x = %d ~ %d |" % (geom["col_sym"][0], geom["col_sym"][1]))
    L.append("| 符号列（裁切范围） | x = %d ~ %d%s |"
             % (geom["tx"][0], geom["tx"][1],
                "（按该行符号文字 bbox ±90px）" if geom.get("sbox") else "（纯图形，用固定中心带）"))
    L.append("| 裁剪图墨迹占比 | %.2f%% |" % (ink * 100))
    L.append("")
    L.append("![符号](%s)" % crop_path)
    L.append("")
    L.append("*（上面是「符号列」放大 4×；下面整行含序号、含义、符号，2.5×）*")
    L.append("")
    L.append("![整行](%s)" % row_path)
    L.append("")
    L.append("![整页定位](%s)" % page_path)
    L.append("")
    L.append("## 二、客观事实")
    L.append("")
    L.append("| 来源 | 内容 | 可信度 |")
    L.append("|---|---|---|")
    L.append("| 本 PDF 文本层 | **不可用**（假文本层：`/ToUnicode` 缺失，编码声明与字形不符） | — |")
    L.append("| 赠送 word 版给的含义 | `%s` | **待原文核对**（word 自注「存在误差，以PDF为准」） |" % name)
    L.append("| 本页 OCR 读到的含义列 | `%s` | **不可信**（仅用于定位行，不作依据） |" % name_ocr)
    L.append("| 本页 OCR 读到的**符号列** | %s | **不可信**（符号列几乎全错，见 README §一） |"
             % ("`%s`" % geom["sbox"][2] if geom.get("sbox") else "**未读到任何字符**（纯图形符号）"))
    L.append("| 行区间来源 | 「含义列文字中心 + 相邻中点」%d~%d；表格线区间另见 README | 可靠（几何推导） |"
             % (top, bot))
    L.append("")
    L.append("## 三、待你确认")
    L.append("")
    L.append("**① 这个符号在图上长什么样？**（看上面的放大图）")
    L.append("")
    L.append("**② 它是不是下面某一个？**（候选来自 word 骨架 + 通用写法，**是建议不是依据**）")
    L.append("")
    L.append("| 候选 | 说明 | 选它 |")
    L.append("|---|---|---|")
    for c in cands:
        L.append("| `%s` | — | ☐ |" % c)
    L.append("| 以上都不对（请写出实际形状/字符） | — | ☐ |")
    L.append("")
    L.append("**③ 含义是不是 `%s`？** 若是别的，请写出。 ☐ 是 ／ ☐ 否：________" % name)
    L.append("")
    L.append("## 四、备注")
    L.append("")
    L.append("- 本条坐标由「含义列文字中心 + 相邻中点」推出，**不是**用表格线切"
             "（本 PDF 矢量表格线与扫描文字层错位可达 80px，实测型材行文字 y=3062~3128 而线区间是 2917~3042）。")
    L.append("- 确认后本条的结论会写进 `docs/04-国标知识库/symbols.json`，"
             "本目录只留过程与取证。")
    L.append("")
    fn = os.path.join(out_dir, "%s_%s.md" % (code, safe(name)))
    with open(fn, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L) + "\n")
    return fn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--std", default="4458.4")
    ap.add_argument("--layout", default="tmp/layout_4458_p15.json")
    a = ap.parse_args()

    std = STDS[a.std]
    pdf = os.path.join(STD_DIR, std["pdf"])
    out_dir = os.path.join(OUT_ROOT, safe(os.path.splitext(std["pdf"])[0], 40))
    img_dir = os.path.join(out_dir, "img")
    os.makedirs(img_dir, exist_ok=True)
    # PDF 副本（相对路径引用要用）
    import shutil
    shutil.copy2(pdf, os.path.join(out_dir, std["pdf"]))

    doc = pymupdf.open(pdf)
    page = doc[std["page"] - 1]
    # 全页先渲一遍，拿像素尺寸
    full = page.get_pixmap(dpi=DPI)
    page_h, page_w = full.height, full.width

    col_no = (275, 463)
    col_name = (463, 1440)
    col_sym = (1440, 2192)
    geom = {"col_no": col_no, "col_name": col_name, "col_sym": col_sym}

    # 表格水平线（仅用于 README 对照与表格起止确认，不用于切行）
    _hs = set()
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                pa, pb = it[1], it[2]
                if abs(pa.y - pb.y) < 3 and abs(pa.x - pb.x) > 60:
                    _hs.add(round((pa.y + pb.y) / 2 * 300 / 72))
    hline = sorted(_hs)
    print("表格水平线 %d 条：%s" % (len(hline), hline[:4] + ["..."] + hline[-2:] if len(hline) > 6 else hline))

    # 表格水平线（仅用于 README 对照与表格起止确认，不用于切行）
    _hs = set()
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                pa, pb = it[1], it[2]
                if abs(pa.y - pb.y) < 3 and abs(pa.x - pb.x) > 60:
                    _hs.add(round((pa.y + pb.y) / 2 * 300 / 72))
    hline = sorted(_hs)
    print("表格水平线 %d 条：%s" % (len(hline), hline[:4] + ["..."] + hline[-2:] if len(hline) > 6 else hline))

    bounds = rows_from_ocr_layout(a.layout, col_name, std["rows"], page_h)
    print("定位到 %d 行" % len(bounds))

    rows_out = []
    for (code, name, cands), (top, bot, yc, ocr_name, sbox) in zip(std["rows"], bounds):
        # 裁剪范围：优先用该行符号文字的 bbox ±90px；纯图形符号（无文字）用固定中心带
        if sbox:
            pad = 90
            tx0 = max(col_sym[0], sbox[0] - pad)
            tx1 = min(col_sym[1], sbox[1] + pad)
        else:
            tx0, tx1 = 1740, 2050      # 符号实测集中在 1820~1958（见 layout.json）
        cp = crop(page, (tx0, top + 6, tx1, bot - 6), 4.0)
        cp_path = os.path.join(img_dir, "%s_crop.png" % code)
        cp.save(cp_path)
        # 整行（序号 + 含义 + 符号）
        rp = crop(page, (col_no[0] - 10, top + 4, col_sym[1] + 10, bot - 4), 2.5)
        rp_path = os.path.join(img_dir, "%s_row.png" % code)
        rp.save(rp_path)
        # 整页 + 红框
        pg = pymupdf.open(pdf)[std["page"] - 1]
        z = 300 / 72.0
        rect = pymupdf.Rect(tx0 / z, (top + 6) / z, tx1 / z, (bot - 6) / z)
        pg.draw_rect(rect, color=(1, 0, 0), width=2)
        pp = pg.get_pixmap(dpi=110)
        pp_path = os.path.join(img_dir, "%s_page.png" % code)
        pp.save(pp_path)

        ink = ink_ratio(cp)
        geom["tx"] = (tx0, tx1)
        geom["sbox"] = sbox
        geom["sbox"] = sbox
        geom["tx"] = (tx0, tx1)
        geom["sbox"] = sbox
        geom["sbox"] = sbox
        fn = write_item(out_dir, code, name, cands, (top, bot, yc, ocr_name), geom, std,
                        ("img/%s_crop.png" % code, "img/%s_row.png" % code, "img/%s_page.png" % code),
                        out_dir, ink)
        rows_out.append((code, name, ocr_name, top, bot))
        print("  %s %-10s y=%4d~%4d  OCR含义=%r" % (code, name, top, bot, ocr_name))

    # README 总表
    L = ["# 待确认 · %s" % std["title"], "",
         "> 本目录是**人确认**环节的取证包：每条一张符号放大图 + 整行图 + 整页定位图。",
         "> **机器不下结论**（纪律：符号形状只认人眼，OCR 与 word 都会错）。", "",
         "## 一、这份标准为什么必须人确认", "",
         "| 事实 | 值 |", "|---|---|",
         "| 文本层 | **不可用**（`/ToUnicode` 缺失，编码声明与字形不符，提取出 ASCII 乱码） |",
         "| 赠送 word 版 | 有 16 条含义骨架可定位，但**符号形状有错**（`Ø`→「中」、`□`→「口」、深度→「工」、弧长→「∩」） |",
         "| 本页 OCR | 含义列能读，**符号列几乎全错**（实测：沉孔读成 `7`、展开长读成 `Q`、序号 9 读成 `6`） |",
         "| 结论 | 含义可用「word 骨架 + OCR 交叉」定位；**符号形状只能看图** |", "",
         "## 二、16 条清单", "",
         "| # | 含义（word 骨架，待核） | 本页 OCR 读到的含义 | 行区间（px@300） | 档案 | 符号图 |",
         "|---|---|---|---|---|---|"]
    for code, name, ocr_name, top, bot in rows_out:
        L.append("| %s | **%s** | `%s` | %d~%d | [`%s`](%s) | ![](img/%s_crop.png) |"
                 % (code.replace("S", ""), name, ocr_name, top, bot,
                    os.path.basename(next(f for f in os.listdir(out_dir)
                                          if f.startswith(code + "_") and f.endswith(".md"))),
                    next(f for f in os.listdir(out_dir)
                         if f.startswith(code + "_") and f.endswith(".md")).replace(" ", "%20"),
                    code))
    L += ["", "## 三、为什么行边界用「文字中心」而不是「表格线」", "",
          "本 PDF 的表格线是**矢量层**、文字是**扫描图层**，两者错位随页面向下累积（实测达 80px）。",
          "若按表格线切，后面的行会切到邻行内容。对照如下：", "",
          "| 条 | 表格线区间 | 文字中心区间 | 偏差 |", "|---|---|---|---|"]
    for i, (code, name, ocr_name, top, bot) in enumerate(rows_out):
        li = (hline[i], hline[i + 1]) if i + 1 < len(hline) else (None, None)
        if li[0] is None:
            continue
        off = top - li[0]
        if i < 3 or i >= len(rows_out) - 2:
            L.append("| %s %s | %d~%d | %d~%d | **%+d** |"
                     % (code, name, li[0], li[1], top, bot, off))
    L += ["", "→ 结论：**必须用文字中心**（或用文字区间的中点），表格线只能用来确认表格起止。", "",
          "## 四、怎么确认最快", "",
           "1. 打开任一条档案，看第一张「符号放大图」；",
           "2. 在「待你确认」的候选表里勾一个，或写出实际字符；",
           "3. 含义若不是 word 给的那个，直接写出。",
           "", "全部确认后我再构建 `docs/04-国标知识库/symbols.json`（只放成品，不放原始解析结果）。", ""]
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L) + "\n")

    json.dump({"std": std["pdf"], "page": std["page"], "geom": geom,
               "rows": [{"code": c, "name": n, "ocr_name": o, "y0": t, "y1": b}
                        for c, n, o, t, b in rows_out]},
              open(os.path.join(out_dir, "layout.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n输出目录：%s" % out_dir)
    doc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
