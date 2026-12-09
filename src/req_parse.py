# -*- coding: utf-8 -*-
"""req_parse.py —— req-parse/0.1 文档投影器与校验器（RP-03 / 2026-12-07）。

为什么要这一层
--------------
契约（`out/**/contract.json`）现在回答"这张图读到了什么、标题栏是什么"，
但**外发语义契约 `req-parse/0.1`** 要的是另一种东西：一份文档级的
`items[]`（一条 = 一个字段）、11 键 `trace`、以及**接不住的措辞**放
`unmapped_phrases`。两者之间的差异（单位/状态/标识/粒度/未知项处置）
逐条登记在 `docs/03-契约/共享语义/字段映射表_v0.2.md`。缺这一层，
"能解析"就只能停在本仓 JSON，交付时要么手工拼、要么字段名现场造。

纪律（每条都对应映射表里的硬条款）
----------------------------------
1. **只投登记字段**：`items[].path` 只能取 `FIELD_PATHS`（来源：
   `docs/03-契约/共享语义/字段清单与MUST_TRACE投影_2026-12-01.md`）。
   清单外一律不造字段名 —— 宁可进 `unmapped_phrases`（A 区只暴露，不判定）。
2. **状态单向降级**：本仓 `confirmed/inferred/conflict/unknown`
   → 语义契约 `extracted/need_confirm/conflict/missing`；
   外发产物里**永不出现 `confirmed`/`CONFIRMED` 字面**（映射表 §六 红线）。
3. **裸坐标不进 `geometry.position`**：`X = 2465.37` 是模型坐标系绝对值，
   B 区明令按 INVALID_FRAME 拒收；本层既不填、也不自行换算成
   `top/offset`（几何推断 = 越权，换算责任在 KB 侧）。
   坐标因此**不进 `unmapped_phrases`**——它不是"需求措辞"，是读数位置。
4. **trace 无回指不造值**：11 键缺项一律 `null`（schema 允许 null）；
   同一字段出现多个不同值时不选边（多值 = 多个特征各自的读数，
   本层没有特征归属权），交给收件侧按 items 回指。
5. **不判冲突、不做归属**：同一 path 多个值不是 conflict；
   conflict 只来自上游票型（CONFLICT）。

输入/输出
---------
输入：一份 contract（或合并后的件级契约）dict；输出：req-parse/0.1 dict。
自测：`python tests/unit/test_req_parse.py`
命令行：`python scripts/project_req_parse.py --contract <path> --doc-id ... --tenant ...`
"""
import datetime
import json
import os
import re

import dim_text

SCHEMA = "req-parse/0.1"
SCHEMA_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "docs", "03-契约", "共享语义", "req-parse.0.1.schema.json")

# items[].path 的合法取值（字段清单 §二~§七；⛓ = MUST_TRACE 投影成员）
FIELD_PATHS = frozenset({
    # 几何与特征
    "feature.kind", "profile.shape", "profile.diameter", "profile.depth",
    "profile.through", "profile.through_mode", "profile.depth_mode",
    "pattern.kind", "pattern.count", "pattern.pcd", "geometry.position",
    # 螺纹
    "thread.gender", "thread.spec", "thread.pitch",
    # 材料与热处理
    "material.grade", "material.heat_treatment", "material.hardness",
    # 公差与表面
    "tolerance.grade", "tolerance.geo[]", "surface.roughness",
    # 工艺与数量
    "process.finish", "process.remark", "quantity.total",
    # 交付与文档
    "deliverable.format", "deliverable.drawing_req",
})

# schema 的 trace.required（11 键，逐字对齐 B 区 requirement_trace.MUST_TRACE）
TRACE_KEYS = (
    "profile.through", "profile.through_mode", "profile.depth_mode",
    "thread.gender", "thread.spec",
    "pattern.kind", "pattern.count", "pattern.pcd",
    "profile.diameter", "profile.depth", "units",
)

