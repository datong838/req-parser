# -*- coding: utf-8 -*-
"""知识库的语义解释能力（KB 的子模块，**内存常驻、无 IO**）。

## 分工（用户 2026-12-14 定调）

    VLM       → 看清：输出原始字符
    KB.semantic（本模块） → 看懂：拆成分、查国标、说清每部分是什么
    人        → 决策：采信与否

「知识库有但没接进链路的后果，就是没有看懂的语义往往会导致看错。」

## 为什么放在 kb 包里而不是独立脚本

数据（symbols/conventions/reserve）由 `KB` 一次加载进内存，
解释逻辑必须**贴着数据**走，否则每次调用都要跨模块取数据、还要自己管缓存。
这里所有函数都接收 `kb` 实例（KB 对象），不自己读文件、不做 IO。

## 依据

`docs/04-国标知识库/symbols.json`（64 条符号，含 canonical/aliases/never/quote）
`docs/04-国标知识库/conventions.json`（37 条画法档案）
`docs/04-国标知识库/reserve.json`（108 条正文条款底账）

**查不到就标 unknown，不编。**
"""
import re

# 知识库未登记、但图上常见的记号。
# 每条都标出处；`confirmed=False` —— 未经人工确认，不当真值用。
EXTRA = {
    "▽": {"sid": "st_basic", "cn": "表面结构符号（三角）",
          "std": "GB/T 131-2006 §4.2 + §5.2", "role": "surface_texture",
          "note": "三角是表面结构符号；三角内/旁的数字写在规定的 a~e 位置，"
                  "表示取样长度/加工方法/表面纹理方向/加工余量/粗糙度值等。"
                  "**不是焊接符号**（这是 2026-12-14 用户纠正过的）"},
    "▼": {"sid": "st_basic", "cn": "表面结构符号（实心三角变体）",
          "std": "GB/T 131-2006", "role": "surface_texture",
          "note": "实心写法，同 ▽"},
    "①": {"sid": "seq_circle", "cn": "序号圈", "std": "GB/T 4458.4-2003",
          "role": "seq", "note": "圈内数字是序号/件号，不是尺寸"},
    "Ⓜ": {"sid": "mod_mmc", "cn": "最大实体要求（圈 M）",
          "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition",
          "note": "写在公差值或基准字母之后"},
    "Ⓛ": {"sid": "mod_lmc", "cn": "最小实体要求（圈 L）",
          "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition", "note": ""},
    "Ⓡ": {"sid": "mod_rfs", "cn": "可逆要求（圈 R）",
          "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition",
          "note": "Ⓡ 与注册商标同码位，按上下文判断"},
    "(M)": {"sid": "mod_mmc", "cn": "最大实体要求（圈 M 的文字写法）",
            "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition",
            "note": "图上常把圈字母降级成 (M)"},
    "(L)": {"sid": "mod_lmc", "cn": "最小实体要求（圈 L 的文字写法）",
            "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition", "note": ""},
    "(R)": {"sid": "mod_rfs", "cn": "可逆要求（圈 R 的文字写法）",
            "std": "GB/T 1182-2018 表3 → GB/T 16671", "role": "material_condition", "note": ""},
    "<>": {"sid": None, "cn": "CAD 测量值占位", "std": "CAD 约定（非国标）",
           "role": "placeholder", "note": "数值由几何决定，图上不写字"},
}

# 语言层成分（写法，不是图形符号）
LANG = [
    (r"±\s*(\d+(?:\.\d+)?)", "sym_tolerance", "对称公差", "GB/T 4458.4-2003"),
    (r"\+\s*(\d+(?:\.\d+)?)\s*[/^]\s*(-\s*\d+(?:\.\d+)?)", "asym_tolerance",
     "不对称公差（上/下偏差）", "GB/T 4458.4-2003"),
    (r"^\s*(\d+)\s*[-×xX]\s*(?=[\d⌀∅φΦØRr])", "count_prefix", "数量前缀（N 处）",
     "GB/T 4458.4-2003"),
    (r"\(\s*(\d+(?:\.\d+)?)\s*\)", "reference_dim", "括号参考尺寸（不注公差）",
     "GB/T 4458.4-2003"),
    (r"^[A-Z]{1,2}$", "datum_letter", "基准字母", "GB/T 1182-2018"),
]

