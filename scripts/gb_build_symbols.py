# -*- coding: utf-8 -*-
"""把「符号清点_待确认」里的逐条取证档案汇总成结果库 symbols.json。

数据来源纪律：
  - 本脚本**不产生任何新的语义判断**，只做档案 → JSON 的字段搬运 + 去样式。
  - cn_name / geometry / group / clause 全部来自档案原文（档案里的"待确认"字样一并保留到 notes）。
  - 符号形状一律靠 figure（截图），canonical/aliases 只是**程序辅助匹配**的近似字符。

三个域：
  dimension            GB/T 4458.4-2003 表 A.1（16 条，已有 → 不重写，只校验）
  geometric_tolerance  GB/T 1182-2018 表 1（19 条）
  surface_texture      GB/T 131-2006 图1~图6（5 条）
"""
import argparse
import json
import os
import re
import shutil

DOSSIER = r"D:/work/projects/国标/符号清点_待确认"
LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"

DIR_1182 = "GB_T_1182-2018_产品几何技术规范（GPS）_几何公差"
DIR_131 = "GB_T_131-2006_表面结构"

# 1182 的 19 行 → 唯一符号（同一符号在不同 Specification 组里重复出现，是标准本身的设计）
# key 用「符号 + 组」保证零丢弃；same_shape_as 指回同一形状的主条目。
GT_META = {
    "G01": dict(key="gt_straightness",            char="⏤", aliases=["—", "－"], group_id="form"),
    "G02": dict(key="gt_flatness",                char="⏥", aliases=["▱"], group_id="form"),
    "G03": dict(key="gt_roundness",               char="○", aliases=["◯"], group_id="form"),
    "G04": dict(key="gt_cylindricity",            char="⌭", aliases=[], group_id="form"),
    "G05": dict(key="gt_profile_line_form",       char="⌒", aliases=[], group_id="form"),
    "G06": dict(key="gt_profile_surface_form",    char="⌓", aliases=[], group_id="form"),
    "G07": dict(key="gt_parallelism",             char="∥", aliases=["//"], group_id="orientation"),
    "G08": dict(key="gt_perpendicularity",        char="⊥", aliases=[], group_id="orientation"),
    "G09": dict(key="gt_angularity",              char="∠", aliases=[], group_id="orientation"),
    "G10": dict(key="gt_profile_line_orientation", char="⌒", aliases=[], group_id="orientation",
                same_shape_as="gt_profile_line_form"),
    "G11": dict(key="gt_profile_surface_orientation", char="⌓", aliases=[], group_id="orientation",
                same_shape_as="gt_profile_surface_form"),
    "G12": dict(key="gt_position",                char="⌖", aliases=["⊕"], group_id="location",
                ambiguity="位置度是 ⌖ —— 十字的两个端点**穿出圆周**。"
                          "⊕（十字不穿出）是易混写法，扫描件上十字出圈与否常看不清，"
                          "此时看形位框第二格是否带 ∅ 直径符号（位置度的强特征）。"),
    "G13": dict(key="gt_concentricity",           char="◎", aliases=["⊙"], group_id="location"),
    "G14": dict(key="gt_coaxiality",              char="◎", aliases=[], group_id="location",
                ambiguity="与同心度同形（都是两个同心圆 ◎），标准表1 里两者符号相同。"
                          "靠「标注对象」区分：中心点 → 同心度；中心线（轴线）→ 同轴度。"
                          "图上无法从字形分辨，只能看它对着的是点还是轴线。"),
    "G15": dict(key="gt_symmetry",                char="⌯", aliases=[], group_id="location"),
    "G16": dict(key="gt_profile_line_location",   char="⌒", aliases=[], group_id="location",
                same_shape_as="gt_profile_line_form"),
    "G17": dict(key="gt_profile_surface_location", char="⌓", aliases=[], group_id="location",
                same_shape_as="gt_profile_surface_form"),
    "G18": dict(key="gt_circular_runout",         char="↗", aliases=[], group_id="runout"),
    "G19": dict(key="gt_total_runout",            char="⌰", aliases=[], group_id="runout"),
}

# 档案里机器草案的几何描述有误 → 按用户核对的标准表1 原图覆盖（2026-12-13）
GEO_OVERRIDE = {
    "G12": "圆 + 十字，十字的两个端点穿出圆周（⌖）；⊕ 是不穿出的易混写法",
    "G14": "两个同心圆（◎），与同心度同形",
}