# 票型 → 语义契约四态（与 feature_extract/spec_evidence 的 _MAP 同一张表）
ITEM_STATUS_MAP = {
    "AUTO_PASS": "extracted",
    "ACCEPT": "extracted",
    "SINGLE": "need_confirm",
    "LOW_CONF": "need_confirm",
    "SYMBOL_SUSPECT": "need_confirm",
    "ASYM_TOLERANCE": "need_confirm",
    "CONFLICT": "conflict",
    "NO_EVIDENCE": "missing",
}
# OCR_NOISE = 形态不可信碎片（契约里记录但不占人工），外发时不投
SKIP_STATUS = frozenset({"OCR_NOISE"})

# 本仓字段投影状态 → 语义契约状态（字段级，见 field_projection.py）
FIELD_STATUS_MAP = {
    "confirmed": "extracted",
    "inferred": "need_confirm",
    "conflict": "conflict",
    "unknown": "missing",
}

# ---------------- 形态规则（只认能凭形态定死的少量字段） ----------------
_DIA = re.compile(r"[φΦ∅Ø]|%%c", re.I)
# 直径数值取**符号后面的**那个数：`6-Φ8.5` 的 6 是件数（GB 写法 N-值），不是直径
_DIA_NUM = re.compile(r"[φΦ∅Ø]\s*(\d+(?:\.\d+)?)")
_DEPTH = re.compile(r"(?:深|深度)\s*[:：]?\s*(\d+(?:\.\d+)?)")
_THROUGH = re.compile(r"通孔|钻通|钻穿|贯穿")
_BLIND = re.compile(r"盲孔")
# 螺纹：M20 / M20×1.5 / M20-6H / G1/2 / Tr20×4；M20 这类必须**独立成词**
# （`架桥剂G68` 里的 G68 是胶水牌号，实测踩过）——故前后都卡边界。
_THREAD = re.compile(
    r"(?:^|(?<=[\s(（\[\-/×]))"
    r"((?:M|G|Tr)\s?\d+(?:\.\d+)?(?:/\d+)?"
    r"(?:\s?[×xX]\s?\d+(?:\.\d+)?)?"
    r"(?:\s?-\s?\d\s?[A-Za-z]{1,2})?)"
    r"(?=$|[\s)）\].,;，。；])")
_RA = re.compile(r"Ra\s*(\d+(?:\.\d+)?)", re.I)
# 公差等级只认"贴在尺寸后面"的：`φ20H7` / `20h6`；单独 `C2`/`D1` 是图区编号，不是公差
_FIT_TAIL = re.compile(r"([HhGgFfKkSsNnPpRr]\d{1,2})\s*$")
_NUM = re.compile(r"\d+(?:\.\d+)?")
# 技术条款整句（顿号/全角句点优先；英文句点后不许紧跟数字，否则 91.3±0.1 会被当条款）
_CLAUSE = re.compile(r"^\s*\d{1,2}\s*(?:[、．]|\.(?!\d))\s*\S{3,}")
_REQ_WORDS = re.compile(
    r"表面|硬度|公差|粗糙度|镀|氧化|发黑|热处理|时效|去毛刺|倒角|垂直度|平行度"
    r"|同轴度|圆度|位置度|光泽度|材质|标准|螺纹|孔径|角度|重量")

_NUMERIC = (int, float)

# 标题栏里"看着像材料、其实是装配/待定标记"的值：不投 material.grade
# （实测 36111A00939-0101A 的 Material 格里写的是 ASSY——投出去就是假牌号）
_MATERIAL_MARKERS = frozenset({"assy", "assembly", "see note", "n/a", "na", "tbd", "none"})


def _is_num(v):
    return isinstance(v, _NUMERIC) and not isinstance(v, bool)


def _num(v):
    """数值收敛到 float（int 也转 float：trace 里不出现 20 与 20.0 两种形态）。"""
    return float(v)


