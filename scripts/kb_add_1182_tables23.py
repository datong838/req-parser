# -*- coding: utf-8 -*-
"""补 1182-2018 表2 / 表3 的条目（清点档案只做了表1）。

## 依据（全部来自原文，不编）

`国标/解析文本/GB_T 1182-2018 ...txt`：
  p13  表2（续）  被测要素标识符 / 辅助要素标识符 / 理论正确尺寸
  p13  表3       实体状态（最大实体 M / 最小实体 L / 可逆要求 R，GB/T 16671）
  p14  表3（续）  状态规范元素 / 基准相关符号 / 尺寸公差相关符号（GB/T 17851、ISO 14405-1）

## 为什么要补

客户图上 42 条形位框，`⊕0.8 A B(M) C(M)` 这种写法里：
  · `(M)` = 最大实体要求，在表3
  · `A`/`B`/`C` = 基准要素标识，在表3「基准相关符号」
  · `⊕` = 位置度，表1 已有

清点档案只做了表1 的 19 个形位公差种类，**表2/表3 一条没做**。
所以链路认识 `⊕` 却不认识 `(M)` 和基准 —— 「看懂」断在这里。

## 纪律

· 原文没写清楚的，`canonical` 留 null、`has_char=false`，不猜字符
· 每条带 `quote`（原文摘录）与 `page`，可回查
· `confirmed: false` —— 未经用户确认，不当真值用
· `pending_inventory: true` —— 清点档案里还没有对应 md，标注出来待补

用法：python scripts/kb_add_1182_tables23.py [--dry]
"""
import argparse
import io
import json
import os

ROOT = r"D:/work/projects/req-parser"
KB = os.path.join(ROOT, "docs", "04-国标知识库", "symbols.json")
STD = "GB/T 1182-2018"
BASE_SRC = {
    "std": STD,
    "table": None,
    "row": None,
    "page": None,
    "clause": None,
}

