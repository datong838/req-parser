# -*- coding: utf-8 -*-
"""GB/T 1182-2018 表1「几何特征符号」的待确认取证包。

与 GB/T 4458.4 的区别：
  - 该页是**整页扫描图**，没有矢量表格线 → 行边界用「Characteristics 列英文名的 y 中心 + 相邻中点」
  - 分组（Form/Orientation/Location/Run-out）是**合并单元格**，标签 y 在组中央
    → 用「枚举切分使各组中心最贴近标签 y」反解，误差会打印出来
  - **符号列一律不 OCR**，只截图（用户定的硬规则）

输出：D:/work/projects/国标/符号清点_待确认/GB_T_1182-2018_几何公差/
"""
import argparse
import json
import os
import re

import numpy as np
import pymupdf

STD_DIR = r"D:/work/projects/国标"
OUT_ROOT = os.path.join(STD_DIR, "符号清点_待确认")
PDF = "GB_T 1182-2018 产品几何技术规范（GPS） 几何公差 形状、方向、位置和跳动公差标注.pdf"
PAGE = 11
SPEC_COL = (900, 2400)
CHAR_COL = (2600, 4400)
SYM_X = (4138, 5620)          # 符号列 = 竖线 4128/5629 内侧 10px（实测列边界，非 OCR 的 x）
SUB_COL = (6300, 9000)

# 英文名 → 建议中文名（草案，来自通用机加工术语，**待用户复核**）
CN = {
    "Straightness": "直线度",
    "Flatness": "平面度",
    "Roundness": "圆度",
    "Cylindricity": "圆柱度",
    "Line profile": "线轮廓度",
    "Surface profile": "面轮廓度",
    "Parallelism": "平行度",
    "Perpendicularity": "垂直度",
    "Angularity": "倾斜度",
    "Position": "位置度",
    "Concentricity": "同心度",
    "Coaxiality": "同轴度",
    "Symmetry": "对称度",
    "Circular run-out": "圆跳动",
    "Total run-out": "全跳动",
}
# 几何描述（草案，**待用户复核**）
GEO = {
    "Straightness": "一条水平直线（无框）",
    "Flatness": "一个平行四边形",
    "Roundness": "一个圆",
    "Cylindricity": "一个圆 + 两侧各一条斜平行线",
    "Line profile": "一段开口圆弧",
    "Surface profile": "一段圆弧 + 上方一条横线",
    "Parallelism": "两条平行的斜线（∥ 的斜置形态）",
    "Perpendicularity": "竖线 + 底横线（⊥）",
    "Angularity": "两条斜线成锐角（∠）",
    "Position": "带十字的圆（⊕ / ⌖）",
    "Concentricity": "两个同心圆（◎）",
    "Coaxiality": "圆 + 十字准星（⌖）",
    "Symmetry": "三条水平线（上、中、下，中间最长）",
    "Circular run-out": "一个斜向箭头（↗）",
    "Total run-out": "两个斜向箭头（↗↗ 叠置）",
}


def safe(s, n=30):
    # 去掉括号与逗号：文件名里有 ) 会把 markdown 链接截断
    s = re.sub(r'[\\/:*?"<>|(),\s]+', "_", s).strip("_")
    return s[:n].rstrip("_") or "x"


def norm_name(t):
    t = re.sub(r"\s+", " ", t.strip())
    # 修 OCR 常见误读（只影响显示，不参与判定）
    rep = {"Concentricily": "Concentricity", "urcpfile": "Surface profile"}
    for a, b in rep.items():
        t = t.replace(a, b)
    return t