def _rule_diameter(tok, it):
    """直径：标注里带 φ/∅（或 CAD 的 %%c），取**符号后**的数值。

    `6-Φ8.5 ±0.1` = 6 处 φ8.5：先取 6 会把件数当直径（dim_text 已记录同一坑）。
    """
    dim = it.get("dimension") or {}
    raw = str(dim.get("raw") or "")
    if not (_DIA.search(tok) or _DIA.search(raw)):
        return None
    for cand in (tok, raw):
        m = _DIA_NUM.search(cand)
        if m:
            return _num(m.group(1))
    nominal = dim.get("nominal")
    if _is_num(nominal):
        return _num(nominal)
    m = _NUM.search(tok)
    return _num(m.group(0)) if m else None


def _rule_depth(tok, it):
    m = _DEPTH.search(tok)
    return _num(m.group(1)) if m else None


def _rule_through(tok, it):
    if _BLIND.search(tok):
        return False
    if _THROUGH.search(tok):
        return True
    return None


def _rule_thread(tok, it):
    m = _THREAD.search(tok)
    if not m:
        return None
    spec = re.sub(r"\s+", "", m.group(1))
    return spec.replace("x", "×").replace("X", "×")


def _rule_roughness(tok, it):
    m = _RA.search(tok)
    return _num(m.group(1)) if m else None


def _rule_fit(tok, it):
    """尺寸公差等级：只收 dimension/tolerance 域且等级贴在数值末尾的写法。"""
    if it.get("domain") not in ("dimension", "tolerance"):
        return None
    m = _FIT_TAIL.search(tok)
    if not m:
        return None
    has_dim_before = re.search(r"[φ∅Ø]?\s*\d[\d.]*\s*$", tok[:m.start()])
    return m.group(1) if has_dim_before else None


# 顺序 = 同一 token 的判定优先级（一条 item 只承载一个字段）
_RULES = (
    ("thread.spec", _rule_thread),
    ("surface.roughness", _rule_roughness),
    ("profile.diameter", _rule_diameter),
    ("profile.depth", _rule_depth),
    ("profile.through", _rule_through),
    ("tolerance.grade", _rule_fit),
)


def _map_item_status(st):
    return ITEM_STATUS_MAP.get(st, "need_confirm")


def _key(v):
    """去重键：布尔/数值/字符串各自可哈希，且 20 与 20.0 视作同一值。"""
    if isinstance(v, bool):
        return "b:%s" % v
    if _is_num(v):
        return "n:%.6f" % float(v)
    return "s:%s" % v


def _quote(tok):
    """逐字摘录 ≤40 字（schema 上限；切片仍是原文子串，不改写）。"""
    return (tok or "")[:40]


def _field_item(fields, name, path, page_default):
    """标题栏/规格字段（extra.fields）→ 一条 items。证据优先回指原始 item。"""
    rec = (fields or {}).get(name)
    if not isinstance(rec, dict):
        return None
    val = rec.get("value")
    if val is None or str(val).strip() == "":
        return None
    ev = [e for e in (rec.get("evidence") or []) if isinstance(e, str)]
    locator = ("item:%s" % ev[0]) if ev and ev[0].startswith("I") else (ev[0] if ev else "field:%s" % name)
    return {"path": path, "value": val, "raw_text": str(val),
            "page": page_default, "locator": locator,
            "quote": _quote(str(val)),
            "status": FIELD_STATUS_MAP.get(rec.get("status"), "need_confirm"),
            "src_id": ev[0] if ev else None,
            "cands": list(rec.get("candidates") or [])}


def _page_of(contract, src_id, default):
    if not src_id:
        return default
    for it in contract.get("items") or []:
        if it.get("id") == src_id:
            return it.get("page") or default
    return default


def _unmapped(contract, used_tokens):
    """接不住的**需求措辞**：整句技术条款 + 疑似需求词。坐标不算（见模块头 §3）。"""
    out, seen = [], set()
    for it in contract.get("items") or []:
        tok = (it.get("token") or "").strip()
        if not tok or tok in used_tokens or len(tok) < 4:
            continue
        if _CLAUSE.match(tok):
            reason = "整句技术条款：字段清单未登记对应 path（A 区只暴露不判定）"
        elif _REQ_WORDS.search(tok):
            reason = "疑似需求措辞但字段清单未登记 path（不现场造字段名）"
        else:
            continue
        if tok in seen:
            continue
        seen.add(tok)
        out.append({"raw_text": tok, "reason": reason,
                    "evidence": {"page": it.get("page") or 1,
                                 "locator": "item:%s" % (it.get("id") or "?"),
                                 "quote": _quote(tok)}})
    return out


