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
    # 单边公差：只有上偏差（`Φ31+0.125`）或只有下偏差（`Φ31-0.05`）。
    # 必须放在 asym **之后**（先匹配完整的上/下偏差），且下偏差那条要排除
    # 尺寸范围 `120-300`（那种写法在工程图上表示"120 到 300"）——
    # 判据：`-` 后面的数字必须小于前面的名义值，且带小数点（范围通常是整数）。
    (r"(?<![\d.])\d+(?:\.\d+)?\s*\+\s*(\d+(?:\.\d+)?)\s*$",
     "unilateral_tolerance", "单边公差（仅上偏差）", "GB/T 4458.4-2003 §5.2"),
    (r"^\s*(\d+)\s*[-×xX]\s*(?=[\d⌀∅φΦØRr])", "count_prefix", "数量前缀（N 处）",
     "GB/T 4458.4-2003"),
    (r"\(\s*(\d+(?:\.\d+)?)\s*\)", "reference_dim", "括号参考尺寸（不注公差）",
     "GB/T 4458.4-2003"),
    (r"^[A-Z]{1,2}$", "datum_letter", "基准字母", "GB/T 1182-2018"),
]

# 形位公差框的符号集。**从知识库取**，不硬编码 —— 2026-12-14 之前这里是
# 写死的字符串 `"⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰⊕"`，不含 `▱`，于是 `▱0.5`（平面度）
# 被判成「其他」。知识库一扩充（比如补了表2/表3），这里应立刻受益。
#
# 与 symbol_channel 的区别：那一层做**字形分类**（不看上下文），所以必须排除
# `—`/`－`/`//` 这类会吞数值的近似写法；本层是**语义解释**，调用方已经知道
# 这是图形符号，可以放宽。但仍有跨域问题（`⌒` 弧长 vs 线轮廓度、`∠` 斜度
# vs 倾斜度），解释时要靠 frame 结构判断，不能只看字符。
_FRAME_SYMS_CACHE = None


def _frame_symbols(kb=None):
    """形位符号串（含知识库全部 canonical + aliases，单字符）。

    排除 `—`(U+2014) / `－`(U+FF0D) 这类**连接符近似** —— 知识库把它们登记为
    直线度 `⏤` 的 aliases，但收到字符集里会把 `5—0.2` 的减号当符号。
    （symbol_channel 那边是同一套判据，两边口径必须一致。）
    """
    global _FRAME_SYMS_CACHE
    if _FRAME_SYMS_CACHE is not None:
        return _FRAME_SYMS_CACHE
    chars = set("⏤⏥○⌭⌒⌓∥⊥∠⌖◎⌯↗⌰⊕▱◊⏥")
    _conn = set("—–－~～_/\\|ー−")
    try:
        if kb is None:
            from kb import get_kb
            kb = get_kb()
        for s in kb.symbols("geometric_tolerance"):
            for k in [s.get("canonical")] + list(s.get("aliases") or []):
                if k and len(k) == 1 and not k.isascii() and k not in _conn:
                    chars.add(k)
    except Exception:
        pass
    _FRAME_SYMS_CACHE = "".join(sorted(chars))
    return _FRAME_SYMS_CACHE


def _has_frame_sym(kb, t):
    """token 里有没有形位符号（用知识库的字符集判）。"""
    syms = _frame_symbols(kb)
    return any(c in syms for c in t) if t else False