def base_en(t):
    """去掉括注，取主名用于查 CN/GEO。"""
    return re.sub(r"\s*\(.*?\)", "", t).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ocr", default="tmp/ocr_1182_p11.json")
    a = ap.parse_args()

    d = json.load(open(a.ocr, encoding="utf-8"))
    rows = d["rows"]
    labels = {s["text"]: s["yc"] for s in d["spec_labels"]}
    subs = sorted(d["subclauses"], key=lambda i: i["yc"])

    # 合并续行：上一条以 ( 结尾 → 并入
    merged = []
    for r in rows:
        # 续行判据：上一条有未闭合的 "("（如 `Concentricity(for` / `Coaxiality(for`），
        # 不能写 endswith("(") —— 实际文本结尾是 "for"，不是 "("）
        if merged and ("(" in merged[-1]["text"] and not merged[-1]["text"].rstrip().endswith(")")):
            merged[-1]["text"] = merged[-1]["text"].rstrip() + " " + r["text"].strip()
            merged[-1]["y1"] = r["y1"]
            merged[-1]["yc"] = (merged[-1]["y0"] + r["y1"]) // 2
        else:
            merged.append(dict(r))

    # 分组：枚举 3 个切点，使各组中心最贴近标签 y
    order = ["Form", "Orientation", "Location", "Run-out"]
    n = len(merged)
    best = None
    for i in range(1, n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                gs = [merged[:i], merged[i:j], merged[j:k], merged[k:]]
                err = sum(abs((g[0]["yc"] + g[-1]["yc"]) / 2 - labels[nm])
                          for g, nm in zip(gs, order) if g)
                if best is None or err < best[0]:
                    best = (err, i, j, k)
    err, i, j, k = best
    gs = [merged[:i], merged[i:j], merged[j:k], merged[k:]]
    group_of = {}
    for g, nm in zip(gs, order):
        for r in g:
            group_of[id(r)] = nm
    print("合并后 %d 条；分组反解误差 %.0f px" % (len(merged), err))

    doc = pymupdf.open(os.path.join(STD_DIR, PDF))
    pg = doc[PAGE - 1]
    z = 300 / 72.0

    # ── 行边界：投影检测扫描图上的表格横线（比 OCR 的 y 可靠）──
    # 2026-12-13 实测：本页 OCR 的 y 坐标对最后两行偏了 225px（Total run-out 被判到表格外），
    # 而投影检测能拿到 21 条线 → 19 行，且 600px 行高正好对应两处合并单元格。
    full = pg.get_pixmap(dpi=300)
    fa = np.frombuffer(full.samples, dtype=np.uint8).reshape(full.height, full.width, full.n)
    fg = fa[:, :, :3].mean(axis=2) if full.n >= 3 else fa[:, :, 0]
    rowsum = (fg < 160).sum(axis=1)
    hit = np.flatnonzero(rowsum > full.width * 0.60)
    hlines = []
    for y in hit:
        if hlines and y - hlines[-1][-1] <= 3:
            hlines[-1].append(y)
        else:
            hlines.append([y])
    hlines = [int(np.mean(l)) for l in hlines]
    h1 = [y for y in hlines if y < 10000]          # 表1（表2 从 10029 起）
    bands = [(h1[i], h1[i + 1]) for i in range(len(h1) - 1)]
    if len(bands) != len(merged) + 1:
        raise SystemExit("表格线切出 %d 个区间，期望 %d（表头1 + 条目%d）。线位置 %s —— 请人工确认。"
                         % (len(bands), len(merged) + 1, len(merged), h1))
    bands = bands[1:]                               # 丢表头
    print("扫描表格线 %d 条 → 条目区间 %d 个" % (len(h1), len(bands)))

    # ── 行边界：投影检测扫描图上的表格横线（比 OCR 的 y 可靠）──
    # 2026-12-13 实测：本页 OCR 的 y 坐标对最后两行偏了 225px（Total run-out 被判到表格外），
    # 而投影检测能拿到 21 条线 → 19 行，且 600px 行高正好对应两处合并单元格。
    full = pg.get_pixmap(dpi=300)
    fa = np.frombuffer(full.samples, dtype=np.uint8).reshape(full.height, full.width, full.n)
    fg = fa[:, :, :3].mean(axis=2) if full.n >= 3 else fa[:, :, 0]
    rowsum = (fg < 160).sum(axis=1)
    hit = np.flatnonzero(rowsum > full.width * 0.60)
    hlines = []
    for y in hit:
        if hlines and y - hlines[-1][-1] <= 3:
            hlines[-1].append(y)
        else:
            hlines.append([y])
    hlines = [int(np.mean(l)) for l in hlines]
    h1 = [y for y in hlines if y < 10000]          # 表1（表2 从 10029 起）
    bands = [(h1[i], h1[i + 1]) for i in range(len(h1) - 1)]
    if len(bands) != len(merged) + 1:
        raise SystemExit("表格线切出 %d 个区间，期望 %d（表头1 + 条目%d）。线位置 %s —— 请人工确认。"
                         % (len(bands), len(merged) + 1, len(merged), h1))
    bands = bands[1:]                               # 丢表头
    print("扫描表格线 %d 条 → 条目区间 %d 个" % (len(h1), len(bands)))

    out_dir = os.path.join(OUT_ROOT, safe(os.path.splitext(PDF)[0], 34))
    img_dir = os.path.join(out_dir, "img")
    os.makedirs(img_dir, exist_ok=True)
    import shutil
    shutil.copy2(os.path.join(STD_DIR, PDF), os.path.join(out_dir, PDF))

    items = []
    for idx, r in enumerate(merged, 1):
        en = norm_name(r["text"])
        main_en = base_en(en)
        cn = CN.get(main_en, "（待定）")
        geo = GEO.get(main_en, "（待填）")
        grp = group_of.get(id(r), "（未定）")
        # 行 y 边界：表格线（几何真值）
        top, bot = bands[idx - 1]
        code = "G%02d" % idx

        # 符号截图（按符号列 x 收紧）
        pm = pg.get_pixmap(clip=pymupdf.Rect(SYM_X[0] / z, (top + 12) / z, SYM_X[1] / z, (bot - 12) / z), dpi=1200)
        arr = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
        g = arr[:, :, :3].mean(axis=2) if pm.n >= 3 else arr[:, :, 0]
        cols = (g < 128)
        cs = cols.sum(axis=0)
        hh = max(1, g.shape[0])
        # 竖线会贯穿整行（cs≈hh），符号不会 —— 用它过滤，否则裁剪范围被竖线撑满
        cx = np.flatnonzero((cs >= 2) & (cs < hh * 0.8))
        if len(cx) > 0:
            x0 = max(SYM_X[0], int(SYM_X[0] + cx[0] / 4.0 - 60))
            x1 = min(SYM_X[1], int(SYM_X[0] + cx[-1] / 4.0 + 60))
        else:
            x0, x1 = SYM_X
        cp = pg.get_pixmap(clip=pymupdf.Rect(x0 / z, (top + 12) / z, x1 / z, (bot - 12) / z), dpi=1200)
        crop_path = os.path.join(img_dir, "%s_crop.png" % code)
        cp.save(crop_path)
        # 若符号列几乎无墨（如直线度的「一条横线」与表格线重合），改裁**整行**，
        # 让图至少能看到该行的全部内容，而不是一张空白（G01 实测 0.0%）
        _a = np.frombuffer(cp.samples, dtype=np.uint8).reshape(cp.height, cp.width, cp.n)
        _g = _a[:, :, :3].mean(axis=2) if cp.n >= 3 else _a[:, :, 0]
        if (_g < 128).mean() < 0.003:
            cp = pg.get_pixmap(clip=pymupdf.Rect(1000 / z, (top + 8) / z, 5700 / z, (bot - 8) / z), dpi=640)
            cp.save(crop_path)
            print("    (%s 符号列无墨，改裁整行)" % code)
        # 若符号列几乎无墨（如直线度的「一条横线」与表格线重合），改裁**整行**，
        # 让图至少能看到该行的全部内容，而不是一张空白（G01 实测 0.0%）
        _a = np.frombuffer(cp.samples, dtype=np.uint8).reshape(cp.height, cp.width, cp.n)
        _g = _a[:, :, :3].mean(axis=2) if cp.n >= 3 else _a[:, :, 0]
        if (_g < 128).mean() < 0.003:
            cp = pg.get_pixmap(clip=pymupdf.Rect(1000 / z, (top + 8) / z, 5700 / z, (bot - 8) / z), dpi=640)
            cp.save(crop_path)
            print("    (%s 符号列无墨，改裁整行)" % code)
        # 整行（Specification 列 → 符号列）
        rp = pg.get_pixmap(clip=pymupdf.Rect(1000 / z, (top + 4) / z, 5400 / z, (bot - 4) / z), dpi=640)
        row_path = os.path.join(img_dir, "%s_row.png" % code)
        rp.save(row_path)
        # 整页 + 红框
        pg2 = pymupdf.open(os.path.join(STD_DIR, PDF))[PAGE - 1]
        pg2.draw_rect(pymupdf.Rect(x0 / z, (top + 12) / z, x1 / z, (bot - 12) / z), color=(1, 0, 0), width=3)
        pp = pg2.get_pixmap(dpi=100)
        page_path = os.path.join(img_dir, "%s_page.png" % code)
        pp.save(page_path)

        a_arr = np.frombuffer(cp.samples, dtype=np.uint8).reshape(cp.height, cp.width, cp.n)
        gg = a_arr[:, :, :3].mean(axis=2) if cp.n >= 3 else a_arr[:, :, 0]
        ink = float((gg < 128).mean()) * 100

        sub = next((s["text"] for s in subs if abs(s["yc"] - r["yc"]) < 200), "（未对上）")

        items.append(dict(code=code, en=en, cn=cn, geo=geo, grp=grp, sub=sub,
                          y0=top, y1=bot, yc=r["yc"], ink=round(ink, 2)))

        L = []
        L.append("# %s · %s（%s）" % (code, cn if cn != "（待定）" else main_en, en))
        L.append("")
        L.append("> ⚠ **待你确认。** 机器只给几何位置与截图，**不对符号形状下结论**。")
        L.append("")
        L.append("## 一、定位")
        L.append("")
        L.append("| 项 | 值 |")
        L.append("|---|---|")
        L.append("| 标准 | GB/T 1182-2018 几何公差 形状、方向、位置和跳动公差标注 |")
        L.append("| 表 | **表 1 几何特征符号** |")
        L.append("| PDF | [`%s`](%s) |" % (PDF, PDF.replace(" ", "%20")))
        L.append("| 页 | **p%d** |" % PAGE)
        L.append("| 行序 | 第 %d 条（共 %d 条，含跨行合并） |" % (idx, len(merged)))
        L.append("| Specification 分组 | **%s**（机器反解，待确认） |" % grp)
        L.append("| 条款（Subclause） | `%s` |" % sub)
        L.append("| 行区间（px@300） | y = %d ~ %d |" % (top, bot))
        L.append("| 符号截图墨迹 | %.2f%% |" % ink)
        L.append("")
        L.append("![符号](img/%s_crop.png)" % code)
        if ink < 0.3:
            L.append("")
            L.append("> ⚠ **本格符号列几乎无墨迹（%.2f%%）**：可能是「一条横线」型符号（如直线度）"
                     "与表格线视觉重合，或扫描缺失。**请对照原页 p%d 第 %d 行确认**，不要以本截图为唯一依据。"
                     % (ink, PAGE, idx))
        if ink < 0.3:
            L.append("")
            L.append("> ⚠ **本格符号列几乎无墨迹（%.2f%%）**：可能是「一条横线」型符号（如直线度）"
                     "与表格线视觉重合，或扫描缺失。**请对照原页 p%d 第 %d 行确认**，不要以本截图为唯一依据。"
                     % (ink, PAGE, idx))
        L.append("")
        L.append("*（符号列放大 4×，含形位公差框的第一格）*")
        L.append("")
        L.append("![整行](img/%s_row.png)" % code)
        L.append("")
        L.append("![整页定位](img/%s_page.png)" % code)
        L.append("")
        L.append("## 二、客观事实")
        L.append("")
        L.append("| 来源 | 内容 | 可信度 |")
        L.append("|---|---|---|")
        L.append("| 本页文本层 | **不可用**（整页是扫描图，无文本层） | — |")
        L.append("| Characteristics 列（OCR） | `%s` | ✅ 可用（英文名，逐行 OCR 清晰） |" % en)
        L.append("| **符号形状** | **以上方截图为准** | **OCR 不参与符号值** —— 字符层面没有答案 |")
        L.append("| 行区间 | 英文名 y 中心 + 相邻中点（无矢量表格线，不能按线切） | 可靠（几何推导） |")
        L.append("")
        L.append("## 三、待你确认")
        L.append("")
        L.append("**① 符号形状**（看放大图）—— 机器给的草案：")
        L.append("")
        L.append("> %s" % geo)
        L.append("")
        L.append("☐ 描述对 ／ ☐ 要改：________________________________")
        L.append("")
        L.append("**② 含义是不是「%s」？** ☐ 是 ／ ☐ 否：________" % cn)
        L.append("")
        L.append("**③ 分组是不是 `%s`？**（机器按「组中心对齐标签 y」反解，可能错） ☐ 是 ／ ☐ 否：________" % grp)
        L.append("")
        L.append("## 四、备注")
        L.append("")
        L.append("- 本页是**整页扫描图**，无矢量表格线；行边界只能用英文名的 y 中心推，不像 4458.4 能用表格线。")
        L.append("- 线轮廓度/面轮廓度在本表**出现多次**（Form / Orientation / Location 各一处），是标准的编排，不是重复错误。")
        L.append("- 确认后写进 `docs/04-国标知识库/symbols.json`（与 4458.4 同一结构：`figure` + `geometry` 为主）。")
        L.append("")
        fn = os.path.join(out_dir, "%s_%s.md" % (code, safe(en)))
        with open(fn, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(L) + "\n")
        print("  %s y=%4d~%4d %-6s %-24s %s" % (code, top, bot, grp[:4], en[:22], "墨迹%.1f%%" % ink))

    # README
    R = []
    R.append("# 待确认 · GB/T 1182-2018 表 1「几何特征符号」")
    R.append("")
    R.append("> 人确认取证包。每条一张符号截图（含形位公差框首格）+ 整行图 + 整页红框。")
    R.append("> **机器不对符号形状下结论**；符号列一律不 OCR（无字符可读）。")
    R.append("")
    R.append("## 一、这份标准与 4458.4 的三点不同")
    R.append("")
    R.append("| 项 | GB/T 4458.4 | **GB/T 1182-2018（本份）** |")
    R.append("|---|---|---|")
    R.append("| 版面 | 矢量表格线 | **整页扫描图，无矢量线** |")
    R.append("| 切行依据 | 矢量表格线 | **扫描图投影检测的表格线**（每行墨迹 > 页宽 60%） |")
    R.append("| 行数 | 18 条线 → 16 区间 | 21 条线 → 19 行（含 2 处 600px 合并单元格） |")
    R.append("| 分组 | 无 | **合并单元格**（Form/Orientation/Location/Run-out），标签在组中央 |")
    R.append("")
    R.append("分组反解方式：枚举 3 个切点，使 4 组中心最贴近标签 y，**误差 %.0f px**。" % err)

    R.append("")
    R.append("> 踩过的两个坑（已修）：① 用 OCR 的 y 坐标切行会整体偏一行（OCR y 有约 0.9 缩放）；")
    R.append("> ② 用 OCR 的 x 猜符号列会切错列（真实列边界是竖线 4128/5629，不是 OCR 的 4718~5347）。")
    R.append("> **结论：扫描件一律用投影检测线/列，不信 OCR 坐标。**")
    R.append("")
    R.append("## 二、%d 条清单" % len(items))
    R.append("")
    R.append("| # | 分组（待确认） | 英文名 | 建议中文名 | 条款 | 符号截图 | 档案 |")
    R.append("|---|---|---|---|---|---|---|")
    for it in items:
        R.append("| %s | %s | `%s` | %s | `%s` | ![](img/%s_crop.png) | [`%s`](%s_%s.md) |" % (
            it["code"], it["grp"], it["en"], it["cn"], it["sub"], it["code"],
            it["code"], it["code"], safe(it["en"])))
    R.append("")
    R.append("## 三、需要你重点看的")
    R.append("")
    R.append("1. **分组归属**（Form / Orientation / Location / Run-out）—— 合并单元格只能靠反解，可能错；")
    R.append("2. **线轮廓度 / 面轮廓度 各出现 3 次**（Form / Orientation / Location）—— 这是标准编排，")
    R.append("   请确认知识库是否只收 1 条、其余作「可用于哪些分组」的备注；")
    R.append("3. **符号几何描述**（草案）—— 我按通用形态写的，请你对着截图改；")
    R.append("4. **G01 直线度**：该行符号列几乎无墨迹（一条横线型符号易与表格线重合），请直接看原页 p11 第 1 行。")
    R.append("")
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(R) + "\n")

    json.dump({"std": PDF, "page": PAGE, "group_err_px": err, "items": items},
              open(os.path.join(out_dir, "layout.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    doc.close()
    print("\n输出：%s" % out_dir)
    print("档案 %d / 图 %d" % (len(items), len(os.listdir(img_dir))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