def _trace(items):
    """11 键 trace：单值才回指；多值不选边（null）。"""
    out = {}
    for key in TRACE_KEYS:
        if key == "units":
            out[key] = None          # 单位没有 item 回指 → 不造 trace 值（只放头部）
            continue
        vals = [i for i in items if i["path"] == key]
        distinct = []
        for i in vals:
            if _key(i["value"]) not in [_key(v) for v in distinct]:
                distinct.append(i["value"])
        if len(distinct) == 1:
            out[key] = {"value": distinct[0],
                        "item_ids": [i["item_id"] for i in vals
                                     if _key(i["value"]) == _key(distinct[0])]}
        else:
            out[key] = None          # 0 个 = 未提及；多个 = 多值不选边
    return out


def project(contract, meta):
    """contract（items + extra.fields）→ req-parse/0.1 文档。

    meta 必填：doc_id / tenant / model / prompt_version / sha256；
    可选：units（默认 mm，本仓 unit 仅 mm）/ host / kind（默认 image）/
    page_count / parsed_at（不给则取当前 UTC，测试请显式传值以保确定性）/
    project / page（无页面信息时的兜底页码）。
    """
    miss = [k for k in ("doc_id", "tenant", "model", "prompt_version", "sha256") if not meta.get(k)]
    if miss:
        raise ValueError("meta 缺必填项: %s（不造默认值）" % ", ".join(miss))
    page_default = meta.get("page") or 1
    fields = ((contract.get("extra") or {}).get("fields") or {}).get("fields") or {}

    picked, order = {}, []
    used_tokens = set()
    for it in contract.get("items") or []:
        tok = (it.get("token") or "").strip()
        if not tok or it.get("status") in SKIP_STATUS:
            continue
        for path, fn in _RULES:
            try:
                val = fn(tok, it)
            except Exception:                       # noqa: BLE001  形态规则不许炸整件
                val = None
            if val is None:
                continue
            used_tokens.add(tok)
            k = (path, _key(val))
            if k in picked:
                picked[k]["ids"].append(it.get("id"))
                break
            picked[k] = {"path": path, "value": val, "raw_text": tok,
                         "page": it.get("page") or page_default,
                         "locator": "item:%s" % (it.get("id") or "?"),
                         "quote": _quote(tok),
                         "status": _map_item_status(it.get("status")),
                         "ids": [it.get("id")], "src_id": it.get("id")}
            order.append(k)
            break                                   # 一条 token 只承载一个字段

    # 字段投影（标题栏/规格）：material.grade 是字段清单里的 ○ 项，且有真值才投
    mi = _field_item(fields, "material", "material.grade", page_default)
    if mi and str(mi["value"]).strip().lower() not in _MATERIAL_MARKERS:
        mi["page"] = _page_of(contract, mi.get("src_id"), page_default)
        k = (mi["path"], _key(mi["value"]))
        if k not in picked:
            picked[k] = dict(mi, ids=[mi.get("src_id")], src_id=mi.get("src_id"))
            order.append(k)

    # 冲突处置：A 的 status=conflict 必须带 conflict_with 回指**对端 item**。
    # 通道级（票型 CONFLICT）与字段级（field_projection conflict）的分歧都没有
    # 对端 item —— 造一个假的 conflict_with 比降级更危险，故降为 need_confirm，
    # 把候选值写进 note（值原样带出，不现场归一）。
    for r in picked.values():
        if r["status"] != "conflict":
            continue
        cands = [c for c in (r.get("cands") or []) if c]
        r["status"] = "need_confirm"
        why = "上游报冲突但无对端 item 可回指（不造 conflict_with）"
        if len(cands) > 1:
            why += "；候选：" + " / ".join(str(c)[:20] for c in cands[:3])
        r["note"] = (r["note"] + "；" + why) if r.get("note") else why

    if len(order) > 999:
        raise ValueError("items 超过 999 条：item_id 语法 ^i[0-9]{3}$ 装不下，需先聚合")

    items = []
    for n, k in enumerate(order, 1):
        r = picked[k]
        assert r["path"] in FIELD_PATHS, "未登记 path: %s" % r["path"]
        rec = {"item_id": "i%03d" % n, "path": r["path"], "value": r["value"],
               "raw_text": r["raw_text"],
               "evidence": {"page": int(r["page"] or 1), "locator": r["locator"],
                            "quote": r["quote"]},
               "status": r["status"]}
        notes = []
        if r.get("note"):
            notes.append(r["note"])
        dup = [i for i in r["ids"] if i]
        if len(dup) > 1:
            notes.append("同值重复 %d 处（%s）" % (len(dup), "、".join(dup[:4])))
        if notes:
            rec["note"] = "；".join(notes)[:80]      # schema note 上限 80 字
        items.append(rec)

    doc = {
        "schema_version": SCHEMA,
        "doc_id": meta["doc_id"],
        "tenant": meta["tenant"],
        "units": meta.get("units") or "mm",
        "parsed_at": meta.get("parsed_at") or
        datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "parser": {"model": meta["model"], "prompt_version": meta["prompt_version"]},
        "source": {"kind": meta.get("kind") or "image", "sha256": meta["sha256"]},
        "items": items,
        "trace": _trace(items),
        "unmapped_phrases": _unmapped(contract, used_tokens),
        "open_questions": [],
    }
    if meta.get("project"):
        doc["project"] = meta["project"]
    if meta.get("host"):
        doc["parser"]["host"] = meta["host"]
    if meta.get("page_count"):
        doc["source"]["page_count"] = int(meta["page_count"])
    return doc


