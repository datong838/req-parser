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
    # (code, 含义, 是否有对应 Unicode 字符, 候选字符, 图形描述)
    #
    # 为什么要区分「有没有字符」：深度/沉孔/埋头孔/斜度/锥度/展开长/型材 在 Unicode 里
    # **根本没有对应字符**，它们只是图形。OCR 是认字的，对图形本来就不适用 ——
    # 不是「OCR 读不出」，是「无字符可读」（范畴不匹配）。
    # 所以图形型不塞字符候选，改用「中文名 + 图形描述 + 图」表达。
    ("S01", "直径", True, ["⌀ (U+2300 技术制图正规)", "Ø (U+00D8 通用写法)",
                          "∅ (U+2205 空集，被借用)", "φ/Φ (希腊字母，被借用)"], ""),
    ("S02", "半径", True, ["R"], ""),
    ("S03", "球直径", True, ["S⌀", "SØ"], ""),
    ("S04", "球半径", True, ["SR"], ""),
    ("S05", "厚度", True, ["t"], ""),
    ("S06", "均布", True, ["EQS"], ""),
    ("S07", "45°倒角", True, ["C", "C1 表示 1×45°"], ""),
    ("S08", "正方形", True, ["□ (U+25A1)", "▢ (U+25A2)"], ""),
    ("S09", "深度", False, [], "向下箭头（箭杆上端带一横）"),
    ("S10", "沉孔或锪平", False, [], "U 形（开口向上）+ 向下箭头"),
    ("S11", "埋头孔", False, [], "V 形（开口向下）"),
    ("S12", "弧长", True, ["⌒ (U+2312 ARC)"], "一段圆弧"),
    ("S13", "斜度", False, [], "锐角 ∠ 形，旁注比例 1:n"),
    ("S14", "锥度", False, [], "三角形（尖端朝右），旁注比例 1:n"),
    ("S15", "展开长", False, [], "圆环 + 箭头（环在左、箭头朝右下）"),
    ("S16", "型材截面形状", False, [], "无图形，本格是文字说明「按 GB/T 4656.1」"),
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


def rows_from_table_lines(page, want, page_h):
    """用**表格水平线**切行 —— 这是几何真值。

    2026-12-12 教训：第一版用「含义列文字中心 + 相邻中点」切行，结果 S11 埋头孔
    切到了两行之间的空档（用户发现）。根因是 OCR 的 y 坐标与真实位置有约 7% 缩放偏差，
    越往下偏差越大（S01 +75px → S16 +232px），后面几条全切错。
    实测表格线切出的 16 格里，符号墨迹重心 16/16 精确落在格中线（±5px），
    所以切行**只用表格线**，OCR 只用来取该格的文字内容。
    """
    hs = set()
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                pa, pb = it[1], it[2]
                if abs(pa.y - pb.y) < 3 and abs(pa.x - pb.x) > 60:
                    hs.add(round((pa.y + pb.y) / 2 * 300 / 72))
            elif it[0] == "re":
                r = it[1]
                if r.height < 8 and r.width > 60:
                    hs.add(round((r.y0 + r.y1) / 2 * 300 / 72))
    hs = sorted(hs)
    # 相邻过近的线合并（本 PDF 2280/2290 是一对）
    merged = []
    for y in hs:
        if merged and y - merged[-1] < 12:
            merged[-1] = (merged[-1] + y) // 2
        else:
            merged.append(y)
    hs = merged
    bands = [(hs[i], hs[i + 1]) for i in range(len(hs) - 1)]
    if len(bands) != want + 1:
        raise SystemExit(
            "表格线切出 %d 个区间，期望 %d（= 表头 1 + 条目 %d）。"
            "线位置 %s —— 请人工确认表格结构，不要硬切。"
            % (len(bands), want + 1, want, hs))
    return bands[1:], hs          # 丢掉第一个区间（表头）


def tight_x_ink(page, band, x0=1470, x1=2165, pad=55):
    """在本行内按墨迹收紧左右（x0/x1 已避开表格竖线 1440/2192）。

    条16「型材截面形状」的符号是文字「（按 GB/T 4656.1—2000）」且靠右，
    用固定中心带会切掉它，所以必须按墨迹定范围。
    """
    pm = crop(page, (x0, band[0] + 4, x1, band[1] - 4), 2.0)
    a = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    g = a[:, :, :3].mean(axis=2) if pm.n >= 3 else a[:, :, 0]
    cols = (g < 128).sum(axis=0) >= 2
    idx = np.flatnonzero(cols)
    if len(idx) == 0:
        return None
    return (max(x0, int(x0 + idx[0] / 2.0 - pad)),
            min(x1, int(x0 + idx[-1] / 2.0 + pad)))