def _is_thread_mark(kb, t):
    """是不是螺纹标记（`M6` / `M6×1` / `Tr20×4-7H`）。

    依据知识库 `thread_marks.json` 的 codes 表（GB/T 4459.1 等）。
    判据：代号打头 + 直径，且不是单字母基准（`M` 单独出现是基准字母）。
    """
    s = _to_str(t).strip()
    if not s or len(s) > 24:
        return False
    try:
        tm = getattr(kb, "_tm", None) or {}
        codes = list(tm.get("codes") or tm.get("marks") or [])
    except Exception:
        codes = []
    if not codes:
        codes = ["M", "Tr", "B", "S", "ZM", "G", "R", "NPT", "Rp", "Rc"]
    for c in sorted(codes, key=len, reverse=True):
        if not c or not s.upper().startswith(str(c).upper()):
            continue
        # 单字母代号（B / S）在图上极易与"编号"撞：全批存在 `B1`~`B9`
        # 连续 9 个，它们不是 B 型螺纹，是序号/标记。只保留 M / G / R
        # 这种不会撞的代号；`R` 已由下面单独处理（分数才是螺纹）。
        if len(str(c)) == 1 and str(c).upper() not in ("M", "G", "R"):
            continue
        rest = s[len(c):]
        # `R` 单独一个字母既是**半径**前缀（R23）又是圆锥外螺纹代号（R1/2）。
        # 判据：分数是螺纹（管螺纹按英寸），整数/小数是半径。
        if str(c).upper() == "R" and not re.match(r"^\s*\d+\s*/\s*\d+", rest):
            continue
        # 代号后必须紧跟公称直径（`M6` / `M6×1` / `Tr20×4`）
        if re.match(r"^\s*\d+(?:\.\d+)?", rest):
            return True
    return False


def _to_str(x):
    """把输入归一成字符串。**非字符串不许崩** —— 契约 token 偶尔混进
    int / None（实测 `explain(123)` 抛 AttributeError，整条链路就断）。
    """
    return x if isinstance(x, str) else ("" if x is None else str(x))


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
    t = _to_str(t).strip()
    # 圈字母（Ⓜ Ⓛ Ⓡ → (M)(L)(R)）：图上印的是"圈 M"，OCR 有时读成圈字符
    t = t.replace("Ⓜ", "(M)").replace("Ⓛ", "(L)").replace("Ⓡ", "(R)")
    sym = next((c for c in _frame_symbols() if c in t), None)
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
    # 公差值本身也可能带材料条件：`0.6Ⓜ` / `0.6(M)` / `0.6M`
    vmod = None
    _vm = re.match(r"\s*[（(]?\s*([MLR])\s*[)）]?", tail)
    if _vm:
        vmod = _vm.group(1)
        tail = tail[_vm.end():]
    datums = []
    for dm in re.finditer(r"([A-Z]{1,2})\s*(?:\(\s*([MLRml])\s*\))?", tail):
        letter, mod = dm.group(1), (dm.group(2) or "").upper() or None
        if letter in ("M", "L", "R") and mod is None:
            continue
        datums.append({"letter": letter, "mod": mod})
    return {"symbol": sym, "cylindrical": cyl, "value": m.group(1),
            "value_mod": vmod, "datums": datums, "raw": t}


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
    s = _to_str(text).strip()
    if not s:
        return None
    # 材料条件有时写成带圈字母 Ⓜ/Ⓛ/Ⓡ（VLM 照着字形输出）——按 M/L/R 认
    # 数值 + 一串**独立的**大写字母（字母前后不能还是字母）。
    # 原来写 `[A-Z]\s*`，会把 `STANDARD` 拆成 S、T、A、N、D、A 六个基准 ——
    # 实测 7 H66A三排 一条整体读数里的 `STANDARD U` 就这样变成了「基准 S、T、A、N、D、A」。
    _L = r"(?<![A-Za-z])[A-ZⓂⓁⓇ](?![A-Za-z])"
    _MODOPT = r"(?:\(\s*[ML]\s*\)|[MLⓂⓁ])?"
    m = re.search(
        r"(?<![\d.])(\d+(?:\.\d+)?)\s*([MLRⓂⓁⓇ]?)\s*"
        r"((?:" + _L + r"\s*" + _MODOPT + r"\s*){1,6})", s)
    if m:
        value, mod0, seq = m.group(1), m.group(2), m.group(3)
        letters = re.findall(_L + r"\s*" + _MODOPT, seq)
        datums = []
        for chunk in letters:
            chunk = "".join(chunk.split())
            letter = {"Ⓜ": "M", "Ⓛ": "L", "Ⓡ": "R"}.get(chunk[0], chunk[0])
            rest = chunk[1:].strip("()")
            mod = {"Ⓜ": "M", "Ⓛ": "L", "Ⓡ": "R"}.get(rest[:1], rest[:1]) or None
            if mod not in ("M", "L"):
                mod = None
            if letter in "MLR" and not datums:
                continue          # 孤立的 M/L 是公差值的材料条件，不是基准
            datums.append({"letter": letter, "mod": mod})
        # 至少要像形位框：2 个基准，或 1 个基准带材料条件（基准带 / 公差值带都算）
        #   `0.6M A`（公差值带 MMC、单基准）是合法框格，不拒
        if datums and (len(datums) >= 2 or datums[0].get("mod") or mod0):
            return {"symbol": None, "cylindrical": False, "value": value,
                    "datums": datums, "raw": m.group(0).strip(),
                    "inferred": True,
                    "note": "图形符号未被读成字符，按「数值+字母串」结构推断（GB/T 1182 表2/表3）"}

    # 连写形态 `0.2MCMA` / `0.6M ABCM`（VLM 常把空格丢了）：数字后紧跟 2~6 个大写字母。
    # 上限 6 是为了挡英文单词 —— `STANDARD` 是 8 个字母，拒掉；
    # `MCMA` 是 4 个（公差值材料条件 + 3 个基准里的一部分），认。
    m2 = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*([MLRⓂⓁⓇ]?)\s*"
                   r"((?:[A-Z][MLⓂⓁⓇ]?){1,6})(?![A-Za-zⓂⓁⓇ])", s)
    if not m2:
        return None
    value, mod0, seq = m2.group(1), m2.group(2), m2.group(3)
    # 逐项解：字母 + 可选材料条件（`ABCM` / `AⓁBⓂCⓁ` / `MCMA`）
    _NORM = {"Ⓜ": "M", "Ⓛ": "L", "Ⓡ": "R"}
    items = [(a, _NORM.get(b, b) or None)
             for a, b in re.findall(r"([A-Z])([MLRⓂⓁⓇ]?)", seq)]
    datums = []
    for ch, md in items:
        if ch in "MLR":
            # 连写里的 M/L/R 是材料条件：前面有基准就归它，没有就是公差值的
            if datums:
                datums[-1]["mod"] = ch
            continue
        datums.append({"letter": ch, "mod": md})
    if not datums:
        return None
    if len(datums) < 2 and not datums[0].get("mod") and not mod0:
        return None
    return {"symbol": None, "cylindrical": False, "value": value,
            "datums": datums, "raw": m2.group(0).strip(),
            "inferred": True,
            "note": "图形符号未被读成字符，按「数值+字母串」结构推断（GB/T 1182 表2/表3）"}


