# -*- coding: utf-8 -*-
"""标题栏属性读取 · 图样代号配对 · 材料-工艺一致性检查（M11）。

补的是 dxf_diff 跳过「图框层」留下的缺口：标题栏里的**材料 / 图样代号 / 比例**
是结构化属性（ATTRIB），零噪声，且能力远超 OCR。

## 实测依据（2026-11-26，`CAD图纸集_T01-T05.dxf`）

标题栏块定义含 **14 个 ATTDEF**，9 个图框的属性都有值（7/14 非空）：

| 图框 | 图样代号 | 图样名称 | 产品名称或材料标记 |
|---|---|---|---|
| (420,7) / (420,-321) | T01 | 矩形花键套 | 45 / 45 |
| (798,7) / (801,-228) | T02 | 端盖 | HT150 / HT150 |
| (1358,-49) | T03 | 传动箱 | HT150（**仅一版**） |
| (1920,-117) / (1926,-452) | T04 | 顶尖 | **45 / PLA** |
| (2509,-135) / (2509,-474) | T05 | 轴承盖 | HT200 / HT200 |

→ **用「图样代号」配对**，比文本相似度猜可靠得多。
→ **T04-5 直接暴露**：一版材料 `45`（碳钢，可渗碳淬火），另一版 `PLA`（塑料），
   而技术要求写"顶尖头部渗碳淬火，硬度为40~45HRC" —— 塑料不可能渗碳淬火。

## 三条设计原则

1. **规则表驱动**：材料分类与工艺词在表里，换企业标准只改表不改逻辑。
2. **只在明确矛盾时报**：材料未知 / 无工艺描述 → 一律不报（误报会消耗信任）。
3. **不判定谁对谁错**：只报"A 版材料 45、B 版 PLA，与'渗碳淬火'不相容"。

## 局限（必须知道）

- 只查"材料学上不可能"的组合，不查"是否最优/是否符合企业工艺规程"。
- 技术要求文本需调用方传入（本模块不解析 MTEXT，避免与 vlm_parse 职责重叠）。
"""

import re

# ---------------- 材料分类表（可按企业标准替换，改表不改逻辑） ----------------

# 精确牌号 → 类别
MATERIAL_TABLE = {
    "45": "carbon_steel", "45#": "carbon_steel",
    "20": "carbon_steel", "35": "carbon_steel", "50": "carbon_steel",
    "Q235": "carbon_steel", "Q345": "carbon_steel",
    "40Cr": "alloy_steel", "20Cr": "alloy_steel", "35CrMo": "alloy_steel",
    "42CrMo": "alloy_steel", "GCr15": "alloy_steel", "38CrMoAl": "alloy_steel",
    "1Cr18Ni9Ti": "stainless", "304": "stainless", "316": "stainless",
}

# 前缀/正则规则（顺序敏感：先具体后宽泛）
MATERIAL_PATTERNS = [
    (r"^HT\s*\d+", "cast_iron"),          # HT150 / HT200 灰铸铁
    (r"^QT\s*\d+", "ductile_iron"),       # QT450-10 球墨铸铁
    (r"^(PLA|ABS|PP|PE|PC|PA6|PA66|POM|PMMA|PVC|PET|PBT|PS)\b", "plastic"),
    (r"^(塑料|聚|尼龙|橡胶)", "plastic"),
    (r"^\d{2}#?$", "carbon_steel"),       # 45 / 45# / 20 等两位数碳钢牌号
    (r"^\d{2}Cr", "alloy_steel"),
]

MATERIAL_CLASS_CN = {
    "carbon_steel": "碳素钢", "alloy_steel": "合金钢", "stainless": "不锈钢",
    "cast_iron": "灰铸铁", "ductile_iron": "球墨铸铁", "plastic": "塑料",
    "unknown": "未知",
}

# ---------------- 工艺词表 ----------------

PROCESS_WORDS = {
    "carburize": ["渗碳"],
    "quench": ["淬火", "HRC"],
    "temper": ["调质", "调制", "回火", "HBW"],
    "normalize": ["正火"],
    "anneal": ["退火", "时效"],
    "injection": ["注塑", "塑料制件", "脱模斜度", "注塑成型"],
}

PROCESS_CN = {
    "carburize": "渗碳", "quench": "淬火", "temper": "调质/回火",
    "normalize": "正火", "anneal": "退火/时效", "injection": "注塑（塑料工艺）",
}

