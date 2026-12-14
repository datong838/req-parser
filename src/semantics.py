# -*- coding: utf-8 -*-
"""语义解释层：把「看到了什么」翻译成「这是什么」。**只解释，不决策。**

## 为什么需要这一层（用户 2026-12-14）

「VLM 只管看清，他看不懂意思的。所以所有的解析都要保证看清了、看懂了，
但是你不需要做决策。」

「知识库有、但没接进链路的后果就是：没有看懂的语义往往会导致看错。
看清 + 看懂 结合起来就是看准确。」

## 分工

  VLM（hunyuan/qwen）   →  **看清**：输出原始字符，`1650.6±0.4`
  本模块              →  **看懂**：拆成分、查国标、说清每部分是什么
  人 / 下游策略        →  **决策**：这条要不要采信、要不要人工

## 依据来源

`docs/04-国标知识库/symbols.json` —— 40 条符号（尺寸注法 16 / 几何公差 19 / 表面结构 5），
每条带 canonical + aliases + never（误认）+ 国标出处。
**查不到就标 unknown，不编。**

## 用法

    from semantics import explain
    r = explain("▽1 650.6±0.4")
    print(r["explain"])
    # → 焊接三角符号（序号 1）+ 线性尺寸 650.6 带对称公差 ±0.4
    #   parts 里每一项都带 role / cn_name / std
"""
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KB = os.path.join(ROOT, "docs", "04-国标知识库", "symbols.json")

_kb_cache = None


def _load_kb():
    global _kb_cache
    if _kb_cache is not None:
        return _kb_cache
    try:
        d = json.load(open(KB, encoding="utf-8"))
        syms = d.get("symbols") or {}
    except Exception:
        syms = {}
    chars = {}
    for sid, v in syms.items():
        if not isinstance(v, dict):
            continue
        for c in [v.get("canonical")] + list(v.get("aliases") or []):
            if c:
                chars.setdefault(c, sid)
    _kb_cache = {"raw": syms, "chars": chars}
    return _kb_cache


# 知识库尚未登记、但图纸上常见的记号。
# **每条都要标出处**，且 confirmed=False —— 没经人工确认的不能当真值用。
EXTRA = {
    # 2026-12-14 用户纠正：▽ 是**表面结构符号**（GB/T 131-2006），不是焊接符号。
    # symbols.json 里 st_basic 的 aliases 已含 ▽；这里只补「三角内数字写在哪」这一层，
    # 因为库里 st_supplement_positions 只说了 a~e 五个位置，没说图上常见写法。
    "▽": {"sid": "st_basic_with_pos", "cn": "表面结构符号（三角）+ 注写位置",
          "std": "GB/T 131-2006 §4.2 + §5.2",
          "role": "surface_texture",
          "note": "三角是表面结构符号；三角内/旁的字母数字写在规定的 a~e 位置，"
                  "表示取样长度/加工方法/表面纹理方向/加工余量/粗糙度值等"},
    "▷": {"sid": "weld_symbol", "cn": "焊接符号（三角形·右向）", "std": "GB/T 324-2008",
          "role": "weld", "note": "同上，方向不同"},
    "△": {"sid": "weld_or_form", "cn": "三角记号（焊接/形位）", "std": "待核",
          "role": "symbol", "note": "需看图确认属于焊接还是形位标注"},
    "Ⓜ": {"sid": "mmc", "cn": "最大实体要求 MMC", "std": "GB/T 1182-2018",
          "role": "material_condition", "note": "圈 M，附加在公差值或基准后"},
    "①": {"sid": "seq_circle", "cn": "序号圈", "std": "GB/T 4458.4-2003",
          "role": "seq", "note": "圈内数字是序号/件号，不是尺寸"},
    # 材料条件的**文字写法**（图上常把圈字母降级成 (M)/(L)/(R)）
    "(M)": {"sid": "mod_mmc", "cn": "最大实体要求（圈 M 的文字写法）",
            "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition",
            "note": "写在公差值或基准字母之后"},
    "(L)": {"sid": "mod_lmc", "cn": "最小实体要求（圈 L 的文字写法）",
            "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition",
            "note": "同上，与 M 相反"},
    "(R)": {"sid": "mod_rfs", "cn": "可逆要求（圈 R 的文字写法）",
            "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition",
            "note": "同上"},
}