# ---------------- 校验（schema + 字段映射 §九 四条 lint） ----------------
# lint 1「映射覆盖」是设计自检：直接读映射表 §三 与 schema trace.required；
# lint 2/3/4「换算痕迹 / 裸坐标 / 状态单向」是产物自检：读投影出的 doc。
# 判据出处：docs/03-契约/共享语义/字段映射表_v0.2.md §九 #1-4（A11）。
MAP_TABLE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "docs", "03-契约", "共享语义", "字段映射表_v0.2.md")

OUT_STATUSES = frozenset({"extracted", "need_confirm", "conflict", "missing"})
_BARE_COORD = re.compile(r"^\s*[XYZxyz]?\s*=?\s*-?\d+(\.\d+)?\s*$")
# `pcd=100 → radius=50`（映射表 §五 陷阱 1：÷2 且必须留痕）
_PCD_TRACE = re.compile(
    r"pcd\s*=\s*(\d+(?:\.\d+)?)\s*(?:mm)?\s*(?:→|->)\s*radius\s*=\s*(\d+(?:\.\d+)?)")


def _split_md_row(line):
    """拆 Markdown 表格行：转义 `\\|` 不能当列分隔（映射表 §三 有 `number \\| null`）。"""
    cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
    return [c.replace("\\|", "|").strip() for c in cells]


def parse_mapping_rows(text):
    """从映射表 §三 抽出 11 行：{index, key, local_path, rule, verdict}。"""
    start = text.find("## 三、MUST_TRACE 11 字段逐条映射")
    end = text.find("## 四、", start + 1)
    if start < 0 or end < 0:
        raise ValueError("字段映射表缺少 §三/§四 边界，无法判映射覆盖")
    rows = []
    for line in text[start:end].splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = _split_md_row(line)
        if len(cells) < 7 or not cells[0].isdigit():
            continue
        m = re.search(r"`([^`]+)`", cells[1])
        if not m:
            continue
        rows.append({"index": int(cells[0]), "key": m.group(1),
                     "local_path": cells[3], "rule": cells[4],
                     "verdict": cells[6]})
    return rows