# (id, cn_name, en_name, canonical, aliases, table, page, clause, group, quote, note)
NEW = [
    # ---------- 表2（续）p13：被测要素标识符 ----------
    ("el_uf", "联合要素", "United feature", "UF", [], "表 2（续）", 13, "3.9 和 8.4.2",
     "element_id", "被测要素标识符 / 联合要素 UF", "写在公差框格内，表示多个要素作为一个要素处理"),
    ("el_ld", "小径", "Minor diameter", "LD", [], "表 2（续）", 13, "8.4.2",
     "element_id", "被测要素标识符 / 小径 LD", "螺纹被测要素用，指小径"),
    ("el_md", "大径", "Major diameter", "MD", [], "表 2（续）", 13, "8.4.2",
     "element_id", "被测要素标识符 / 大径 MD", "螺纹被测要素用，指大径"),
    ("el_pd", "中径/节径", "Pitch diameter", "PD", [], "表 2（续）", 13, "8.4.2",
     "element_id", "被测要素标识符 / 中径/节径 PD", "螺纹被测要素用，指中径"),
    ("el_allaround", "全周（轮廓）", "All around", None, [], "表 2（续）", 13, "9.1.2",
     "element_id", "全周（轮廓）", "图形符号（圆圈套在指引线拐角），无字符；表示公差适用于整圈轮廓"),
    ("el_allsurface", "全表面（轮廓）", "All over", None, [], "表 2（续）", 13, "9.1.2",
     "element_id", "全表面（轮廓）", "图形符号（圆圈），表示公差适用于全部表面"),
    ("el_frame", "公差框格", "Tolerance frame", None, [], "表 2（续）", 13, "第 6 章",
     "element_id", "公差框格", "矩形分格框，至少两格：首格符号、次格公差值，其后为基准"),
    ("el_nodatum", "无基准的几何规范标注", "Without datum", None, [], "表 2（续）", 13, "第 6 章",
     "element_id", "无基准的几何规范标注", "公差框格后不接基准字母"),
    ("el_withdatum", "有基准的几何规范标注", "With datum", None, [], "表 2（续）", 13,
     "第 6 章 和 GB/T 17851", "element_id", "有基准的几何规范标注",
     "公差框格后接基准字母（可多个，可带圈 M/L）"),
    ("el_acs", "任意横截面", "Any cross-section", "ACS", [], "表 2（续）", 13, "8.4.2",
     "element_id", "辅助要素标识符 / 任意横截面 ACS", "表示公差适用于任意横截面"),
    ("el_ib", "相交平面框格", "Intersection plane", "IB", [], "表 2（续）", 13, "第 13 章",
     "element_id", "辅助要素标识符 / 相交平面框格 IB", "与组合平面框格配合使用"),
    ("el_dirplane", "定向平面框格", "Orientation plane", None, [], "表 2（续）", 13, "第 14 章",
     "element_id", "定向平面框格", "图形符号/框格，定义公差带的定向平面"),
    ("el_direlement", "方向要素框格", "Direction feature", None, [], "表 2（续）", 13, "第 15 章",
     "element_id", "方向要素框格", "图形符号/框格，定义方向要素"),
    ("el_compplane", "组合平面框格", "Collection plane", None, [], "表 2（续）", 13,
     "9.1.2 和第 16 章", "element_id", "组合平面框格", "图形符号/框格，定义组合平面"),
    ("el_ted", "理论正确尺寸", "Theoretically exact dimension (TED)", "TED", [],
     "表 2（续）", 13, "第 10 章", "element_id", "理论正确尺寸符号 / 理论正确尺寸（TED）",
     "图上写法是把数值放进方框（如 `[50]`）；框内数值为理论正确尺寸，不注公差"),

    # ---------- 表3 p13：实体状态 ----------
    ("mod_mmc", "最大实体要求", "Maximum material requirement (MMR)", "Ⓜ", ["(M)", "M"],
     "表 3", 13, "GB/T 16671-201X", "modifier",
     "实体状态 / 最大实体要求 M（引用 GB/T 16671-201X）",
     "圈字母 M。写在公差值后或基准字母后，表示该处按最大实体边界解释"),
    ("mod_lmc", "最小实体要求", "Least material requirement (LMR)", "Ⓛ", ["(L)", "L"],
     "表 3", 13, "GB/T 16671-201X", "modifier",
     "实体状态 / 最小实体要求 L（引用 GB/T 16671-201X）",
     "圈字母 L。与 M 相反，按最小实体边界解释"),
    ("mod_rfs", "可逆要求", "Reciprocity requirement", "Ⓡ", ["(R)", "R"],
     "表 3", 13, "GB/T 16671-201X", "modifier",
     "实体状态 / 可逆要求 R（引用 GB/T 16671-201X）",
     "圈字母 R。注意 Ⓡ 在 Unicode 里与注册商标同码位，读图时按上下文判断"),

    # ---------- 表3（续）p14 ----------
    ("el_free_state", "自由状态（非刚性零件）", "Free state", None, [], "表 3（续）", 14,
     "ISO 10579:2010", "modifier",
     "状态规范元素 / 自由状态（非刚性零件）",
     "图形符号，用于非刚性零件在自由状态下的规范"),
    ("ref_datum_feature", "基准要素标识", "Datum feature identifier", None, ["A", "B", "C", "D"],
     "表 3（续）", 14, "GB/T 17851", "reference",
     "基准相关符号 / 基准要素标识（引用 GB/T 17851）",
     "大写字母外接方框、由指引线连到基准要素。**单个大写字母是基准记号，不是尺寸**；"
     "与倒角 C、半径 R 撞形时看有没有方框"),
    ("ref_datum_target", "基准目标标识", "Datum target", None, [], "表 3（续）", 14,
     "GB/T 17851", "reference",
     "基准相关符号 / 基准目标标识（引用 GB/T 17851）",
     "图形符号，用于指定基准目标点/线/面"),
    ("ref_cf", "接触要素", "Contacting feature", "CF", [], "表 3（续）", 14, "GB/T 17851",
     "reference", "基准相关符号 / 接触要素 CF", "表示以接触方式建立的基准要素"),
    ("ref_orientation_only", "仅方向", "Orientation only", None, [], "表 3（续）", 14,
     "GB/T 17851", "reference",
     "基准相关符号 / 仅方向", "图形符号，表示基准只约束方向、不约束位置"),
    ("mod_envelope", "包容要求", "Envelope requirement", None, [], "表 3（续）", 14,
     "ISO 14405-1", "modifier",
     "尺寸公差相关符号 / 包容要求（ISO 14405-1）",
     "图形符号（圈 E），尺寸公差与几何公差相互约束"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    d = json.load(io.open(KB, encoding="utf-8"))
    syms = d.setdefault("symbols", {})
    added = skipped = 0
    for (sid, cn, en, canon, aliases, table, page, clause, group,
         quote, note) in NEW:
        if sid in syms:
            skipped += 1
            continue
        src = dict(BASE_SRC)
        src.update({"table": table, "page": page, "clause": clause})
        syms[sid] = {
            "domain": "geometric_tolerance",
            "cn_name": cn,
            "en_name": en,
            "has_char": canon is not None,
            "canonical": canon,
            "aliases": aliases,
            "never": [],
            "binds": "frame_cell" if group in ("modifier", "reference", "element_id") else None,
            "group": group,
            "group_cn": {"element_id": "标识符（表2）",
                         "modifier": "修饰符（表3 实体状态）",
                         "reference": "基准相关（表3 基准符号）"}.get(group, group),
            "geometry": None,
            "figure": None,
            "source": src,
            "evidence": None,
            "quote": quote,
            "note": note,
            "confirmed": False,
            "pending_inventory": True,
            "added_at": "2026-12-14",
            "added_why": "清点档案只做了表1（19 个形位公差种类），表2/表3 未做；"
                         "客户图 42 条形位框需要 (M) 与基准字母的语义",
        }
        added += 1

    print("新增 %d 条，跳过（已存在）%d 条，当前总数 %d" % (added, skipped, len(syms)))
    # 更新 scope 说明
    d["scope"] = (str(d.get("scope") or "").split("；2026-12-14 补")[0] +
                  "；2026-12-14 补 1182 表2/表3 共 %d 条（标识符/实体状态/基准相关），"
                  "confirmed=false + pending_inventory=true，待用户复核与清点建档" % added)
    d.setdefault("patch_log", []).append({
        "at": "2026-12-14",
        "what": "补 GB/T 1182-2018 表2（续）p13 / 表3 p13-14",
        "n": added,
        "reason": "清点只做了表1；42 条形位框的 (M) 与基准无法解释",
        "status": "待复核（confirmed=false）",
    })
    if a.dry:
        print("[dry] 未写")
        return 0
    json.dump(d, io.open(KB, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("已写入 %s" % KB)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