# 语言层成分（不是图形符号，是写法）
LANG = [
    (r"±\s*(\d+(?:\.\d+)?)", "sym_tolerance", "对称公差", "GB/T 4458.4-2003"),
    (r"\+\s*(\d+(?:\.\d+)?)\s*[/^]\s*(-\s*\d+(?:\.\d+)?)", "asym_tolerance",
     "不对称公差（上/下偏差）", "GB/T 4458.4-2003"),
    (r"^\s*(\d+)\s*[-×xX]\s*(?=[\dφΦØ∅R])", "count_prefix", "数量前缀（N 处）", "GB/T 4458.4-2003"),
    (r"\(\s*(\d+(?:\.\d+)?)\s*\)", "reference_dim", "括号参考尺寸（不注公差）", "GB/T 4458.4-2003"),
    # 基准字母是**光字母**（A、B、D、AB）；带数字的是倒角 C1 / 半径 R2，不能当基准
    (r"^[A-Z]{1,2}$", "datum_letter", "基准字母", "GB/T 1182-2018"),
    (r"<>", "measure_placeholder", "CAD 测量值占位（数值由几何决定）", "CAD 约定，非国标"),
]


def _match_symbol(t, ch):
    """符号匹配的位置约束。见 explain() 里的注释（第一版裸匹配的教训）。"""
    if not ch:
        return False
    if t == ch:
        return True
    if not ch.isascii():
        return ch in t
    # ASCII：必须是「符号 + 数字」的形态，或 Ra
    if re.search(re.escape(ch) + r"\s*\d", t):
        return True
    if ch == "R" and re.search(r"Ra\s*\d", t):
        return True
    return False


def _ref_of(sid):
    kb = _load_kb()
    v = kb["raw"].get(sid) or {}
    src = v.get("source") or {}
    return {
        "std": src.get("std"),
        "table": src.get("table"),
        "clause": src.get("clause"),
        "confirmed": v.get("confirmed"),
        "cn_name": v.get("cn_name"),
    }


# 形位公差框的符号集（表1 的 19 种 + 常见变体写法）
_FRAME_SYMS = "⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰⊕⌓◠"


def parse_frame(t):
    """按 GB/T 1182-2018 第 6~9 章的框格语法拆形位公差框。

    语法（依据 1182 表2「公差框格」+ 表3「基准相关符号」）：

        [符号] [Ø?] [公差值] [基准1[(M|L)]] [基准2[(M|L)]] ...

    `Ø` 可选，表示公差带是圆柱形；`(M)`/`(L)` 是材料条件（最大/最小实体）。
    返回结构化的 dict；拆不出来时 parts 为空，不硬凑。
    """
    t = (t or "").strip()
    sym = next((c for c in _FRAME_SYMS if c in t), None)
    if not sym:
        return None
    rest = t.replace(sym, " ", 1).strip()
    cyl = bool(re.match(r"^[⌀∅φΦØ]", rest))
    if cyl:
        rest = re.sub(r"^[⌀∅φΦØ]\s*", "", rest)
    m = re.search(r"(\d+(?:\.\d+)?)", rest)
    if not m:
        return {"symbol": sym, "cylindrical": cyl, "value": None, "datums": [], "raw": t}
    value = m.group(1)
    tail = rest[m.end():]
    datums = []
    for dm in re.finditer(r"([A-Z]{1,2})\s*(?:\(\s*([MLRml])\s*\))?", tail):
        letter = dm.group(1)
        mod = (dm.group(2) or "").upper() or None
        if letter in ("M", "L", "R") and mod is None:
            continue
        datums.append({"letter": letter, "mod": mod})
    return {"symbol": sym, "cylindrical": cyl, "value": value,
            "datums": datums, "raw": t}