def parse_gap_handling(text):
    """从映射表 §八 抽缺口处置：{G1: 处置文本}。"""
    start = text.find("## 八、缺口清单与处置")
    end = text.find("## 九、", start + 1)
    if start < 0 or end < 0:
        raise ValueError("字段映射表缺少 §八/§九 边界，无法判缺口处置")
    gaps = {}
    for line in text[start:end].splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = _split_md_row(line)
        if len(cells) >= 4 and re.fullmatch(r"G\d+", cells[0]):
            gaps[cells[0]] = cells[3]
    return gaps


def schema_trace_keys():
    """schema 里 trace.required 的 11 键（覆盖 lint 的权威一侧）。"""
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        return list(json.load(f)["properties"]["trace"]["required"])


def lint_mapping_coverage(rows=None, required_keys=None, gaps=None):
    """lint 1：11 条 MUST_TRACE 每条有映射行；缺口项写明 G 编号且 §八 有处置。

    rows/required_keys/gaps 可注入（单测用）；缺省读真实映射表与 schema。
    """
    v = []
    if rows is None or gaps is None:
        with open(MAP_TABLE_PATH, encoding="utf-8") as f:
            text = f.read()
        if rows is None:
            rows = parse_mapping_rows(text)
        if gaps is None:
            gaps = parse_gap_handling(text)
    if required_keys is None:
        required_keys = schema_trace_keys()
        if set(required_keys) != set(TRACE_KEYS):
            v.append("E_TRACE_KEYS: 模块 TRACE_KEYS 与 schema trace.required 不一致: %s"
                     % sorted(set(required_keys) ^ set(TRACE_KEYS)))
    req = list(required_keys)

    if [r["index"] for r in rows] != list(range(1, len(rows) + 1)):
        v.append("E_MAP_ROW_INDEX: §三 行号不连续: %s" % [r["index"] for r in rows])
    seen = {}
    for r in rows:
        if r["key"] in seen:
            v.append("E_MAP_DUP: %s 在 §三 出现多行" % r["key"])
            continue
        seen[r["key"]] = r
    for k in req:
        if k not in seen:
            v.append("E_MAP_MISSING: %s 在 §三 无映射行" % k)
    for k in seen:
        if k not in req:
            v.append("E_MAP_EXTRA: %s 不在 schema trace.required" % k)

    for k, r in seen.items():
        verdict = r["verdict"]
        for g in re.findall(r"G\d+", verdict):
            if not (gaps or {}).get(g, "").strip():
                v.append("E_MAP_GAP_HANDLING: %s 的缺口 %s 在 §八 无处置" % (k, g))
        if verdict.startswith("❌"):
            if not re.search(r"G\d+", verdict):
                v.append("E_MAP_GAP_UNDECLARED: %s 判缺口但未写 G 编号" % k)
        elif verdict.startswith(("✅", "⚠")):
            if r["local_path"].strip() in ("", "无", "**无**"):
                v.append("E_MAP_NO_TARGET: %s 判已映射但本仓落点为空" % k)
        else:
            v.append("E_MAP_VERDICT: %s 判定列不可识别: %r" % (k, verdict))
    return v


def lint_conversion_trace(doc):
    """lint 2：pattern.pcd 交付必须留 `pcd=<直径> → radius=<直径/2>` 换算痕迹。"""
    v = []
    for n, it in enumerate(doc.get("items") or []):
        if not isinstance(it, dict) or it.get("path") != "pattern.pcd":
            continue
        val = it.get("value")
        note = str(it.get("note") or "")
        m = _PCD_TRACE.search(note)
        if not _is_num(val):
            v.append("E_PCD_TRACE: items[%d].pattern.pcd 值不是数值，无法留换算痕迹" % n)
            continue
        if not m:
            v.append("E_PCD_TRACE: items[%d].pattern.pcd 缺 `pcd=<值> → radius=<值/2>` 换算留痕"
                     % n)
            continue
        want = _num(val)
        if abs(float(m.group(1)) - want) > 1e-9 or abs(float(m.group(2)) - want / 2.0) > 1e-9:
            v.append("E_PCD_TRACE: items[%d].pattern.pcd 留痕 %r 与值 %s 不符（radius=pcd/2）"
                     % (n, m.group(0), want))
    return v