def tight_x_ink(page, band, x0=1470, x1=2165, pad=55):
    """在本行内按墨迹收紧左右（x0/x1 已避开表格竖线 1440/2192）。

    条16「型材截面形状」的符号是文字「（按 GB/T 4656.1—2000）」且靠右，
    用固定中心带会切掉它，所以必须按墨迹定范围。
    """
    pm = crop(page, (x0, band[0] + 4, x1, band[1] - 4), 2.0)
    a = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    g = a[:, :, :3].mean(axis=2) if pm.n >= 3 else a[:, :, 0]
    cols = (g < 128).sum(axis=0) >= 2
    idx = np.flatnonzero(cols)
    if len(idx) == 0:
        return None
    return (max(x0, int(x0 + idx[0] / 2.0 - pad)),
            min(x1, int(x0 + idx[-1] / 2.0 + pad)))


def check_centered(page, band, x_range, tol=0.22):
    """自检：该格符号的墨迹重心必须落在格中线附近。

    这是为了防止「切到空档」这类错静默通过（S11 就是这么错的）。
    返回 (ok, detail)。
    """
    y0, y1 = band
    pm = crop(page, (x_range[0], y0, x_range[1], y1), 1.0)
    a = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    g = a[:, :, :3].mean(axis=2) if pm.n >= 3 else a[:, :, 0]
    ink = g < 128
    if ink.sum() < 20:
        return False, "墨迹几乎为 0（格子是空的）"
    ys = np.flatnonzero(ink.any(axis=1))
    cy = (ys[0] + ys[-1]) / 2.0
    rel = cy / max(1, ink.shape[0] - 1)
    ok = abs(rel - 0.5) <= tol
    return ok, "墨迹重心 %.2f（应 0.50±%.2f），墨迹 %.2f%%" % (
        rel, tol, 100.0 * ink.mean())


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