_FRAME_SYMS = "⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰⊕"


def _match_symbol(t, ch):
    """符号匹配的位置约束。

    第一版用裸子串匹配，结果：英文单词 `after` 里的 r/t 被认成半径和厚度、
    基准字母 C 被认成 45°倒角、`3-∅2.6` 的名义值取成 3。字符级子串匹配在图纸文字上
    是错误做法 —— 「看懂」层引入的错比「看不清」更难发现。

    规则：
      · 非 ASCII 符号（⌀∅⌖⏤…）→ 出现在 token 里即可（不会出现在英文单词里）
      · ASCII 单字母（C R t …）→ 只有「token 就是它」或「紧跟数字」才算
      · `Ra` 单独处理（表面粗糙度）
    """
    if not ch:
        return False
    if t == ch:
        return True
    if not ch.isascii():
        return ch in t
    # 前面必须是边界（不能是字母），否则 "out 3" 里的 t 会被认成厚度符号。
    # 允许一个空格：图上 `C 1` 与 `C1` 都有。
    if re.search(r"(?<![A-Za-z])" + re.escape(ch) + r" ?\d", t):
        return True
    if ch == "R" and re.search(r"Ra ?\d", t):
        return True
    return False


def parse_frame(t):
    """按 GB/T 1182-2018 框格语法拆形位公差框（表2「公差框格」+ 表3「基准相关」）。

        [符号] [Ø?] [公差值] [基准1[(M|L)]] [基准2[(M|L)]] ...

    Ø 可选（公差带为圆柱形）；(M)/(L) 是材料条件。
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
    tail = rest[m.end():]
    datums = []
    for dm in re.finditer(r"([A-Z]{1,2})\s*(?:\(\s*([MLRml])\s*\))?", tail):
        letter, mod = dm.group(1), (dm.group(2) or "").upper() or None
        if letter in ("M", "L", "R") and mod is None:
            continue
        datums.append({"letter": letter, "mod": mod})
    return {"symbol": sym, "cylindrical": cyl, "value": m.group(1),
            "datums": datums, "raw": t}


def parse_frame_loose(text):
    """不依赖符号，从「数值 + 字母串」里认出形位公差框的内容。

    ## 为什么需要

    VLM 整体读出来的往往是 `8.2 ±0.1x6.2±0.1 0.2M C A 安装孔…` ——
    形位框的 `⊞` 图形符号根本没被读成字符（符号是矢量的，不是文字）。
    `parse_frame()` 靠符号认框，于是这条完整语义里的形位公差整个丢了。
    实测 86 条里有 13 个单元是这种情况。

    ## 语法（GB/T 1182-2018 表2「公差框格」+ 表3「基准相关」）

        [公差值] [(M|L)?] [基准1[(M|L)]] [基准2[(M|L)]] ...

    字母的含义靠**位置**定：紧跟数值的第一个 M/L 是公差值的材料条件，
    之后的「字母 + 可选 M/L」每组是一个基准。

    ## 纪律

    没有符号时这是**推断**，返回 `inferred=True`，下游可以据此降低采信度。
    拆不出来就返回 None，不硬凑。
    """
    s = (text or "").strip()
    if not s:
        return None
    # 数值 + 一串大写字母（字母之间可有空格）
    m = re.search(
        r"(\d+(?:\.\d+)?)\s*([MLR]?)\s*"
        r"((?:[A-Z]\s*(?:\(\s*[ML]\s*\)|[ML])?\s*){1,6})", s)
    if not m:
        return None
    value, mod0, seq = m.group(1), m.group(2), m.group(3)
    letters = re.findall(r"[A-Z]\s*(?:\(\s*[ML]\s*\)|[ML])?", seq)
    if not letters:
        return None
    datums = []
    for chunk in letters:
        chunk = chunk.replace(" ", "")
        letter = chunk[0]
        rest = chunk[1:].strip("()")
        mod = (rest[:1] or None)
        if letter in "MLR" and not datums:
            continue          # 孤立的 M/L 是公差值的材料条件，不是基准
        datums.append({"letter": letter, "mod": mod})
    if not datums:
        return None
    # 至少要像形位框：2 个基准，或 1 个基准带材料条件
    if len(datums) < 2 and not (datums and datums[0].get("mod")):
        return None
    return {"symbol": None, "cylindrical": False, "value": value,
            "datums": datums, "raw": m.group(0).strip(),
            "inferred": True,
            "note": "图形符号未被读成字符，按「数值+字母串」结构推断（GB/T 1182 表2/表3）"}


def explain(kb, token, item=None, items=None):
    """把一条 token 拆成成分并解释。返回 dict，**不含任何合格性判断**。

    kb: KB 实例（提供 _sym / _sym_map 等已加载数据）
    item/items: 用于孤立数字的上下文佐证（region / cell / 邻近条目）
    """
    t = (token or "").strip()
    parts = []
    syms = getattr(kb, "_sym", {}) or {}

    # ① 知识库登记的符号（canonical + aliases）
    for sid, v in syms.items():
        for tk in [v.get("canonical")] + list(v.get("aliases") or []):
            if tk and _match_symbol(t, tk):
                src = v.get("source") or {}
                parts.append({"raw": tk, "role": "symbol", "sid": sid,
                              "cn": v.get("cn_name"), "std": src.get("std"),
                              "confirmed": v.get("confirmed"), "src": "symbols.json"})
                break

    # ② 知识库外的补充记号
    for ch, meta in EXTRA.items():
        if ch in t:
            parts.append({"raw": ch, "role": meta["role"], "sid": meta["sid"],
                          "cn": meta["cn"], "std": meta["std"], "confirmed": False,
                          "note": meta["note"], "src": "EXTRA(待并入知识库)"})

    # ③ 语言成分
    for pat, role, cn, std in LANG:
        m = re.search(pat, t)
        if m:
            parts.append({"raw": m.group(0).strip(), "role": role, "cn": cn,
                          "std": std, "confirmed": True, "src": "language"})

    # ③b 去重（同一个记号被符号表和 EXTRA 各记一次，如 ▽）
    seen, uniq = set(), []
    for p in parts:
        k = (p["raw"], p["role"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(p)
    parts = uniq

    # ④ 名义值：直径/半径符号后的数优先，其次公差前的最后一个数
    nom = None
    m = re.search(r"[⌀∅φΦØ]\s*(\d+(?:\.\d+)?)", t)
    if m:
        nom = m.group(1)
    else:
        body = re.sub(r"±\s*\d+(?:\.\d+)?", "", t)
        body = re.sub(r"\+\s*\d+(?:\.\d+)?\s*[/^]\s*-?\s*\d+(?:\.\d+)?", "", body)
        ns = re.findall(r"\d+(?:\.\d+)?", body)
        if len(ns) >= 2:
            nom = ns[1]
        elif ns:
            nom = ns[0]
    if nom:
        parts.append({"raw": nom, "role": "nominal", "cn": "名义数值",
                      "std": "GB/T 4458.4-2003", "confirmed": True, "src": "language"})

    # ⑤ 这是什么 —— 只描述形态
    roles = {p["role"] for p in parts}
    sids = {p.get("sid") for p in parts if p.get("sid")}
    if "surface_texture" in roles:
        kind = "表面结构标注"
    elif "material_condition" in roles:
        kind = "形位公差框（含材料条件）"
    elif re.search(r"[⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰⊕]", t):
        kind = "形位公差标注"
    elif "sym_tolerance" in roles or "asym_tolerance" in roles:
        kind = "带公差的尺寸"
    elif "count_prefix" in roles:
        kind = "带数量前缀的尺寸"
    elif "datum_letter" in roles and re.fullmatch(r"[A-Z]{1,2}", t):
        kind = "基准记号"
    elif sids and "chamfer" in sids:
        kind = "倒角标注"
    elif sids and "rad" in sids:
        kind = "半径标注"
    elif re.fullmatch(r"\d+(?:\.\d+)?", t):
        kind = "孤立数字"
    elif re.search(r"[\u4e00-\u9fff]", t):
        kind = "文字/说明"
    else:
        kind = "其他"

    # ⑥ 形位框结构
    frame = parse_frame(t) if re.search(r"[⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰⊕]", t) else None
    if frame and frame.get("value"):
        ds = []
        for d in frame["datums"]:
            ds.append(d["letter"] + ("@" + {"M": "最大实体", "L": "最小实体",
                                            "R": "可逆要求"}[d["mod"]] if d["mod"] else ""))
        exp = "形位公差框：公差值 %s%s%s" % (
            "Ø" if frame["cylindrical"] else "", frame["value"],
            "，基准 " + "、".join(ds) if ds else "，无基准")
        kind = "形位公差框"
    else:
        exp = _explain_text(t, kind, parts)

    # ⑦ 上下文（只给事实）
    ctx = []
    if item:
        if item.get("cell"):
            ctx.append("落在表格单元格内（cell=%s）" % str(item["cell"])[:40])
        if item.get("pos_group"):
            ctx.append("位置分组 %s" % item["pos_group"])
        if item.get("role_label") or item.get("role"):
            ctx.append("区域角色 %s" % (item.get("role_label") or item.get("role")))
        b = item.get("bbox") or [0, 0, 0, 0]
        if b != [0, 0, 0, 0]:
            w, h = b[2] - b[0], b[3] - b[1]
            ctx.append("框 %.0f×%.0f px（%.1f×%.1f mm）" % (
                w, h, w * 25.4 / 300, h * 25.4 / 300))

    return {"token": t, "kind": kind, "parts": parts, "frame": frame,
            "explain": exp, "context": ctx,
            "unknown": [t] if not parts else [],
            "basis": "KB(symbols %d 条 + EXTRA %d 条)" % (len(syms), len(EXTRA))}


def _explain_text(t, kind, parts):
    if kind == "表面结构标注":
        m = re.search(r"[▽▼]\s*([A-Za-z0-9.]{1,6})", t)
        e = "表面结构符号（三角）"
        if m:
            e += "，三角旁/内标注 %s（粗糙度或加工要求，写在 GB/T 131 规定的 a~e 位置）" % m.group(1)
        else:
            e += "，未读到具体粗糙度值"
        return e + "。三角是 GB/T 131-2006 的表面结构图形符号，**不是焊接符号**"
    if kind == "带公差的尺寸":
        n = next((p["raw"] for p in parts if p["role"] == "nominal"), "?")
        tol = next((p for p in parts if p["role"] in ("sym_tolerance", "asym_tolerance")), None)
        return "尺寸 %s 带%s %s" % (n, tol["cn"] if tol else "公差", tol["raw"] if tol else "")
    if kind == "带数量前缀的尺寸":
        n = next((p["raw"] for p in parts if p["role"] == "nominal"), "?")
        c = next((p["raw"] for p in parts if p["role"] == "count_prefix"), "")
        return "%s 处 × %s（数量前缀不是范围下限）" % (c.strip("-×xX "), n)
    if kind == "倒角标注":
        m = re.search(r"C\s*(\d+(?:\.\d+)?)", t)
        return "45°倒角，倒角尺寸 C%s（GB/T 4458.4-2003 表A.1；`C` 是倒角符号，不是基准字母）" % (
            m.group(1) if m else "?")
    if kind == "半径标注":
        m = re.search(r"[Rr]\s*(\d+(?:\.\d+)?)", t)
        return "半径 R%s（GB/T 4458.4-2003 表A.1）" % (m.group(1) if m else "?")
    if kind == "基准记号":
        return "基准字母（基准要素标识，GB/T 1182-2018 表3 → GB/T 17851）"
    if kind == "孤立数字":
        return ("孤立数字 %s：本身没有符号也没有公差，图上单个数字既可能是尺寸、"
                "也可能是序号/数量" % t)
    if kind == "文字/说明":
        return "中文文字/说明"
    if kind == "形位公差标注":
        return "形位公差符号（未拆出公差值与基准，可能是裸符号）"
    return "、".join("%s=%s" % (p["role"], p["raw"]) for p in parts) or "未识别"