_RE_DATE = re.compile(r"^\s*\d{4}\s*[-./]\s*\d{1,2}\s*[-./]\s*\d{1,2}\s*$")
_RE_EN_WORD = re.compile(r"[A-Za-z]{3,}")
_RE_CN = re.compile(r"[\u4e00-\u9fff]")
# 图号/料号：`13201-0137-A` / `DP13201-0152-A` / `26111A00265-`
_RE_DRAWING_NO = re.compile(r"^\s*[A-Z]{0,3}\d{4,}[A-Z0-9]*\s*[-–]\s*\d{2,}")


def _outside_boundary(t):
    """不在「国标制图符号」职责范围内的，返回 kind；范围内的返回 None。

    判据都来自实测的误判（2026-12-14）：
      · 日期 `2026-08-17` —— `-08` 被当成负偏差
      · 英文句子 `Leave test specimens for 240` —— 240 被当成尺寸
      · 中文零件名 `外管(L)` —— `(L)` 被当成最小实体要求
      · 以连接符结尾的碎片 `2025-11-` —— 被当成带公差尺寸
    这四个都不是制图符号语义，知识库不该给它们编解释。
    """
    if not t:
        return None
    # 超长文本（>2000 字符）不是标注 —— 真实 token 最长 934（英文技术要求），
    # 再长的只可能是异常输入。顺带挡住正则回溯：实测 `"1"*5000` 会在
    # `_RE_DRAWING_NO` 上回溯 150ms（O(n²)）。
    if len(t) > 2000:
        return "文字/说明"
    # 日期（含被 `2026.10.20` 这种点分的）
    if _RE_DATE.match(t):
        return "其他"
    # 图号/料号：`13201-0137-A` 会被讲成「13201 处 × 0137」—— 离谱。
    # 先 `in` 检查连接符：没有 `-` 就跳过正则（纯数字串跑 `[A-Z0-9]*` 会 O(n²) 回溯）。
    if ("-" in t or "–" in t) and _RE_DRAWING_NO.match(t):
        return "其他"
    # 英文单词串（技术要求正文）：不是标注
    if _RE_EN_WORD.search(t):
        return "文字/说明"
    # 含汉字：中文说明/零件名/技术要求，不是制图标注
    # （`基准 A` 这类混排也走这里 —— 知识库对中文句子不负责）
    if _RE_CN.search(t):
        return "文字/说明"
    # 被切碎的日期/图号（以连接符结尾）
    if re.search(r"[-–—]\s*$", t):
        return "其他"
    return None