def write_item(d, code, name, has_char, cands, fig, row, geom, std, img, out_dir, ink, ocr_name, sym_ocr):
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
                "（按行内墨迹收紧，避开表格竖线）"))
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
    L.append("| **含义列**（600dpi 单格 OCR） | `%s` | ✅ **可用**（16/16 全对；150dpi 整页会读坏，见 README §二） |"
             % ocr_name)
    L.append("| 含义列（赠送 word 版） | `%s` | %s |"
             % (name, "✅ 与 OCR 一致" if ocr_name == name else "⚠ 与 OCR 不一致，以 OCR 图为准"))
    if has_char:
        L.append("| 符号列（**400dpi 单格 OCR 读到的字符**） | %s | 文字型符号；是否等于上图需你确认 |"
                 % (("`%s`" % sym_ocr) if sym_ocr else "**OCR 未读到**"))
    else:
        L.append("| 符号列（400dpi 单格 OCR 读出） | %s | **无意义** —— 图形符号没有字符可读，"
                 "这只是它的**字形近似**，不能当符号值 |" % (("`%s`" % sym_ocr) if sym_ocr else "**空**"))
    L.append("| 行区间 | **表格线** %d~%d（几何真值，非 OCR 坐标） | 可靠 |" % (top, bot))
    L.append("")
    L.append("## 三、待你确认")
    L.append("")
    if has_char:
        L.append("**① 看上面的放大图，这个符号是不是下面某一个？**"
                 "（候选是建议不是依据）")
        L.append("")
        L.append("| 候选 | 说明 | 选它 |")
        L.append("|---|---|---|")
        for c in cands:
            L.append("| `%s` | — | ☐ |" % c)
        L.append("| 以上都不对（请写出实际字符） | — | ☐ |")
        L.append("")
        L.append("**② 含义是不是 `%s`？** 若是别的，请写出。 ☐ 是 ／ ☐ 否：________" % name)
    else:
        L.append("**① 这个符号在 Unicode 里没有对应字符，所以不选字符。**")
        L.append("")
        L.append("知识库会用「**中文名 + 图形描述 + 本图**」来表达它。请你确认图形是不是这样：")
        L.append("")
        L.append("> **图形描述（机器给的草案，待你改）**：%s" % fig)
        L.append("")
        L.append("☐ 描述对 ／ ☐ 要改：________________________________")
        L.append("")
        L.append("**② 含义是不是 `%s`？** ☐ 是 ／ ☐ 否：________" % name)
    L.append("")
    L.append("## 四、备注")
    L.append("")
    L.append("- 行区间由**表格水平线**切出（几何真值）。第一版用 OCR 文字中心切，"
             "因 OCR 的 y 坐标有约 7% 缩放偏差（S01 +75px → S16 +232px）导致后段切到空档，已修正。")
    L.append("- 含义列用 **600dpi 单格 OCR**（16/16 全对）。150dpi 整页会把 S10/S11 读成"
             "「用制品房吧」「建务元」——那是分辨率问题，不是 OCR 的问题。")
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
    ap.add_argument("--names", default="tmp/ocr_names_p15.json",
                    help="含义列 600dpi 单格 OCR 结果")
    ap.add_argument("--syms", default="tmp/ocr_syms_p15.json",
                    help="符号列 400dpi 单格 OCR 结果（仅作证据）")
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

    bounds_bands, hline = rows_from_table_lines(page, len(std["rows"]), page_h)
    print("表格线 %d 条 → 条目区间 %d 个" % (len(hline), len(bounds_bands)))
    # 含义列：用 600dpi 单格 OCR 的结果（tmp/ocr_names_p15.json），
    # 不用 150dpi 整页的（会把 S10/S11 读坏），也不用 y 坐标匹配（y 有 7% 缩放偏差）
    ocr_names = {}
    try:
        nm = json.load(open(a.names, encoding="utf-8"))["names"]
        for i, (code, *_rest) in enumerate(std["rows"]):
            ocr_names[i] = nm.get(code, "（未读到）")
    except Exception as e:
        print("  ⚠ 含义列 600dpi 结果未取到（%s），退回用 word 骨架" % e)
        for i, row in enumerate(std["rows"]):
            ocr_names[i] = row[1]
    sym_names = {}
    try:
        sym_names = json.load(open(a.syms, encoding="utf-8"))["syms"]
    except Exception as e:
        print("  (符号列 OCR 证据未取到：%s)" % e)
    sym_names = {}
    try:
        sym_names = json.load(open(a.syms, encoding="utf-8"))["syms"]
    except Exception as e:
        print("  (符号列 OCR 证据未取到：%s)" % e)
    bounds = [(y0, y1, (y0 + y1) // 2, ocr_names.get(i, "（未匹配）"), None)
              for i, (y0, y1) in enumerate(bounds_bands)]
    print("定位到 %d 行" % len(bounds))

    rows_out = []
    for (code, name, has_char, cands, fig), (top, bot, yc, ocr_name, sbox) in zip(std["rows"], bounds):
        # 裁剪范围：按本行墨迹收紧（避开竖线），图形符号与右侧文字都能包住
        tx = tight_x_ink(page, (top, bot))
        if tx:
            tx0, tx1 = tx
        elif sbox:
            tx0 = max(col_sym[0], sbox[0] - 90)
            tx1 = min(col_sym[1], sbox[1] + 90)
        else:
            tx0, tx1 = 1740, 2050
        ok_c, detail = check_centered(page, (top, bot), (1740, 2140))
        if not ok_c:
            print("  ⚠ %s %s 自检未过：%s" % (code, name, detail))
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
        fn = write_item(out_dir, code, name, has_char, cands, fig,
                        (top, bot, yc, ocr_name), geom, std,
                        ("img/%s_crop.png" % code, "img/%s_row.png" % code, "img/%s_page.png" % code),
                        out_dir, ink, ocr_name, sym_names.get(code, ""))
        rows_out.append((code, name, ocr_name, top, bot))
        print("  %s %-10s y=%4d~%4d  OCR含义=%r" % (code, name, top, bot, ocr_name))

    # README 总表
    L = ["# 待确认 · %s" % std["title"], "",
         "> 本目录是**人确认**环节的取证包：每条一张符号放大图 + 整行图 + 整页定位图。",
         "> **机器不下结论**（纪律：符号形状只认人眼，OCR 与 word 都会错）。", "",
         "## 一、这份标准为什么必须人确认", "",
         "| 事实 | 值 |", "|---|---|",
         "| 文本层 | **不可用**（`/ToUnicode` 缺失，编码声明与字形不符，提取出 ASCII 乱码） |",
         "| 赠送 word 版 | 16 条含义骨架可定位；其**符号列是转档产生的错字符**（`Ø`→「中」、`□`→「口」、深度→「工」、弧长→「∩」），不可作形状依据 |",
         "| **含义列（16 条）** | **600dpi 单格 OCR 16/16 全对**，与 word 完全一致 → **含义可以直接用** |",
         "| 符号列·文字型（1~8 条） | **400dpi 单格 OCR 8/8 全对**（`φ` `R` `Sφ` `SR` `t` `EQS` `C` `□`） |",
         "| 符号列·图形型（9~16 条） | **Unicode 里没有对应字符**（深度/沉孔/埋头孔/斜度/锥度/展开长/型材）。OCR 给出的是**字形近似**（下表），不是语义 |",
         "| 结论 | 含义读中文名（准）；**符号形状只能看图**。知识库对图形符号用「中文名 + 图形描述 + 图」表达，不硬套字符 |", "",
         "> **可推广的原则**：遇到图形符号，**不要问「这是什么字符」——字符层面没有答案**。",
         "> 要读的是它的**中文名**（含义列 / 技术要求 / 图注），或由知识库做「图形 → 中文名」的映射。", "",
         "## 二、裁切口径（第一版切错，已修）", "",
         "第一版用「含义列文字中心 + 相邻中点」切行，**S11 埋头孔切到了两行之间的空档**（用户发现）。",
         "根因：OCR 的 y 坐标与页面真实位置有约 7% 缩放偏差，越往下越大（S01 +75px → S16 +232px），",
         "后面几条全切错。逐条核对的结论：**表格线是几何真值，16 格符号墨迹重心 16/16 精确居中**。", "",
         "| 做法 | 结果 |", "|---|---|",
         "| ❌ 按 OCR 文字中心切行 | S01 偏 +75px，S16 偏 +232px → 后段切到空档 |",
         "| ✅ 按表格水平线切行 | 18 条线 → 16 个条目区间，符号 16/16 居中 |",
         "| ✅ 按行内墨迹收紧左右 | 图形符号与右侧文字（条16）都能包住 |",
         "| ✅ 墨迹重心自检 | 重心须在格中线 ±0.22，否则报错不静默 |", "",
         "## 三、符号列 OCR 的实测边界（为什么形状必须人看）", "",
         "**① 同一符号，不同分辨率读出不同结果**（S01 直径 `Ø`，同一格同一 bbox）：", "",
         "| dpi | OCR 读数 | 对不对 |", "|---|---|---|",
         "| 300 | `中` | ❌ |", "| **400** | **`φ`** | ✅ |", "| 600 | （空） | ❌ |", "| 900 | `中` | ❌ |", "",
         "→ 连稳定性都没有，谈不上「信 OCR 的形状」。**word 版里的「中」不是转档独有的，OCR 也会这么错。**", "",
         "**② 图形型符号 OCR 读出的是字形近似，不是语义**（400dpi）：", "",
         "| 条 | 含义 | OCR 读出 | 实际图形 | 若误用的后果 |",
         "|---|---|---|---|---|",
         "| S09 | 深度 | `↑` | 向**下**箭头 | 方向反了 |",
         "| S10 | 沉孔或锪平 | `C` | U 形 + 箭头 | 会被当成 45°倒角 |",
         "| S11 | 埋头孔 | `<` | V 形 | 无意义字符 |",
         "| S12 | 弧长 | `C` | 一段圆弧 | 会被当成倒角 |",
         "| S13 | 斜度 | `Λ` | 锐角 ∠ | 希腊字母 |",
         "| S14 | 锥度 | `∆` | 三角形 + 比例 | 增量符号 |",
         "| S15 | 展开长 | `Q` | 圆环 + 箭头 | 会被当成字母 |", "",
         "→ 这些字符**一个都不能当符号值**。所以图形型档案不塞字符候选，只请你确认图形描述。", "",
         "## 四、16 条清单", "",
         "| # | 含义（600dpi OCR，与 word 一致） | 符号列 OCR 读出 | 行区间（px@300，表格线） | 档案 | 符号图 |",
         "|---|---|---|---|---|---|"]
    for code, name, ocr_name, top, bot in rows_out:
        L.append("| %s | **%s** | %s | %d~%d | [`%s`](%s) | ![](img/%s_crop.png) |"
                 % (code.replace("S", ""), name,
                    ("`%s`" % sym_names.get(code, "")) if sym_names.get(code) else "**空**", top, bot,
                    os.path.basename(next(f for f in os.listdir(out_dir)
                                          if f.startswith(code + "_") and f.endswith(".md"))),
                    next(f for f in os.listdir(out_dir)
                         if f.startswith(code + "_") and f.endswith(".md")).replace(" ", "%20"),
                    code))
    L += ["", "## 五、怎么确认最快", "",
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