def explain(token, item=None, items=None):
    """把一条 token 拆成成分并解释。返回 dict，**不含任何合格性判断**。

    item/items 用于孤立数字的上下文佐证（region / cell / 邻近同域条目）。
    """
    t = (token or "").strip()
    kb = _load_kb()
    parts = []
    unknown = []

    # ① 知识库登记的符号（canonical + aliases）—— **必须带位置约束**
    # 第一版用裸子串匹配，结果：英文单词 `after` 里的 r/t 被认成半径和厚度、
    # 基准字母 C 被认成 45°倒角、`3-∅2.6` 的名义值取成了 3。字符级子串匹配
    # 在图纸文字上是错误的做法 —— 「看懂」层引入的错比「看不清」更难发现。
    # 规则：
    #   · 非 ASCII 符号（⌀∅⌖⏤…）→ 出现在 token 里即可（这些字符不会出现在英文单词里）
    #   · ASCII 单字母（C R t …）→ 只有「token 就是它」或「紧跟数字」才算
    #   · `Ra` 单独处理（表面粗糙度）
    for ch, sid in sorted(kb["chars"].items(), key=lambda x: -len(x[0])):
        if not ch or not _match_symbol(t, ch):
            continue
        r = _ref_of(sid)
        parts.append({"raw": ch, "role": "symbol", "sid": sid,
                      "cn": r.get("cn_name"), "std": r.get("std"),
                      "confirmed": r.get("confirmed"), "src": "symbols.json"})
    # ② 知识库没登记、我们补的记号
    for ch, meta in EXTRA.items():
        if ch in t:
            parts.append({"raw": ch, "role": meta["role"], "sid": meta["sid"],
                          "cn": meta["cn"], "std": meta["std"], "confirmed": False,
                          "note": meta["note"], "src": "EXTRA(待确认)"})
    # ③ 语言成分
    for pat, role, cn, std in LANG:
        m = re.search(pat, t)
        if m:
            parts.append({"raw": m.group(0).strip(), "role": role, "cn": cn,
                          "std": std, "confirmed": True, "src": "language"})

    # ③b 去重：同一记号被符号表和 EXTRA 各记一次（▽ 就是这种情况），只留一条
    seen = set()
    uniq = []
    for p_ in parts:
        k = (p_["raw"], p_["role"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(p_)
    parts = uniq

    # ④ 数值主体：**直径/半径符号后的那个数**优先，其次公差前的最后一个数。
    # 第一版取「第一个数字」，`3-∅2.6±0.1` 会取成 3（那是数量前缀）。
    nom = None
    m = re.search(r"[⌀∅φΦØ]\s*(\d+(?:\.\d+)?)", t)
    if m:
        nom = m.group(1)
    else:
        # 去掉公差段与数量前缀后再取
        body = re.sub(r"±\s*\d+(?:\.\d+)?", "", t)
        body = re.sub(r"\+\s*\d+(?:\.\d+)?\s*[/^]\s*-?\s*\d+(?:\.\d+)?", "", body)
        nums_ = re.findall(r"\d+(?:\.\d+)?", body)
        if len(nums_) >= 2:
            nom = nums_[1]          # 有数量前缀时，名义值在第二个
        elif nums_:
            nom = nums_[0]
    if nom:
        parts.append({"raw": nom, "role": "nominal", "cn": "名义数值",
                      "std": "GB/T 4458.4-2003", "confirmed": True, "src": "language"})

    # ⑤ 判定「这是什么」—— 只描述形态，不判合格
    roles = {p["role"] for p in parts}
    if "surface_texture" in roles:
        kind = "表面结构标注"
    elif "material_condition" in roles:
        kind = "形位公差框（含材料条件）"
    elif "weld" in roles:
        kind = "焊接标注"
    elif "form_tol" in roles or re.search(r"[⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰]", t):
        kind = "形位公差标注"
    elif "sym_tolerance" in roles or "asym_tolerance" in roles:
        kind = "带公差的尺寸"
    elif "count_prefix" in roles:
        kind = "带数量前缀的尺寸"
    elif "bore_depth" in roles or "counterbore" in roles:
        kind = "孔标注"
    elif "datum_letter" in roles:
        kind = "基准记号"
    elif re.fullmatch(r"\d+(?:\.\d+)?", t):
        kind = "孤立数字（无符号无公差）"
    elif re.search(r"[\u4e00-\u9fff]", t):
        kind = "文字/说明"
    else:
        kind = "其他"

    # ⑥ 孤立数字：用上下文给依据（不判它是尺寸还是序号，只列事实）
    ctx = []
    if item:
        if item.get("cell"):
            ctx.append("落在表格单元格内（cell=%s）" % str(item["cell"])[:40])
        if item.get("pos_group"):
            ctx.append("位置分组 %s" % item["pos_group"])
        if item.get("role") or item.get("role_label"):
            ctx.append("区域角色 %s" % (item.get("role_label") or item.get("role")))
        b = item.get("bbox") or [0, 0, 0, 0]
        if b != [0, 0, 0, 0]:
            w, h = b[2] - b[0], b[3] - b[1]
            ctx.append("框 %.0f×%.0f px（%.1f×%.1f mm）" % (w, h, w * 25.4 / 300, h * 25.4 / 300))
    if items and item:
        b = item.get("bbox") or [0, 0, 0, 0]
        if b != [0, 0, 0, 0]:
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            near = []
            for o in items:
                if o.get("id") == item.get("id"):
                    continue
                ob = o.get("bbox") or [0, 0, 0, 0]
                if ob == [0, 0, 0, 0]:
                    continue
                dx, dy = abs((ob[0] + ob[2]) / 2 - cx), abs((ob[1] + ob[3]) / 2 - cy)
                if dx <= 180 and dy <= 60:
                    near.append(o)
            if near:
                ctx.append("180px 内还有 %d 条：%s" % (
                    len(near), "、".join("`%s`" % (o.get("token") or "")[:10] for o in near[:4])))

    # ⑦ 人话解释
    if kind == "焊接标注":
        # 序号是**紧跟三角**的那个数字（`▽1` 的 1），不是名义值（`650.6`）。
        # 第一版把 nominal 当序号，解释成了「三角内/旁的 650.6 是焊缝序号」—— 明显错。
        seq = re.search(r"[▽▷△]\s*(\d+)", t)
        exp = "三角符号"
        if seq:
            exp += "，三角内序号 %s（焊缝编号/件号，不是尺寸）" % seq.group(1)
        nom = next((p_["raw"] for p_ in parts if p_["role"] == "nominal"), None)
        tol = next((p_ for p_ in parts if p_["role"] in ("sym_tolerance", "asym_tolerance")), None)
        if nom:
            exp += "；尺寸 %s" % nom
        if tol:
            exp += " 带%s %s" % (tol["cn"], tol["raw"])
        exp += "。▽ 有歧义（焊接/表面结构），靠上下文定：" + (
            "三角内是序号 → 焊接" if seq else "后面跟 Ra 值 → 表面粗糙度")
    elif kind == "带公差的尺寸":
        nom = next((p["raw"] for p in parts if p["role"] == "nominal"), "?")
        tol = next((p for p in parts if p["role"] in ("sym_tolerance", "asym_tolerance")), None)
        exp = "尺寸 %s 带%s %s" % (nom, tol["cn"] if tol else "公差", tol["raw"] if tol else "")
    elif kind == "表面结构标注":
        exp = "表面结构符号（三角）"
        m2 = re.search(r"[▽▼]\s*([A-Za-z0-9.]{1,6})", t)
        if m2:
            exp += "，三角旁/内标注 %s（粗糙度或加工要求，写在 GB/T 131 规定的 a~e 位置上）" % m2.group(1)
        else:
            exp += "，未读到具体粗糙度值"
        exp += "。三角是 GB/T 131-2006 的表面结构图形符号，**不是焊接符号**"
    elif kind == "孤立数字":
        exp = "孤立数字 %s：本身没有符号也没有公差，图上单个数字既可能是尺寸、也可能是序号/数量" % t
    elif kind == "文字/说明":
        exp = "中文文字/说明"
    else:
        exp = "、".join("%s=%s" % (p["role"], p["raw"]) for p in parts) or "未识别"

    # 只要形位符号 + 数值，就按框结构拆（不限于含 (M) 的）
    frame = parse_frame(t) if re.search(r"[⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰⊕]", t) else None
    if frame and frame.get("value"):
        # 用框结构重写人话：这才叫「看懂一个完整的语义」
        ds = []
        for dd in frame["datums"]:
            ds.append(dd["letter"] + ("@" + {"M": "最大实体", "L": "最小实体",
                                             "R": "可逆要求"}[dd["mod"]] if dd["mod"] else ""))
        exp = "形位公差框：公差值 %s%s%s" % (
            "Ø" if frame["cylindrical"] else "",
            frame["value"], "，基准 " + "、".join(ds) if ds else "，无基准")
        kind = "形位公差框"
    if not parts:
        unknown.append(t)

    return {
        "token": t,
        "kind": kind,
        "parts": parts,
        "explain": exp,
        "context": ctx,
        "frame": frame,
        "unknown": unknown,
        "basis": "symbols.json(%d 条) + EXTRA(%d 条待确认) + 语言规则" % (
            len(kb["raw"]), len(EXTRA)),
    }


if __name__ == "__main__":
    import sys
    for t in (sys.argv[1:] or ["▽1 650.6±0.4", "⌀28±0.2", "3-⌀2.6±0.1", "10", "⊕0.2 A B(M) C"]):
        r = explain(t)
        print("%-18r → [%s] %s" % (t, r["kind"], r["explain"]))
        for p in r["parts"]:
            print("      %-22s %-12s %s (%s)" % (
                p["raw"], p["role"], p.get("cn"), p.get("std") or "—"))