def explain(kb, token, item=None, items=None):
    """把一条 token 拆成成分并解释。返回 dict，**不含任何合格性判断**。

    kb: KB 实例（提供 _sym / _sym_map 等已加载数据）
    item/items: 用于孤立数字的上下文佐证（region / cell / 邻近条目）

    ## 职责边界（2026-12-14 用户定调）

    > 「知识库只对它认识的语义负责。当前是国标知识库，仅仅是制图建模符号相关的。」

    所以入口先过一道闸：**不是制图标注形态的，一律不解释**，直接返回
    `kind=其他`（或 `文字/说明`）。否则会出现这种乱讲：

      `2026-08-17`              → 「尺寸 2026 带公差 -08」   （日期被讲成带公差尺寸）
      `Leave test specimens for 240` → 「尺寸 240」          （英文技术要求里的数字被当尺寸）
      `外管(L)`                  → 「形位公差框，L 是最小实体要求」（零件名里的括号）
      `13201-0137-A`            → 「尺寸」                   （图号）

    这些**不是知识库管的事**，chain / crosscheck 那边虽然有兜底过滤，
    但根子上应该由本层自己守住边界 —— 不认识的就不装懂。
    """
    t = _to_str(token).strip()
    guard = _outside_boundary(t)
    if guard:
        _why = ("文字/说明" if guard == "文字/说明" else "其他")
        return {"token": t, "kind": guard,
                "explain": "%s（不在国标制图符号职责范围，知识库不解释）" % _why,
                "parts": [], "frame": None,
                "unknown": [], "context": [],
                "basis": "不在国标制图符号职责范围内，不解释"}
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
        # 单边公差（`31+0.125`）：`+0.125` 要剥掉，否则名义值会取成 0.125
        body = re.sub(r"(?<![\d.])\d+(?:\.\d+)?\s*\+\s*\d+(?:\.\d+)?\s*$", 
                      lambda m: m.group(0).split("+")[0], body)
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
    elif _has_frame_sym(kb, t):
        kind = "形位公差标注"
    elif "sym_tolerance" in roles or "asym_tolerance" in roles \
            or "unilateral_tolerance" in roles:
        kind = "带公差的尺寸"
    elif "count_prefix" in roles:
        kind = "带数量前缀的尺寸"
    elif "datum_letter" in roles and re.fullmatch(r"[A-Z]{1,2}", t):
        kind = "基准记号"
    elif _is_thread_mark(kb, t):
        # 螺纹标记（`M6` / `M6×1` / `Tr20×4`）：知识库 thread_marks.json 里
        # 有 10 个代号（M / S / Tr / B / ZM …）。2026-12-14 之前 explain
        # 完全没查这张表，`M6` 被说成「symbol=M、nominal=6」，等于把螺纹
        # 当成了尺寸 —— 而 M6 根本不是 6mm 的尺寸。
        kind = "螺纹标记"
    elif re.fullmatch(r"\d+(?:\.\d+)?\s*[MLR]", t):
        # `0.2M` / `0.5L` / `0.2R`：**形位公差值 + 材料条件**，框被拆碎后的残片。
        # 图上没有符号也没有基准时，这仍是形位框的一部分，不是尺寸 ——
        # `0.2M` 里的 M 是最大实体要求（GB/T 1182 表3），不是单位也不是字母。
        # 实测 86 条待人工里有 `0.2MCMA` 这种整条被读散的情况。
        kind = "形位公差值（含材料条件）"
    elif sids and "chamfer" in sids:
        kind = "倒角标注"
    elif sids and "rad" in sids and not re.match(r"^Ra\s*\d", t, re.I):
        # `Ra3.2` 是**表面粗糙度**的高度参数，不是半径 —— 知识库里
        # `R` 既是半径(rad)前缀，`Ra` 又是表面结构参数，字形上只差一个 a。
        # 不排除的话 `Ra3.2` 会被讲成「半径 R3.2」，那是错的。
        kind = "半径标注"
    elif re.match(r"^Ra\s*\d", t, re.I):
        kind = "表面结构标注"
    elif re.fullmatch(r"\d+(?:\.\d+)?", t):
        kind = "孤立数字"
    elif re.search(r"[\u4e00-\u9fff]", t):
        kind = "文字/说明"
    else:
        kind = "其他"

    # ⑥ 形位框结构
    frame = parse_frame(t) if _has_frame_sym(kb, t) else None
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
        exp = _explain_text(t, kind, parts, kb)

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