GROUP_CN = {
    "form": "形状公差（Form）",
    "orientation": "方向公差（Orientation）",
    "location": "位置公差（Location）",
    "runout": "跳动公差（Run-out）",
}

# 1182 的 binds：几何公差符号一律**只占形位框第一格**，不直接绑数值（数值在第二格）
# 只有位置度/同轴度等在实际图纸中带 ∅ 前缀（∅0.2），故 binds 标 frame + optional_dia
GT_BINDS = {
    "form": "frame_cell1",
    "orientation": "frame_cell1",
    "location": "frame_cell1",
    "runout": "frame_cell1",
}

# 131 的 5 条（表面结构），图号 → key/字符
ST_META = {
    "图1": dict(key="st_basic", char="⌵", aliases=["∨", "▽"]),
    "图2": dict(key="st_removed_material", char="⌵̲", aliases=["▽+短横"]),
    "图3": dict(key="st_no_removed_material", char="⌵̊", aliases=["∨+圆"]),
    "图4": dict(key="st_complete", char="⌵̲̲", aliases=["▽+长边横线"]),
    "图6": dict(key="st_supplement_positions", char=None, aliases=[]),
}

# 1182 的英文名自带括号（Concentricity(for centre points)），第三组要贪婪到最后一个右括号
RE_TITLE_GT = re.compile(r"^#\s*(G\d\d)\s*·\s*(.+?)（(.+)）\s*$")
# 131 的标题形如「Q05 · 补充要求的注写位置（a~e）（图6）」，图号固定是最后一个括号
RE_TITLE_ST = re.compile(r"^#\s*(Q\d\d)\s*·\s*(.+?)（(图\d+)）\s*$")


def _field(text, label):
    """从档案的「定位」表格里取一行值，去掉 markdown 加粗与反引号。"""
    m = re.search(r"^\|\s*" + re.escape(label) + r"\s*\|\s*(.+?)\s*\|\s*$", text, re.M)
    if not m:
        return None
    v = m.group(1).strip()
    v = v.replace("**", "")
    v = re.sub(r"`([^`]*)`", r"\1", v)
    v = re.sub(r"（机器反解，待确认）|（待确认）", "", v)
    return v.strip()


def _draft_geometry(text, anchor="**① 符号形状**"):
    """档案里「机器给的草案」那一段引言（> 开头）。"""
    i = text.find(anchor)
    if i < 0:
        return None
    seg = text[i:]
    for line in seg.splitlines()[1:]:
        s = line.strip()
        if s.startswith(">"):
            return s.lstrip("> ").strip()
        if s.startswith("**②") or s.startswith("☐"):
            break
    return None


def _declared_geometry(text):
    """131 这类档案把几何描述写在「## 二、几何描述」下。"""
    i = text.find("## 二、几何描述")
    if i < 0:
        return None
    for line in text[i:].splitlines()[1:]:
        s = line.strip()
        if s.startswith(">"):
            return s.lstrip("> ").strip()
    return None


def build_1182():
    d = os.path.join(DOSSIER, DIR_1182)
    out = {}
    for fn in sorted(os.listdir(d)):
        if not re.match(r"^G\d\d_.*\.md$", fn):
            continue
        code = fn[:3]
        text = open(os.path.join(d, fn), encoding="utf-8").read()
        m = RE_TITLE_GT.match(text.splitlines()[0])
        if not m:
            raise SystemExit("标题解析失败: " + fn)
        cn, en = m.group(2).strip(), m.group(3).strip()
        meta = GT_META[code]
        gid = meta["group_id"]
        page = _field(text, "页")
        page_no = int(re.sub(r"\D", "", page)) if page else None
        crop = os.path.join(d, "img", code + "_crop.png")
        fig_name = f"GT{code[1:]}_{cn}.png"
        if os.path.exists(crop):
            shutil.copy2(crop, os.path.join(LIB, "figures", fig_name))
        entry = {
            "domain": "geometric_tolerance",
            "cn_name": cn,
            "en_name": en,
            "has_char": bool(meta["char"]),
            "canonical": meta["char"],
            "aliases": meta["aliases"],
            "never": [],
            "binds": GT_BINDS[gid],
            "group": gid,
            "group_cn": GROUP_CN[gid],
            "geometry": GEO_OVERRIDE.get(code) or _draft_geometry(text) or "",
            "figure": "figures/" + fig_name,
            "source": {
                "std": "GB/T 1182-2018",
                "table": _field(text, "表"),
                "row": _field(text, "行序"),
                "page": page_no,
                "clause": _field(text, "条款（Subclause）"),
            },
            "evidence": os.path.join(d, fn).replace("\\", "/"),
            "confirmed": False,
        }
        if meta.get("same_shape_as"):
            entry["same_shape_as"] = meta["same_shape_as"]
            entry["same_shape_note"] = "形状与主条目相同，仅所属 Specification 组不同（标准本身在三组里各列一次）"
        if meta.get("ambiguity"):
            entry["ambiguity"] = meta["ambiguity"]
        # 轮廓度 4 条的条款号呈 17.6/17.8/17.7/17.9 交错，与「线/面」不对应，判为机器匹配错位
        if code in ("G05", "G06", "G16", "G17"):
            entry["clause_note"] = ("机器按扫描件行序匹配条款号，四行呈 17.6/17.8/17.7/17.9 交错，"
                                    "与「线轮廓度/面轮廓度」不对应，条款号**待人工核对**；"
                                    "符号形状与分组不受影响。")
        out[meta["key"]] = entry
    return out