def lint_bare_coordinate(doc):
    """lint 3：geometry.position 出现裸 x/y/z 即失败（换算责任在 KB 侧）。"""
    v = []
    for n, it in enumerate(doc.get("items") or []):
        if (isinstance(it, dict) and it.get("path") == "geometry.position"
                and _BARE_COORD.match(str(it.get("value") or ""))):
            v.append("E_BARE_COORD: items[%d].geometry.position 是裸坐标" % n)
    return v


def lint_status_oneway(doc):
    """lint 4：外发状态只许四态；全文 `confirmed/CONFIRMED` 字面 0 命中。"""
    v = []
    blob = json.dumps(doc, ensure_ascii=False)
    if "confirmed" in blob or "CONFIRMED" in blob:
        v.append("STATUS_CONFIRMED_FORBIDDEN: 外发产物出现 confirmed/CONFIRMED 字面")
    for n, it in enumerate(doc.get("items") or []):
        if isinstance(it, dict) and it.get("status") not in OUT_STATUSES:
            v.append("E_STATUS_DOMAIN: items[%d].status=%r 不是四态" % (n, it.get("status")))
    for name, table in (("ITEM_STATUS_MAP", ITEM_STATUS_MAP),
                        ("FIELD_STATUS_MAP", FIELD_STATUS_MAP)):
        bad = sorted(set(table.values()) - OUT_STATUSES)
        if bad:
            v.append("E_STATUS_MAP: %s 产出了四态外的值 %s" % (name, bad))
    return v


def validate(doc):
    """按 req-parse/0.1 schema 全量判定 + 字段映射 lint 2/3/4。返回 violations[]（空 = 通过）。"""
    v = []
    if not isinstance(doc, dict):
        return ["E_TOP: 文档必须是对象"]

    schema = json.load(open(SCHEMA_PATH, encoding="utf-8"))
    try:
        import jsonschema
        for e in sorted(jsonschema.Draft202012Validator(schema).iter_errors(doc),
                        key=lambda x: list(x.absolute_path)):
            loc = "/".join(str(p) for p in e.absolute_path) or "(root)"
            v.append("E_SCHEMA: %s: %s" % (loc, e.message))
    except ImportError:                              # 无 jsonschema 时不假装校验过
        v.append("E_NO_JSONSCHEMA: 未安装 jsonschema，schema 校验未执行")

    v.extend(lint_status_oneway(doc))
    v.extend(lint_bare_coordinate(doc))
    v.extend(lint_conversion_trace(doc))

    # path 必须登记（schema 只约束字符串，本地字段清单再卡一道）
    for i, it in enumerate(doc.get("items") or []):
        if isinstance(it, dict) and it.get("path") not in FIELD_PATHS:
            v.append("E_PATH_UNREGISTERED: items[%d].path=%r 不在字段清单"
                     % (i, it.get("path")))
    return v


def build(contract, meta):
    """组包闸：映射覆盖设计闸 + 投影 + 产物校验，违例抛 ValueError（不许带病出仓）。"""
    try:
        mv = lint_mapping_coverage()
    except (OSError, ValueError) as e:
        raise ValueError("字段映射表不可读，覆盖 lint 无法执行: %s" % e)
    if mv:
        raise ValueError("字段映射设计违例: " + json.dumps(mv, ensure_ascii=False))
    doc = project(contract, meta)
    v = validate(doc)
    if v:
        raise ValueError("req-parse 违例: " + json.dumps(v, ensure_ascii=False))
    return doc


def summarize(doc):
    """一行可读摘要（命令行/日志用）：条数/四态/未接住/trace 填充。"""
    items = doc.get("items") or []
    st = {}
    for it in items:
        st[it.get("status")] = st.get(it.get("status"), 0) + 1
    filled = sum(1 for k in TRACE_KEYS if doc.get("trace", {}).get(k))
    return ("items=%d %s unmapped=%d trace=%d/%d"
            % (len(items), "/".join("%s:%d" % (k, st[k]) for k in sorted(st)) or "-",
               len(doc.get("unmapped_phrases") or []), filled, len(TRACE_KEYS)))