def _explain_text(t, kind, parts, kb=None):
    if kind == "表面结构标注":
        # 两种写法：三角（▽/▼）后跟值，或 `Ra3.2`（高度参数 + 数值）。
        # GB/T 131-2006 规定 Ra 是轮廓算术平均偏差，写在符号的 a 位置。
        m = re.search(r"[▽▼]\s*([A-Za-z0-9.]{1,6})", t)
        if m:
            return ("表面结构标注：三角旁/内标注 %s（写在 GB/T 131-2006 规定的 a~e 位置）。"
                    "三角是表面结构图形符号，**不是焊接符号**" % m.group(1))
        m = re.match(r"^Ra\s*(\d+(?:\.\d+)?)$", t, re.I)
        if m:
            return ("表面粗糙度 Ra %s μm（GB/T 131-2006，轮廓算术平均偏差）。"
                    "`Ra` 不是半径 `R`" % m.group(1))
        return "表面结构标注（三角符号），未读到具体粗糙度值。GB/T 131-2006"
    if kind == "形位公差值（含材料条件）":
        num = re.match(r"^\s*(\d+(?:\.\d+)?)", t)
        mod = re.search(r"([MLR])\s*$", t.strip())
        cn = {"M": "最大实体要求", "L": "最小实体要求", "R": "可逆要求"}.get(
            (mod.group(1) if mod else ""), "")
        return ("形位公差值 %s%s —— 这是形位公差框被拆碎后的残片：%s 是公差值，"
                "尾部 %s 是%s（GB/T 1182-2018 表3 → GB/T 16671），**不是单位、不是字母**"
                % (num.group(1) if num else "?", (" %s" % cn) if cn else "",
                   num.group(1) if num else "?", mod.group(1) if mod else "", cn or "材料条件"))
    if kind == "螺纹标记":
        s = t.strip()
        cc = ""
        try:
            tm = getattr(kb, "_tm", None) or {}
            codes = list(tm.get("codes") or tm.get("marks") or [])
            cc = next((c for c in sorted(codes, key=len, reverse=True)
                       if s.upper().startswith(str(c).upper())), "")
        except Exception:
            pass
        dia = re.search(r"^\s*" + re.escape(cc or "") + r"\s*(\d+(?:\.\d+)?)", s, re.I)
        pitch = re.search(r"[×xX]\s*(\d+(?:\.\d+)?)", s)
        cn = {"M": "米制普通螺纹", "TR": "梯形螺纹", "B": "B 型螺纹",
              "S": "S 型螺纹", "G": "管螺纹", "NPT": "美制锥管螺纹",
              "RC": "圆锥内螺纹", "RP": "圆柱内螺纹"}.get(cc.upper(), "螺纹")
        out = "%s %s" % (cn, s)
        # 管螺纹的公称直径是分数（`G1/2` = 1/2 英寸），不能只取分子
        frac = re.search(r"^\s*" + re.escape(cc or "") + r"\s*(\d+)\s*/\s*(\d+)", s, re.I)
        if frac:
            return out + "（公称直径 %s/%s 英寸）。依据 GB/T 7307 管螺纹；**不是一般尺寸**" % (
                frac.group(1), frac.group(2))
        if dia:
            out += "（公称直径 %s mm" % dia.group(1)
            if pitch:
                out += "，螺距 %s mm" % pitch.group(1)
            out += "）"
        return out + "。依据 GB/T 4459.1 及其引用标准；**不是一般尺寸**"
    if kind == "带公差的尺寸":
        n = next((p["raw"] for p in parts if p["role"] == "nominal"), "?")
        tol = next((p for p in parts if p["role"] in
                    ("sym_tolerance", "asym_tolerance", "unilateral_tolerance")), None)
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