# ---------------- 不相容规则（材料类 → 不可接受的工艺） ----------------

IMPOSSIBLE_PROCESS = {
    # 塑料做金属热处理：材料学上不可能
    "plastic": {"carburize", "quench", "temper", "normalize"},
    # 铸铁含碳量极高，渗碳无意义且不适用
    "cast_iron": {"carburize"},
    "ductile_iron": {"carburize"},
}

# 金属材料出现塑料工艺 → 冲突
METAL_CLASSES = {"carbon_steel", "alloy_steel", "stainless", "cast_iron", "ductile_iron"}


def classify_material(text):
    """材料牌号 → 类别。无法判断返回 'unknown'（**不猜**）。"""
    t = " ".join((text or "").split()).strip()
    if not t:
        return "unknown"
    key = t.replace(" ", "")
    if key in MATERIAL_TABLE:
        return MATERIAL_TABLE[key]
    up = t.upper().replace(" ", "")
    if up in MATERIAL_TABLE:
        return MATERIAL_TABLE[up]
    for pat, cls in MATERIAL_PATTERNS:
        if re.match(pat, t, flags=re.IGNORECASE):
            return cls
    return "unknown"


def extract_processes(text):
    """从技术要求文本里提取提到的工艺类型（返回 set）。"""
    t = text or ""
    found = set()
    for proc, words in PROCESS_WORDS.items():
        if any(w in t for w in words):
            found.add(proc)
    return found


def check_material_process(material, tech_text):
    """检查「材料」与「技术要求里的工艺」是否矛盾。

    返回 [{"severity", "material", "material_class", "process", "reason"}]
    只在**明确矛盾**时返回；材料未知/无工艺词 → 返回 []（不猜）。
    """
    cls = classify_material(material)
    if cls == "unknown":
        return []
    procs = extract_processes(tech_text)
    if not procs:
        return []

    out = []
    mcn = MATERIAL_CLASS_CN.get(cls, cls)

    # 规则 1：该材料类别不允许的工艺
    banned = IMPOSSIBLE_PROCESS.get(cls, set())
    for p in sorted(procs & banned):
        out.append({
            "severity": "high",
            "material": material,
            "material_class": cls,
            "process": p,
            "reason": "材料 `%s`（%s）与技术要求中的「%s」不相容：%s"
                      % (material, mcn, PROCESS_CN.get(p, p),
                         "塑料不能做金属热处理" if cls == "plastic"
                         else "该材料不适用此工艺"),
        })

    # 规则 2：金属材料出现塑料工艺
    if cls in METAL_CLASSES and "injection" in procs:
        out.append({
            "severity": "high",
            "material": material,
            "material_class": cls,
            "process": "injection",
            "reason": "材料 `%s`（%s，金属）但技术要求提到「注塑/塑料制件」——"
                      "塑料工艺与金属材料不相容" % (material, mcn),
        })
    return out


# ---------------- 读取 ATTRIB ----------------

def read_attrib_records(insert):
    """读 INSERT 上的块属性 → {tag: {"text": str, "handle": str}}（只保留非空值）。

    带 handle 是为了契约里的 provenance 能指回具体实体——
    "材料=45" 这句话必须能回答"从哪读的"（治 D⑧ 校验不区分证据来源）。
    """
    out = {}
    try:
        for a in insert.attribs:
            tag = a.dxf.get("tag", "")
            val = (a.dxf.get("text", "") or "").strip()
            if tag and val:
                out[tag] = {"text": val, "handle": a.dxf.get("handle", "") or ""}
    except Exception:
        pass
    return out


def read_attribs(insert):
    """读 INSERT 上的块属性 → {tag: text}（只保留非空值）。"""
    return {t: r["text"] for t, r in read_attrib_records(insert).items()}