def build_131():
    d = os.path.join(DOSSIER, DIR_131)
    out = {}
    for fn in sorted(os.listdir(d)):
        if not re.match(r"^Q\d\d_.*\.md$", fn):
            continue
        text = open(os.path.join(d, fn), encoding="utf-8").read()
        m = RE_TITLE_ST.match(text.splitlines()[0])
        if not m:
            raise SystemExit("标题解析失败: " + fn)
        cn, fig = m.group(2).strip(), m.group(3).strip()
        meta = ST_META.get(fig)
        if meta is None:
            raise SystemExit("未知图号 %s (%s)" % (fig, fn))
        page = _field(text, "页")
        page_no = int(re.sub(r"\D", "", page)) if page else None
        # 131 不裁图（符号小且与文字混排），直接用整页红框图
        src = os.path.join(d, "img", fn[:3] + "_page.png")
        fig_name = f"ST{fn[1:3]}_{cn}.png"
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(LIB, "figures", fig_name))
        out[meta["key"]] = {
            "domain": "surface_texture",
            "cn_name": cn,
            "figure_no": fig,
            "has_char": bool(meta["char"]),
            "canonical": meta["char"],
            "aliases": meta["aliases"],
            "never": [],
            "binds": "right" if fig in ("图1", "图2", "图3", "图4") else "positions_a2e",
            "group": "surface_texture",
            "group_cn": "表面结构（表面粗糙度）",
            "geometry": _declared_geometry(text) or "",
            "figure": "figures/" + fig_name,
            "figure_note": "整页红框（131 符号与文字混排，裁切易切错）",
            "source": {
                "std": "GB/T 131-2006",
                "table": fig,
                "row": None,
                "page": page_no,
                "clause": _field(text, "条款"),
            },
            "evidence": os.path.join(d, fn).replace("\\", "/"),
            "confirmed": False,
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只校验不写")
    args = ap.parse_args()

    path = os.path.join(LIB, "symbols.json")
    data = json.load(open(path, encoding="utf-8"))

    gt = build_1182()
    st = build_131()
    print("1182 抽出 %d 条，131 抽出 %d 条" % (len(gt), len(st)))
    assert len(gt) == 19, "1182 应为 19 条"
    assert len(st) == 5, "131 应为 5 条"

    # 4458.4 的 16 条补 domain 字段（保持原内容不动）
    for k, v in data["symbols"].items():
        v.setdefault("domain", "dimension")
        v.setdefault("group", "dimension")
        v.setdefault("group_cn", "尺寸注法")

    merged = dict(data["symbols"])
    merged.update(gt)
    merged.update(st)
    data["symbols"] = merged
    data["schema"] = "Symbols/3"
    data["scope"] = (
        "3 个域 / 40 条：尺寸注法 16（GB/T 4458.4 表A.1）"
        "+ 几何公差 19（GB/T 1182-2018 表1，含同一符号在 3 个 Specification 组的 4 次重复列出）"
        "+ 表面结构 5（GB/T 131-2006 图1~图6）"
    )
    data["domain_index"] = {
        "dimension": len([1 for v in merged.values() if v.get("domain") == "dimension"]),
        "geometric_tolerance": len(gt),
        "surface_texture": len(st),
    }
    data["unconfirmed"] = sum(1 for v in merged.values() if not v.get("confirmed"))

    if args.check:
        print(json.dumps(data["domain_index"], ensure_ascii=False))
        return
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("写入", path, "共", len(merged), "条")


if __name__ == "__main__":
    main()