# ====================================================================
# describe —— 中文语义描述（给人看；2026-12-14 用户要求）
# ====================================================================
# 与 explain 的区别：
#   explain  = 成分拆解（给程序用：symbol=Ø nominal=5.8 ...）
#   describe = 「这句话在图上是什么意思」—— 把图形符号翻译成中文
#              （⌖→位置度、Ⓜ→最大实体要求、▽N→表面结构）
# 用户原话：「有些图标是没法用文字符号表达的，所以必须有中文描述」。

_MOD_CN = {"M": "最大实体要求", "L": "最小实体要求", "R": "可逆要求"}
_SHAPE_CN = {"dia": "直径", "rad": "半径", "sphere_dia": "球直径",
             "sphere_rad": "球半径", "sq": "方形", "thr": "螺纹"}


def _symbol_cn(kb, ch):
    if not ch:
        return None
    try:
        for x in kb.symbol(ch) or []:
            if x.get("cn_name"):
                return x["cn_name"]
    except Exception:
        pass
    return None


def _frame_phrase(fr, kb):
    """形位公差框 → 一句中文。"""
    bits = []
    sym = fr.get("symbol")
    nm = _symbol_cn(kb, sym) if sym else None
    if nm:
        bits.append("%s（%s）" % (nm, sym))
    elif sym:
        bits.append("形位符号 %s" % sym)
    else:
        bits.append("形位公差（图形符号未被读出）")
    if fr.get("cylindrical"):
        bits.append("公差带为圆柱 ⌀")
    bits.append("公差值 %s" % fr.get("value"))
    vm = fr.get("value_mod")
    if vm:
        bits.append("%s（%s）" % (vm, _MOD_CN.get(vm, vm)))
    ds = []
    for d in (fr.get("datums") or []):
        x = d.get("letter") or "?"
        if d.get("mod"):
            x += "（%s）" % _MOD_CN.get(d["mod"], d["mod"])
        ds.append(x)
    if ds:
        bits.append("基准 " + "、".join(ds))
    return "，".join(bits)


def _fmt(v):
    try:
        return ("%g" % float(v))
    except Exception:
        return str(v)


def _dim_phrase(tok):
    """一个尺寸 → 一句中文（处数 + 直径/半径 + 公差）。"""
    try:
        import annot_grammar as ag
        p = ag.parse(tok)
    except Exception:
        return None
    if not p or not p.get("ok"):
        return None
    tol = p.get("tol") or {}
    if not p.get("shape") and not tol.get("mode"):
        return None                      # 裸数字（可能是序号），不描述
    bits = []
    if p.get("count"):
        bits.append("%d 处" % p["count"])
    nm = _fmt(p.get("nominal"))
    sh = p.get("shape")
    if sh:
        bits.append("%s %s%s" % (_SHAPE_CN.get(sh, sh),
                                 "⌀" if sh in ("dia", "sphere_dia") else ("R" if sh in ("rad", "sphere_rad") else ""),
                                 nm))
    else:
        bits.append("%s" % nm)
    mode = tol.get("mode")
    if mode == "sym":
        bits.append("公差 ±%s" % _fmt(tol.get("sym")))
    elif mode == "asym":
        _dn = tol.get("down") or 0
        if _dn == 0:
            bits.append("公差 +%s/0" % _fmt(tol.get("up")))
        else:
            bits.append("公差 +%s/-%s" % (_fmt(tol.get("up")), _fmt(_dn)))
    elif mode == "one":
        if tol.get("up") is not None:
            bits.append("上偏差 +%s" % _fmt(tol.get("up")))
        if tol.get("down") is not None:
            bits.append("下偏差 %s" % _fmt(tol.get("down")))
    return "，".join(bits)