def read_title_blocks(msp, layer=None, name_kw=None):
    """读模型空间里所有标题栏 INSERT 的属性。

    图层名与关键字默认取自 `config/template.json`（换企业模板改 JSON 即可）。

    返回 [{"frame": 块名, "insert": (x, y), "attribs": {...}}]
    """
    import settings as _settings
    tpl = _settings.template()
    layer = layer or (tpl.get("frame") or {}).get("layer", "图框层")
    name_kw = name_kw or (tpl.get("title_block") or {}).get("keyword", "标题栏")
    out = []
    for e in msp:
        if e.dxftype() != "INSERT":
            continue
        if e.dxf.get("layer") != layer:
            continue
        name = e.dxf.get("name", "")
        if name_kw not in name:
            continue
        out.append({
            "frame": name,
            "insert": (round(e.dxf.insert.x, 1), round(e.dxf.insert.y, 1)),
            "attribs": read_attribs(e),
            "attrib_refs": {t: r["handle"] for t, r in read_attrib_records(e).items()},
            "handle": e.dxf.get("handle", "") or "",
        })
    out.sort(key=lambda b: (-b["insert"][1], b["insert"][0]))
    return out


def pair_by_drawing_no(blocks, no_field="图样代号", material_field="产品名称或材料标记"):
    """按「图样代号」把标题栏分组（同一代号的多个图框 = 同一零件的多版）。

    返回 [{"drawing_no", "name", "frames": [...], "materials": [...],
           "material_conflict": bool}]
    无代号的图框单独归入 drawing_no=""，**不硬塞进任何组**。
    """
    groups = {}
    for b in blocks:
        no = (b.get("attribs", {}) or {}).get(no_field, "") or ""
        groups.setdefault(no, []).append(b)

    out = []
    for no in sorted(groups):
        frames = groups[no]
        mats = [(f["attribs"].get(material_field, "") or "") for f in frames]
        uniq = []
        for m in mats:
            if m and m not in uniq:
                uniq.append(m)
        name = ""
        for f in frames:
            n = f["attribs"].get("图样名称", "")
            if n:
                name = n
                break
        out.append({
            "drawing_no": no,
            "name": name,
            "frames": frames,
            "materials": mats,
            "material_conflict": len(uniq) > 1,
        })
    return out


def diff_attribs(ok_attribs, ng_attribs, ignore=()):
    """比较两版标题栏属性，返回变化的字段列表。

    一方缺字段也算差异（缺失字段不能悄悄忽略）。
    """
    fields = sorted(set(ok_attribs) | set(ng_attribs))
    out = []
    for f in fields:
        if f in ignore:
            continue
        a = ok_attribs.get(f, "")
        b = ng_attribs.get(f, "")
        if a != b:
            out.append({"field": f, "ok": a, "ng": b})
    return out


# ---------------- 剖面线图案 × 材料类别（GB/T 4457 制图惯例） ----------------

# 金属材料常用单向斜线剖面；非金属常用交叉网格。
# 实测（2026-11-26 T05）：错误版把金属件（HT200）的主视图剖面画成 ANSI37（交叉网格），
# 正对应 T05-3「主视图剖切线选用错误，非金属材质表达样式」。
METAL_HATCH_PATTERNS = {"ANSI31", "ANSI32", "ANSI33", "ANSI34", "ANSI35", "LINE"}
NONMETAL_HATCH_PATTERNS = {"ANSI37", "ANSI38", "NET", "CROSS"}


def check_hatch_material(material, patterns):
    """检查剖面线图案与材料类别是否相符。

    patterns: 该图纸上出现的 HATCH pattern 名集合
    返回 [{"severity", "material", "pattern", "reason"}]
    **只报"金属用非金属样式"或反之**，其他图案（自定义/未登记）一律不报（不猜）。
    """
    cls = classify_material(material)
    if cls == "unknown" or not patterns:
        return []
    pats = {p.upper() for p in patterns if p}
    out = []
    mcn = MATERIAL_CLASS_CN.get(cls, cls)

    if cls in METAL_CLASSES:
        bad = pats & NONMETAL_HATCH_PATTERNS
        for p in sorted(bad):
            out.append({
                "severity": "medium",
                "material": material,
                "pattern": p,
                "reason": "材料 `%s`（%s，金属）但剖面线用了 `%s`（非金属材质的交叉网格样式）"
                          "——疑似材质剖面样式不符，需确认" % (material, mcn, p),
            })
    elif cls == "plastic":
        bad = pats & METAL_HATCH_PATTERNS
        for p in sorted(bad):
            out.append({
                "severity": "medium",
                "material": material,
                "pattern": p,
                "reason": "材料 `%s`（塑料）但剖面线用了 `%s`（金属材质样式）"
                          "——疑似材质剖面样式不符，需确认" % (material, p),
            })
    return out