# 2026-12-16 用户指出 G68_L2 I0056/I0060：`5-6.5+0.3`（数量前缀 5- + 单边公差 +0.3）
# 旧正则 + 分支强制要求「下偏差数字」，把 `5-6.5+0.3` 拆成 `5-6.5` + `0.3` → describe 输出空。
# 现允许 +u 后不带下偏差（下偏差仅当有 / ^ - 分隔符时匹配，防跨空白吞下一个数）。
_RE_DESC_DIM = re.compile(
    r"(?:\d+\s*[-xX×]\s*)?"              # 处数前缀 `8-`
    r"(?:[⌀∅φΦØRS]\s*)?"                  # 直径 / 半径 / 球
    r"\d+(?:\.\d+)?"
    r"(?:\s*[±]\s*\d+(?:\.\d+)?"
    r"|\s*\+\s*\d+(?:\.\d+)?(?:\s*(?:[/^]\s*-?|-)\s*\d+(?:\.\d+)?)?)?")
_RE_DESC_THREAD = re.compile(r"(?<![A-Za-z])M\s*\d+(?:\.\d+)?")


def describe(text, kb=None, target=None):
    """中文语义描述：把一条读数讲成「它在图上是什么意思」。

    返回一句/多句中文，用「；」分隔。例（I0013 的真实语义）：
      `▽3 8-∅5.8±0.2 ⌖0.6Ⓜ A BⓂ CⓂ`
      → 表面结构（三角内数字 3，旧称表面光洁度，GB/T 131）；
        8 处，直径 ⌀5.8，公差 ±0.2；
        位置度（⌖），公差值 0.6，M（最大实体要求），基准 A、B（最大实体要求）、C（最大实体要求）。

    读不到的部分不编（宁缺毋滥）。
    """
    s = _to_str(text).strip()
    if not s:
        return ""
    if kb is None:
        from kb import get_kb
        kb = get_kb()

    out = []
    rest = s

    # ① 表面结构（三角 + 数字）：等级语义（∇N → Ra/特征/工艺）
    #   2026-12-15 用户裁决（R1~R4）：
    #     · GB/T 131 / ISO 1302 要求写「参数代号+数值」(Ra 1.6)；【裸数字倒三角】▽14 不是规范新标写法
    #     · 同图同块有越界(>14)的 ▽18 → 整组证伪，不能因个别 ≤14 单独翻案 → 大概率是序号
    #     · 需同页 Ra/Rz 语境互证；松公差+镜面工艺别扭 → 倾向不是真光洁度
    #   ⇒ 无 Ra 语境时：只描述「三角内数字 N」+ 警示，**不**下「表面粗糙度」结论
    _surf = []
    _has_ra = bool(re.search(r"Ra\s*\d|Rz\s*\d", s))
    for m in re.finditer(r"[▽◁△√]\s*(\d+(?:\.\d+)?)", rest):
        n = m.group(1)
        g = kb.surface_grade(n) if hasattr(kb, "surface_grade") else None
        if g and _has_ra:
            _surf.append("表面粗糙度 ∇%s（旧国标光洁度 %s 级，Ra %s，%s；数字越大越光滑）"
                         % (n, n, g.get("ra"), g.get("feature")))
        elif g:
            _surf.append("表面结构符号▽ 三角内数字 %s（⚠️ 裸数字倒三角、无 Ra 参数代号 → 按 GB/T 131/ISO 1302 "
                         "不是规范新标写法，不能直接当粗糙度等级，可能是序号/块属性；若确为旧标光洁度则 %s 级=Ra %s %s，"
                         "须同图/同页 Ra 语境互证，越界>14 即证伪）" % (n, n, g.get("ra"), g.get("feature")))
        else:
            _surf.append("表面结构（三角内数字 %s，旧称表面光洁度，GB/T 131）" % n)
    rest = re.sub(r"[▽◁△√]\s*\d+(?:\.\d+)?", " ", rest)

    # ② 形位公差框：从**符号所在位置**起解析
    #    （整串里直接 parse_frame，前面的 `8` 会被当成公差值 —— 实测过）
    fr = None
    _i = None
    _fsyms = [c for c in _frame_symbols() if c in rest]
    if _fsyms:
        _i = min(rest.find(c) for c in _fsyms)
        try:
            fr = parse_frame(rest[_i:])
        except Exception:
            fr = None
    if not (fr and fr.get("value")):
        try:
            fr = parse_frame_loose(rest)
        except Exception:
            fr = None
    if fr and fr.get("value"):
        out.append(_frame_phrase(fr, kb))
        # 只截掉**符号起的那一段**（形位框），前面的尺寸/表面结构保留。
        # 曾写成「删前 4 个数字」—— 把 `8-∅5.8±0.2` 一起删了（实测）。
        if _i is not None:
            rest = rest[:_i]

    # ②b 螺纹标记（M6 / M6x1）
    for m in _RE_DESC_THREAD.finditer(rest):
        try:
            ph = kb.thread(m.group(0))
        except Exception:
            ph = None
        if isinstance(ph, dict) and ph.get("size"):
            out.append("螺纹标记 %s（%s，公称直径 %s mm）"
                       % (m.group(0), ph.get("cn_name") or "螺纹", ph["size"]))
        else:
            out.append("螺纹标记 %s" % m.group(0))
    rest = _RE_DESC_THREAD.sub(" ", rest)

    # ③ 尺寸（带符号或带公差的）
    seen = set()
    for m in _RE_DESC_DIM.finditer(rest):
        tok = m.group(0).strip()
        if not tok or tok in seen:
            continue
        ph = _dim_phrase(tok)
        if ph and ph not in seen:
            seen.add(tok)
            seen.add(ph)
            out.append(ph)

    out += _surf
    d = "；".join(dict.fromkeys(out))
    # 公差带展开：±x → [nom-x, nom+x]
    # 只对尺寸行（直径 ⌀N / 半径 RN / 名义 N）展开；形位公差「公差值 0.6」不展开。
    try:
        for m in re.finditer(r"([\d.]+)，公差 ±([\d.]+)", d):
            pre = d[max(0, m.start() - 12):m.start()]
            if "公差值" in pre:
                continue
            lo = round(float(m.group(1)) - float(m.group(2)), 6)
            hi = round(float(m.group(1)) + float(m.group(2)), 6)
            d = d.replace(m.group(0),
                          "%s，公差 ±%s（尺寸须卡在 %s~%s）"
                          % (m.group(1), m.group(2), _fmt(lo), _fmt(hi)), 1)
            break
        # 不对称公差同样展开：`3，公差 +2/0` → [3-0, 3+2] = 3~5（下偏差 0 保留 0，不写 -0）
        for m in re.finditer(r"([\d.]+)，公差 \+([\d.]+)/(-?)([\d.]+)", d):
            lo = round(float(m.group(1)) - float(m.group(4)), 6)
            hi = round(float(m.group(1)) + float(m.group(2)), 6)
            down = m.group(3) + m.group(4) if float(m.group(4)) != 0 else "0"
            d = d.replace(m.group(0),
                          "%s，公差 +%s/%s（尺寸须卡在 %s~%s）"
                          % (m.group(1), m.group(2), down, _fmt(lo), _fmt(hi)), 1)
            break
    except Exception:
        pass
    # 双重控制：仅当表面粗糙度已认定（有 Ra 语境）才成立；裸数字倒三角不算
    if _surf and _has_ra and any("，公差" in x or "公差 ±" in x for x in out):
        d += "；该组尺寸与粗糙度标注同引线 = 双重控制：尺寸卡公差带，表面须达 ∇ 等级（含精修工序，可建议工艺）"
    if target:
        d = (d + "；" if d else "") + "作用于：%s" % target
    return d
