# -*- coding: utf-8 -*-
"""annot_grammar.py — 工程图标注的"语法层"（容器模型 + 有限状态机）。

## 为什么要这一层

2026-12-08 M50 实测：七项指标全绿，但按"客户图每条标注都收录且数值正确"只有 43%。
逐条查下来，12 条错的**没有一条是"看不清"**，全是链路把标注当"一维字符串"处理：

| 图上原文 | 链路产出 | 原因 |
|---|---|---|
| `[1]Ø5.2±0.1` | `105.2±0.1` | 三角里的 1 被当成名义值首位 |
| `[3]4-5.2±0.1`（竖排） | `4520.1` | 同上 + 竖排 |
| `[12]6-Ø7±0.1` | `176-07±0.1` | 三角 12 与 `6-Ø7` 粘连 |
| `[8]4-7.2±0.1` | `8/4-7.2±0.1` → domain=other | 同上，且被判非尺寸 |
| `[11]855 +0.6/-0` | 只剩 `+0.6`+`0` | 上下偏差形态不支持，名义值被剥掉 |
| `⊕Ø0.4 A B C` | 裸 `0.4` | 形位框没当整体 |

所以本模块做三件事：
1. **容器模型**：`▽`/`⊕` 是"容器"，容器里的数字是 `code`（符号参数），**不参与数值**；
2. **有限状态机**：把 `[count-][Ø|R|□] nominal [±a | +a/-b | -a] [后缀]` 显式走一遍；
3. **消歧**：多引擎候选 + 容器 code 的一致性，确定性选出正确读数（不需要模型）。

## 形态集（GB/T 规定，有限集；M50/L97/批次2 实测到的全在内）

| kind | 例子 | 说明 |
|---|---|---|
| `lin` | `100` | 线性尺寸 |
| `lin_sym` | `100±0.1` | 对称公差 |
| `lin_asym` | `855+0.6/-0`、`0.5+0.3/-0.1` | 上下偏差 |
| `lin_one` | `570.9-0.3` | 单边偏差（单向负） |
| `dia` | `Ø5.2`、`φ2.4` | 直径 |
| `rad` | `R5` | 半径 |
| `count_*` | `4-Ø5.2`、`6-4.8±0.08`、`3/8-Ø5.8±0.2` | 数量前缀（+ 直径/线性） |
| `thr` | `M6`、`3/8-Ø5.8` | 螺纹 |
| `form` | `⊕Ø0.4 A B C(M)` | 形位公差框 |
| `datum` | `A`、`B`（带框/带圈） | 基准符号 |
| `rough` | `Ra3.2`、`√` | 表面粗糙度 |
| `range` | `6~15` | 公差表区间 |
| `angle` | `45°` | 角度 |
| `chamfer` | `C1`、`1×45°` | 倒角 |
| `weld_prefix` | `▽[12]`（独立出现） | 焊接符号锚点（无尺寸） |

## 用法

    from annot_grammar import parse, reconcile, unit_of

    p = parse("[12]6-Ø7±0.1")      # → {"ok":True,"anchor":{"code":"12"},...}
    p["count"], p["shape"], p["nominal"], p["tol"]

    # 多引擎候选 + 容器 code 消歧（这是 L4 该做的确定性动作）
    v = reconcile(["105.2±0.1", "Ø5.2±0.1"], code="1")   # → "Ø5.2±0.1"
"""
import re

# ---------------------------------------------------------------- 常量

# 锚点符号：焊接/关键尺寸（▽ 的各种误读形态）+ 形位公差符号
_WELD = "▽▼∇∨√"          # 图形上是倒三角，OCR 常读成 W/V/√/Y
# 纯字母误读：W/V/Y 是 ▽ 的 OCR 误读；**F 是图纸上真实存在的焊缝符号**
# （`▽F` 表示全焊透/现场焊，M50 p2 实测 `▽F▽20 9.5+0.3/-0.1`）。
# 约束：只有后面紧跟数字/空格+数字时才算锚点，否则 `F` 可能是基准字母。
_WELD_OCR = "WVYF"
# 形位公差符号 → 中文名。
# **单一数据源是国标知识库**（docs/04-国标知识库/symbols.json 的 19 条 gt_*），
# 本模块不再自己维护一份 —— 之前这里只列了 13 个，比知识库少 6 个，
# 两边各改各的必然会漂（用户 2026-12-14：「知识库做成原子化服务，应用在链路各层」）。
# 内置表只作**兜底**（知识库文件缺失时不让链路停摆）。
_FORM_SYMBOLS_FALLBACK = {
    "⊕": "位置度", "⌖": "位置度", "◎": "同轴/同心", "⊥": "垂直度",
    "∥": "平行度", "∠": "倾斜度", "⌓": "面轮廓", "◠": "线轮廓",
    "⏥": "平面度", "○": "圆度", "⌭": "圆柱度", "↗": "圆跳动",
    # ⚠ 2026-12-14 更正：`▱`（平行四边形）在 GB/T 1182-2018 表1 第 2 条就是**平面度**
    # （清点档案 G02_Flatness，条款 17.3，符号截图是平行四边形）。
    # 本模块曾写「▱=面轮廓」，依据是 2026-12-08 M50 p1「人眼确认」的一条注释 ——
    # 那是**用经验推翻国标**，错了。面轮廓度的符号是半圆弧（G06_Surface_profile，17.8）。
    # 所以这里不再覆盖，一切以知识库（= 国标清点档案）为准。
}


def _load_form_symbols():
    """从知识库取形位符号；失败则回退内置表。"""
    syms = {}
    try:
        import os
        import sys
        _src = os.path.dirname(os.path.abspath(__file__))
        if _src not in sys.path:
            sys.path.insert(0, _src)
        from kb import get_kb
        for s in get_kb().symbols("geometric_tolerance"):
            cn = s.get("cn_name")
            for k in [s.get("canonical")] + list(s.get("aliases") or []):
                if k and cn:
                    syms.setdefault(k, cn)
    except Exception:
        pass
    # 图纸习惯符号（国标无）补上
    for k, v in _FORM_SYMBOLS_FALLBACK.items():
        syms.setdefault(k, v)
    return syms or dict(_FORM_SYMBOLS_FALLBACK)


_FORM_SYMBOLS = _load_form_symbols()
# 几何要素前缀
_SHAPE_TOKENS = [
    ("SØ", "sphere_dia"), ("SR", "sphere_rad"), ("Ø", "dia"), ("φ", "dia"),
    ("Φ", "dia"), ("ø", "dia"), ("∅", "dia"), ("⌀", "dia"),
    ("R", "rad"), ("□", "sq"), ("M", "thr"),
]
_DIA_CHARS = "ØφΦø∅⌀"

# 数量前缀：`6-`、`4-`、`10-`；也支持 `6×`、`6X`
_RE_COUNT = re.compile(r"^(\d{1,3})\s*[-×xX]\s*(?=[ØφΦø∅⌀R□M\d])")
# 复合数量前缀：`3/8-`（分数规格，本身是螺纹规格的一部分，不当数量）
_RE_FRACTION = re.compile(r"^\d{1,2}/\d{1,2}\s*[-]\s*")
_RE_NUM = re.compile(r"^\d+(?:\.\d+)?")
_RE_SYM = re.compile(r"^±\s*(\d+(?:\.\d+)?)")
_RE_UP = re.compile(r"^\+\s*(\d+(?:\.\d+)?)")
_RE_DOWN = re.compile(r"^[-−]\s*(\d+(?:\.\d+)?)")
# 下偏差 0 图上不写负号（叠写 +2 在上、0 在下）→ `3+2/0` 的 0 是下偏差，不是尾巴
_RE_DOWN_ZERO = re.compile(r"^(0(?:\.0+)?)(?![.\d])")
_RE_TAIL = re.compile(r"^(.*)$")

# 后缀里出现即视为"结构要素"，不影响数值
_TAIL_MARKS = "▼▽(M)Ⓜ°'\"通孔两端"


class Fail(Exception):
    """FSM 在某状态失败；state 字段用于诊断（哪一步的语法不成立）。"""

    def __init__(self, state, msg=""):
        self.state = state
        super().__init__("%s: %s" % (state, msg))


# ---------------------------------------------------------------- 容器剥离

def _strip_anchor(s):
    """剥掉开头的锚点（▽ 及其误读、⊕ 等），返回 (rest, anchor_dict)。"""
    s = (s or "").strip()
    s = s.replace("　", " ")
    anchor = {"symbol": None, "code": None}
    changed = True
    while changed and s:
        changed = False
        # 1) `▽` 类符号
        for ch in _WELD:
            if s.startswith(ch):
                anchor["symbol"] = "▽"
                s = s[1:].lstrip()
                changed = True
                break
        if changed:
            continue
        # 2) 纯字母误读（W/V/Y 紧跟数字或 Ø 时才当锚点，避免吃掉真字母）
        if len(s) >= 2 and s[0] in _WELD_OCR and \
                (s[1].isdigit() or s[1] in "[" + _DIA_CHARS + "R" + _WELD + " "):
            anchor["symbol"] = "▽"
            s = s[1:].lstrip()
            changed = True
            continue
        # 3) 形位符号
        for sym in _FORM_SYMBOLS:
            if s.startswith(sym):
                anchor["symbol"] = sym
                s = s[1:].lstrip()
                changed = True
                break
        if changed:
            continue
        # 4) 容器内的方括号编号 `[12]` / `（12）`
        m = re.match(r"^[\[\(【]\s*(\d{1,2})\s*[\]\)】]", s)
        if m:
            anchor["code"] = m.group(1)
            s = s[m.end():].lstrip()
            changed = True
            continue
        # 5) 三角后紧跟的裸编号（图上 `▽12按扭` 这类，编号在括号外）
        if anchor["symbol"] == "▽" and anchor["code"] is None:
            m = re.match(r"^(\d{1,2})(?=[^\d.]|$)", s)
            if m:
                rest = s[m.end():].lstrip()   # 编号与尺寸之间常有空格（`12 6-∅7±0.1`）
                # 只有"编号 + 结构起点（Ø/R/数字）"才吃。**不能吃 `N-`**：
                # `▽10-5.5±0.1` 的 10 是"10 处"，`▽2-Ø2.4±0.1` 的 2 是"2 处"。
                # 踩过：原实现带 `rest.startswith("-")`，把这两条的 count 当编号吃掉，
                # 剩下 `-5.5±0.1` 直接 FSM 失败（2026-12-08 自测）。
                if rest and not rest.startswith(("-", "/", "~")) and \
                        (rest[0] in _DIA_CHARS + "R□M" or rest[0].isdigit()):
                    anchor["code"] = m.group(1)
                    s = rest.lstrip()
                    changed = True
        # 5b) 编号后带斜杠、斜杠后没有 `-`：`27/32.7±0.2`（图上三角里 27，外面 32.7±0.2）。
        #     不能按分数处理——分数是"两个整数的比"（3/8），分母带小数就不是分数。
        if anchor["code"] is None:
            m = re.match(r"^(\d{1,2})/(?=\d{1,3}\.\d+\s*[±+])", s)
            if m and int(m.group(1)) <= 60:
                anchor["code"] = m.group(1)
                s = s[m.end():].lstrip()
                changed = True
                continue

        # 6) 没有 ▽ 符号时也可能残留编号：`12 6-∅7±0.1`（▽ 丢了，12 是三角里的编号）。
        #    判据要严：编号 ≤30（焊缝编号范围）+ 后面紧跟"数量-尺寸"形态，
        #    否则会把 `5 10-3.5`（两个真标注）剥错。
        if anchor["symbol"] is None and anchor["code"] is None:
            # 两种形态：编号 + `数量-尺寸`（`12 6-∅7±0.1`）、编号 + 浮点尺寸（`26 10.1±0.2`）。
            # 编号上限 60：批次2 实测焊缝编号 1/3/8/9/11/12/16/20/21/24/26/27/32。
            m = re.match(r"^(\d{1,2})\s{1,3}(?=(?:\d{1,3}\s*[-×xX]\s*[ØφΦø∅⌀R□M]?\d"
                         r"|\d{1,3}\.\d+\s*[±+]))", s)
            if m and int(m.group(1)) <= 60:
                anchor["code"] = m.group(1)
                s = s[m.end():].lstrip()
                changed = True
    return s, anchor


# ---------------------------------------------------------------- P1：形位框抽值
# M50 实测：形位框 `⊕Ø0.4 A B C` 被 OCR 读成一行时，噪声夹在符号与数值之间
# （`⊕00.4ABC`、`⊕10.4ABC`）或数值重复（`0.40.4`）。FSM 的 FORM 分支只认"符号紧跟
# 干净数字"，于是全变成 value=None。这里在 FSM 之前保守规整：只能唯一确定一个数时才改写。
_FORM_RE0 = re.compile("^([\u2295\u2337\u25CE\u22A5\u2225\u2220\u2333\u2322\u23E5\u25CB\u233D\u2197\u25B1\u25A1])\\s*[\u00F8\u03C6\u2300]\\s*(\\d+(?:\\.\\d+)?)\\s*([A-Z]?(?:\\s*[A-Z](?:\\(M\\))?)*)$")
_FORM_LEAD_NOISE = re.compile(
    r"^([\u2295\u2337\u25CE\u22A5\u2225\u2220\u2333\u2322\u23E5\u25CB\u233D\u2197\u25B1\u25A1])\s*"
    r"(?:[0OQo\u25CB\u00F8\u03C6\u2300]\s*)?"          # Ø 被读成 0/O，或 Ø+多余 0
    r"([1Iil]?\d+(?:\.\d+)?)"                              # 数值（允许夹一个前导 1/I 噪声）
    r"\s*([A-Z]?(?:\s*[A-Z](?:\(M\))?)*)$"
)
_FORM_DUP_VALUE = re.compile(
    r"^([\u2295\u2337\u25CE\u22A5\u2225\u2220\u2333\u2322\u23E5\u25CB\u233D\u2197\u25B1\u25A1])\s*"
    r"(\d+(?:\.\d+)?)(?:\s*\2)+\s*"
    r"([A-Z]?(?:\s*[A-Z](?:\(M\))?)*)$"
)


def rescue_form_text(s):
    """形位框一行串 → 规整成 `⊕0.4 A B C`；救不了原样返回（不造数据）。"""
    if not s:
        return s
    t = s.strip()
    def _fix(m):
        sym, num = m.group(1), m.group(2)
        if len(num) > 1 and num[0] == "0" and num[1] != ".":     # ⊕0Ø04/⊕00.4 类多余前导0
            num = num.lstrip("0") or "0"
        return sym + num
    _t2 = _FORM_LEAD_NOISE.sub(_fix, t)
    m0 = _FORM_RE0.match(_t2)
    if m0 and (m0.group(3) or "").strip():
        return "%s%s %s" % (m0.group(1), m0.group(2), m0.group(3).strip())
    m = _FORM_DUP_VALUE.match(t)
    if m:
        return "%s%s %s" % (m.group(1), m.group(2), m.group(3).strip())
    m = _FORM_LEAD_NOISE.match(t)
    if not m:
        return s
    sym, val, tail = m.group(1), m.group(2), (m.group(3) or "").strip()
    if tail and not re.search(r"[A-Z](\(M\))?$", tail):        # 尾巴不像基准字母 → 不救
        return s
    return "%s%s%s" % (sym, val, (" " + tail) if tail else "")


# ---------------------------------------------------------------- 有限状态机

def parse(text, require_shape=False):
    # P2 A8：`10 15±0.3` → 只解析首段，尾段经 p2_glued_tail 交调用方补成第二条
    try:
        import p2_hardspots as _p2
        _sp = _p2.split_glued_dims((text or "").strip())
        if len(_sp) > 1:
            _r = _parse_impl(_sp[0], require_shape)
            _r["p2_glued_tail"] = _sp[1]
            _r["p2_glued_from"] = text
            return _r
    except Exception:
        pass
    return _parse_impl(text, require_shape)


def _parse_impl(text, require_shape=False):
    """把一个标注字符串走一遍 FSM。

    状态：ANCHOR → COUNT → SHAPE → NUM → TOL → TAIL
    任一步失败抛 Fail（返回 ok=False + fail_state），不做"猜"。

    require_shape=True 时，没有 Ø/R/□/M 的裸数字仍算 `lin`（默认 False 表示接受）。
    """
    raw = text
    out = {"raw": raw, "ok": False, "fail_state": None,
           "anchor": {"symbol": None, "code": None},
           "count": None, "shape": None, "nominal": None,
           "tol": {"mode": None, "sym": None, "up": None, "down": None},
           "form": None, "tail": "", "kind": None}
    s = (text or "").strip()
    if not s:
        out["fail_state"] = "ANCHOR"
        return out

    s = rescue_form_text(s)   # P1：形位框一行串规整（非形位符号开头原样返回）
    state = "ANCHOR"
    try:
        # ---- ANCHOR ----
        s, anchor = _strip_anchor(s)
        out["anchor"] = anchor

        # ---- 特判：倒角 `C1` / 粗糙度 `Ra3.2` / 角度 `45°` ----
        # 这三种没有计数/直径结构，放在 FSM 前面直接认出，避免被当 "lin"。
        state = "PREFIX"
        m = re.match(r"^C\s*(\d+(?:\.\d+)?)$", s, re.I)
        if m:
            out["kind"] = "chamfer"
            out["nominal"] = float(m.group(1))
            out["ok"] = True
            return out
        m = re.match(r"^Ra\s*(\d+(?:\.\d+)?)", s, re.I)
        if m:
            out["kind"] = "rough"
            out["nominal"] = float(m.group(1))
            out["ok"] = True
            return out

        # ---- FORM（形位公差：符号 + 数值 + 基准序列）----
        if anchor["symbol"] in _FORM_SYMBOLS:
            state = "FORM"
            _rest = s.lstrip(_DIA_CHARS + " ")
            m = _RE_NUM.match(_rest)
            if not m:
                # 只有符号、没有数值：这是形位框的**符号格**（`⊕` 单独一条，
                # M50 p1 实测 domain=other/OCR_NOISE 就是这么来的）。
                # 不能判失败——它证明"这里是形位框"，是组装的关键锚点。
                out["form"] = {"symbol": anchor["symbol"],
                               "name": _FORM_SYMBOLS[anchor["symbol"]],
                               "value": None, "datums": [], "mmc": []}
                out["kind"] = "form"
                out["ok"] = True
                out["solo_symbol"] = True
                return out
            value = float(m.group(0))
            rest = _rest[m.end():]
            datums, mmc = [], []
            for tok in re.findall(r"[A-Z]|\(M\)|Ⓜ", rest):
                if tok in ("(M)", "Ⓜ"):
                    # `A B C(M)` 的 M 是**最后一个基准**的最大实体要求，不是新增一格
                    if mmc:
                        mmc[-1] = True
                    continue
                if "A" <= tok <= "Z":
                    datums.append(tok)
                    mmc.append(False)
            out["form"] = {"symbol": anchor["symbol"],
                           "name": _FORM_SYMBOLS[anchor["symbol"]],
                           "value": value, "datums": datums, "mmc": mmc}
            out["nominal"] = value
            out["kind"] = "form"
            out["ok"] = True
            return out

        # P2 A6（2026-12-09 新基线）：必须在 _RE_COUNT 匹配**之后**判——
        # `10-3.5` 也能被 _RE_COUNT 吃掉（10 当处数），所以这里看"剥出来的余串"：
        # 余串是裸数且原帖处数>50 不合理（如 3.5 处）→ 判范围；余串带 Ø/R/M/± 才是真处数。
        _mc_a6 = _RE_COUNT.match(s)
        if _mc_a6 is not None and "." in s[_mc_a6.end():] and s[_mc_a6.end():].strip().replace(".","",1).isdigit():
            # P2 A6：`10-3.5` → 范围（图纸不会写"3.5 处"）。`176-07`、`2-5` 整数交回基线处数逻辑。
            out["ok"] = True; out["kind"] = "range"; out["range"] = s
            out["nominal"] = float(s[_mc_a6.end():]); out["p2_a6"] = "range_bare_decimal"
            return out
        # ---- COUNT ----
        state = "COUNT"
        # `N/M-` 有两种含义，必须靠"后面跟不跟 Ø"区分：
        #   `3/8-Ø5.8±0.2` → 分数规格（英寸螺纹），frac="3/8"
        #   `3/4-5.2±0.1`  → 编号 3 + 数量 4（图上三角里印 3、外面写 4-5.2），
        #                    应剥成 code=3, count=4（M50 p1 实测，原实现按分数处理，
        #                    于是这条永远对不上 `4-5.2±0.1`）
        mf = _RE_FRACTION.match(s)
        frac = None
        if mf:
            _after = s[mf.end():].lstrip()
            _is_spec = bool(_after) and _after[0] in _DIA_CHARS + "R□M"
            if _is_spec:
                frac = mf.group(0).rstrip("- ").strip()
                s = s[mf.end():]
            else:
                mm = re.match(r"^(\d{1,2})/(\d{1,3})\s*[-]\s*", s)
                if mm and int(mm.group(1)) <= 60:
                    anchor["code"] = anchor["code"] or mm.group(1)
                    # 分母就是"处数"：`3/4-5.2` = 编号3 的 4 处 5.2
                    out["_count_from_frac"] = int(mm.group(2))
                    s = s[mm.end():].lstrip()
        mc = _RE_COUNT.match(s)
        if mc:
            cnt = int(mc.group(1))
            rest = s[mc.end():]
            # `2-6` 是"2 处 6mm"；但 `176-07` 里的 176 是污染（图纸上没有 176 处孔）。
            # 上限取 50：批次2 实测最大处数 30（"安装孔共9处"、"6 处"、"10 处"）。
            if cnt <= 50 and rest and (rest[0] in _DIA_CHARS + "R□MS" or rest[0].isdigit()):
                out["count"] = cnt
                s = rest.lstrip()
        if out.get("_count_from_frac") and not out["count"]:
            out["count"] = out["_count_from_frac"]

        # ---- SHAPE ----
        state = "SHAPE"
        for tok, name in _SHAPE_TOKENS:
            if s.startswith(tok) or (tok in "R" and s.startswith("R") and
                                     len(s) > 1 and (s[1].isdigit() or s[1] == ".")):
                out["shape"] = name
                s = s[len(tok):].lstrip()
                break
        if out["shape"] is None:
            s = s.lstrip(_DIA_CHARS + " ")

        # ---- NUM ----
        state = "NUM"
        m = _RE_NUM.match(s)
        if not m:
            # 没有数字：可能是区间 `6~15` 或纯基准字母 `A`
            if re.match(r"^\d+\s*[~～\-]\s*\d+", s):
                out["kind"] = "range"
                out["nominal"] = None
                out["ok"] = True
                out["tail"] = s
                return out
            if re.match(r"^[A-Z]$", s.strip()):
                out["kind"] = "datum"
                out["form"] = {"symbol": None, "name": "基准", "value": None,
                               "datums": [s.strip()], "mmc": [False]}
                out["ok"] = True
                return out
            raise Fail(state, "缺名义值")
        nominal = float(m.group(0))
        s = s[m.end():].lstrip()

        # ---- TOL ----
        state = "TOL"
        # 上下偏差的两种写法：`+0.6/-0`（图上）、`+0.6-0`（OCR 常丢斜杠）
        ms = _RE_SYM.match(s)
        if ms:
            out["tol"] = {"mode": "sym", "sym": float(ms.group(1)),
                          "up": None, "down": None}
            s = s[ms.end():].lstrip()
        else:
            mu = _RE_UP.match(s)
            if mu:
                up = float(mu.group(1))
                s2 = s[mu.end():].lstrip()
                had_slash = bool(re.match(r"^[/／]", s2))
                s2 = s2.lstrip("/／").lstrip()      # `/` 是上下偏差的分隔符
                md = _RE_DOWN.match(s2)
                if not md and had_slash:
                    # `3+2/0`：显式斜杠后的裸 0 是下偏差（= 0），不是尾巴
                    md = _RE_DOWN_ZERO.match(s2)
                if md:
                    out["tol"] = {"mode": "asym", "sym": None,
                                  "up": up, "down": float(md.group(1))}
                    s = s2[md.end():].lstrip()
                else:
                    # 只有 +a（对称缺省为 -a 的同值，仍记 one）
                    out["tol"] = {"mode": "one", "sym": None, "up": up, "down": None}
                    s = s2
            else:
                md = _RE_DOWN.match(s)
                if md:
                    out["tol"] = {"mode": "one", "sym": None,
                                  "up": None, "down": float(md.group(1))}
                    s = s[md.end():].lstrip()

        # ---- TAIL ----
        state = "TAIL"
        out["tail"] = s.strip()
        out["nominal"] = nominal
        out["frac"] = frac
        out["ok"] = True

    except Fail as e:
        out["fail_state"] = e.state
        return out

    # ---- 特判：区间 `6~15` 与角度 `45°` ----
    # `6~15` 走 FSM 会把 6 当名义值、`~15` 当尾巴 —— 那是错的，它是**公差表档位**，
    # 不是尺寸。`45°` 是角度，不是线性长度。两者都在这里改判（2026-12-08 自测发现）。
    tl = (out.get("tail") or "").lstrip()
    if tl.startswith(("~", "～")):
        out["kind"] = "range"
        out["nominal"] = None
        out["nominal_lo"] = None
        m = re.match(r"^[~～]\s*(\d+(?:\.\d+)?)", tl)
        if m:
            out["nominal_hi"] = float(m.group(1))
        # 反解 lo（`6~15` 的 lo 在 NUM 里）
        out["nominal_lo"] = out.get("nominal")
        out["nominal"] = None
        return out
    if tl.startswith("°"):
        out["kind"] = "angle"
        out["tail"] = tl.lstrip("°").strip()
        return out

    # ---- 分类（kind 用"结构组合"命名，便于统计）----
    parts = []
    if out.get("frac"):
        parts.append("frac")          # `3/8-` 是规格，不是处数
    elif out["count"]:
        parts.append("count")
    if out["shape"]:
        parts.append(out["shape"])
    tol_mode = out["tol"]["mode"]
    if tol_mode == "sym":
        parts.append("sym")
    elif tol_mode == "asym":
        parts.append("asym")
    elif tol_mode == "one":
        parts.append("one")
    if not parts:
        parts = ["lin"]
    out["kind"] = "_".join(parts)
    return out


def domain_of(text):
    """按语法判域（比字符串形态判据准）。

    `crosscheck.domain_of` 用字符形态分域，对"数量前缀 + 直径"这种形态判不准：
    `2-Ø2.4±0.1` 被判成 `other`（M50 p2 实测），于是这条标注**不进尺寸域**、
    不参与公差对账、也不算交付尺寸——但图上它就是一条尺寸。
    这里用解析结果判：能解析出名义值就是 dimension，形位框是 form_tol。

    返回 None 表示"语法判不了"，调用方回落原判据。
    """
    # ---- 形态守卫（2026-12-09）----
    # `parse` 只吃**开头数字**，尾巴不参与判 kind；于是下面这些形态被判成 lin、
    # 拿 nom=开头数字 → 误进 dimension 域，把 cc 已判对的域覆盖掉：
    #   `1:4`（比例，cc=scale）→ dimension；`2026.10.20`（日期，cc=date）→ dimension；
    #   `1、`（序号，cc=other）、`8x`/`5x`（数量前缀碎片，cc=other）→ dimension。
    # 实测 7 个需求共 316 条"放行了却没解析出名义值"，主因就是这里。
    # 这些形态**无歧义**，语法层不该争域 → 返回 None，让 cc 的正确判定留下。
    _t = (text or "").strip()
    if re.match(r"^\d+\s*[:：]\s*\d+$", _t):                 # 1:4 比例
        return None
    if re.match(r"^\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}$", _t):   # 2026.10.20 日期
        return None
    if re.match(r"^\d+\s*[、.。]$", _t):                      # 1、 序号
        return None
    if re.match(r"^\d+(?:\.\d+)?\s*[x×]$", _t):              # 8x / 5x 数量前缀
        return None
    # 基准字母 + 序号（`B1`/`A1`/`D5`/`E2`）：工程图基准框/视图标记的写法，
    # **不可能是一条尺寸**（尺寸不会只有"字母+序号"而没有小数/公差）。
    # 2026-12-09：7 个需求共 ~100 条这类项被判进 dimension 且 mode=none，污染域统计。
    # 刻意**排除 C**：`C1`/`C2` 是倒角标注（1×45°），是尺寸，不能判成基准。
    if re.match(r"^[ABDEFGHabdefgh]\d{1,2}$", _t):
        return "datum"

    # ---- 形态守卫（2026-12-11 轮次 17）----
    # 全批实测：`dimension` 域里有 **59 条含中文的技术要求**、1 条图幅页码、若干材料代号，
    # 全部"放行"（AUTO_PASS/ACCEPT，不占 review）却**进了交付尺寸列表** ——
    # 因为不占队列，这个问题一直没被指标发现。
    # 根因：上面的守卫只挡 `1、`（顿号**结尾**），没挡 `11、切面垂直`（序号+顿号+文字）。
    #
    # 含汉字的一定不是尺寸标注：尺寸只由 数字 / Ø / ± / 公差 / 字母代号 组成。
    if re.search(r"[\u4e00-\u9fa5]", _t):
        return None
    # 图幅页码：`1 of 1` / `2 of 4`（Sheet 2 of 4 被拆散成一格）
    if re.match(r"^\d+\s*(?:of|OF)\s*\d+$", _t):
        return None
    # 材料牌号：`F22D0.6` / `ADC12` —— 开头那个数不是主值（F22 是牌号，D0.6 才是厚度）
    if re.match(r"^[A-Z]\d+[A-Z]", _t):
        return None
    # 整数 + 单/双字母后缀（`1B`）：基准或视图标记。尺寸必有小数/公差/Ø/处数，
    # 不会"只有整数加一个字母"。**刻意不挡带小数的**（`0.2M` 是 MMC 尺寸，合法）。
    if re.match(r"^\d{1,3}[A-Z]{1,2}$", _t):
        return None

    p = parse(text)
    if not p.get("ok"):
        return None
    k = p["kind"]
    if k == "form":
        return "form_tol"       # 含"只有符号没数值"的孤符号（形位框的符号格）
    if k == "datum":
        return "datum"
    if k == "range":
        return "range"
    if k == "rough":
        return "rough"
    if p["nominal"] is None:
        return None
    # 尾巴里出现 ≥2 个大写字母 = 基准序列（`40.6ABMCM` 这种把形位框读成一行）
    # → 是形位框内容，不是尺寸。不争 dimension 域，避免污染尺寸统计。
    # **但要排除图号/零件号**：`111A00939-0101A` 也有 3 个字母，它既不是尺寸
    # 也不是形位框（M50 p1 实测被这条误判成 form_tol 混进 12 条里）。
    if len(re.findall(r"[A-Z]", p.get("tail") or "")) >= 2:
        if re.search(r"\d{3,}", text or ""):
            return None
        return "form_tol"
    ok, _why = legal(p)
    if not ok:
        return None          # 形态非法 → 不争域，交给原判据/人工
    # 只有公差、没有名义值的不是 dimension（legal 已挡，这里双保险）
    return "dimension"


# ---------------------------------------------------------------- 合法性与归一

def legal(p):
    """形态是否**合法**（能不能当作一条标注入库）。返回 (bool, reason)。

    判据全部来自 2026-12-08 M50 实图上的污染样本：

    | 样本 | 为什么不合法 |
    |---|---|
    | `+0.6`、`-0.1` | 只有公差、没有名义值（是被拆散的碎片） |
    | `84-7.2±0.1`、`176-07±0.1` | 已经吃成 `one`（单边偏差），尾巴里又留着 `±0.1` —— **一条标注不会同时有两种公差写法**，说明名义值被污染（`8`+`4-7.2`、`12`+`6-Ø7`） |
    | `8/4-7.2±0.1` | 分数规格分子 ≥ 分母（`3/8` 合法、`8/4` 不合法） |
    | `xxx-` 且处数 > 50 | 图上没有 50 处以上的孔/槽 |
    """
    if not p or not p.get("ok"):
        return False, "parse_fail"
    if p["kind"] in ("range", "datum", "rough", "chamfer", "angle"):
        return True, ""
    if p["nominal"] is None:
        return False, "no_nominal"
    tl = (p.get("tail") or "").lstrip()
    if p["tol"]["mode"] in ("one", "asym") and tl.startswith(("±", "+", "−", "-")):
        return False, "conflict_tol_in_tail"
    fr = p.get("frac")
    if fr and "/" in fr:
        a, b = fr.split("/")[:2]
        try:
            if float(a) >= float(b):
                return False, "bad_fraction"
        except ValueError:
            pass
    if p.get("count") and p["count"] > 50:
        return False, "count_too_large"
    return True, ""


_SHAPE_RENDER = {"dia": "Ø", "rad": "R", "sq": "□", "thr": "M"}


def render(p):
    """把解析结构写回规范串（用于 chosen 落地）。"""
    if not p or not p.get("ok"):
        return None
    kind = p["kind"]
    if kind == "range":
        lo, hi = p.get("nominal_lo"), p.get("nominal_hi")
        if lo is None or hi is None:
            return None
        return "%g~%g" % (lo, hi)
    if kind == "datum" and p.get("form"):
        return "".join(p["form"]["datums"])
    if kind in ("rough", "chamfer", "angle"):
        return p["raw"]
    if p.get("form"):
        # 形位框不做重建：value 在解析时被 float 化，Ø 前缀丢了，
        # 重建会把 `⊕0.4` 变成 `⊕Ø0.4`（图上有的带 Ø 有的不带）。
        # 形位框由符号通道产出，本来就是规范串，原样返回。
        return p.get("raw")
    out = ""
    if p.get("frac"):
        out += p["frac"] + "-"
    elif p.get("count"):
        out += "%d-" % p["count"]
    if p.get("shape"):
        out += _SHAPE_RENDER.get(p["shape"], "")
    out += "%g" % p["nominal"]
    t = p["tol"]
    if t["mode"] == "sym":
        out += "±%g" % t["sym"]
    elif t["mode"] == "asym":
        # 必须输出 ASCII `-`：U+2212（−）看着一样，但 `output_contract.parse_dimension`
        # 的正则只认 `[-−]` 之外的路径，实测 `9.5+0.3/−0.1` 因此被判 mode=none、
        # nominal=None（M50 p2 实测）。
        out += "+%g/-%g" % (t["up"], t["down"])
    elif t["mode"] == "one":
        out += ("+%g" % t["up"]) if t["up"] is not None else ("-%g" % t["down"])
    return out


def normalize(text, keep_tail=False):
    """把一条读数归一成规范串（去锚点、统一符号），非法则返回 None。

    `V∅5.2±0.1` → `Ø5.2±0.1`（V 是 ▽ 的误读）
    `105.2±0.1` → `105.2±0.1`（本身合法，但形态弱；是否采信交给 reconcile）
    """
    p = parse(text)
    ok, _why = legal(p)
    if not ok:
        return None
    if p["kind"] == "form" or p["kind"] in ("range", "datum", "rough", "chamfer", "angle"):
        return render(p) or text
    return render(p)


# ---------------------------------------------------------------- 消歧（容器 code 约束）

def _value_of(text):
    """取一条候选的 (nominal, 数值原文)，用于比较。"""
    p = parse(text)
    if not p["ok"] or p["nominal"] is None:
        return None
    return p["nominal"]


def reconcile(cands, code=None, prefer_anchor=False):
    """多引擎候选 + 容器 code → 选一条（确定性，不用模型）。

    规则（按优先级，都是 M50 实测逼出来的）：
    R1. **前缀=code 的候选不可信**：容器三角里是 `1`，`105.2` 的首位也是 1 →
        说明 OCR 把 code 拼进了名义值。把"去掉 code 后能被另一候选解释"的判为污染。
    R2. 形态更"合法"的优先：带 Ø/R/± 的候选 > 裸数字（裸数字丢了结构）。
    R3. 数量前缀与"处数"一致：`6-Ø7` 的 6 是数量，若候选给出 `176-07`，
        其首位 1 是 code、次位 7≠6 → 判污染。
    R4. 平票时取"数值最小合理"的（污梁总是把数字变大：5.2→105.2、7→176）。

    返回 (best_text, reason)。
    """
    if not cands:
        return None, "no_candidate"
    scored = []
    for c in cands:
        p = parse(c)
        if not p["ok"] or p["nominal"] is None:
            continue
        score = 0
        why = []
        if p["shape"]:
            score += 3
            why.append("has_shape")
        if p["tol"]["mode"]:
            score += 2
            why.append("has_tol")
        if p["count"]:
            score += 1
            why.append("has_count")
        # R1：容器 code 出现在名义值首位且去掉后数值完全不同 → 污染
        if code:
            raw_num = re.match(r"^\D*(\d+(?:\.\d+)?)", c)
            if raw_num:
                numtxt = raw_num.group(1)
                if numtxt.startswith(code) and len(numtxt) > len(code):
                    score -= 5
                    why.append("code_pollution")
                if abs(p["nominal"] - float(code)) < 1e-9:
                    score -= 5
                    why.append("nominal_equals_code")
        # R4：同一个特征，污梁通常让数值变大（5.2→105.2）
        scored.append((score, -p["nominal"], c, "+".join(why) or "plain"))
    if not scored:
        return None, "no_parsable"
    scored.sort(key=lambda t: (-t[0], -t[1]))
    best = scored[0]
    return best[2], "%s(score=%d)" % (best[3], best[0])


# ---------------------------------------------------------------- 按格/按处聚合

def _adjacent(a, b, gap):
    """两框是否"同一处标注"的相邻片断。

    不能用中心距离：`6-Ø7` 宽 95px，中心离相邻的 `±0.1` 有 80px，
    但它俩就是同一条标注（2026-12-08 单测：gap=70 时被拆成 2 组）。
    正确判据是 **bbox 间隙**：垂直有重叠且水平间隙 < gap，或反过来。
    """
    import math
    hx = min(a[2], b[2]) - max(a[0], b[0])      # >0 重叠，<0 间隙
    vy = min(a[3], b[3]) - max(a[1], b[1])
    if vy > 0 and hx > -gap:
        return True
    if hx > 0 and vy > -gap:
        return True
    ca = ((a[0] + a[2]) / 2.0, (a[1] + a[3]) / 2.0)
    cb = ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)
    return math.hypot(ca[0] - cb[0], ca[1] - cb[1]) <= gap


def unit_of(entries, gap=70):
    """把同一处标注被拆开的散条目聚成一个"标注单元"。

    entries: [{"bbox":[x0,y0,x1,y1], "token":str, ...}]
    返回 [{"bbox":..., "tokens":[...], "parsed":{...}|None, "kind":...}]
    """
    import math
    pts = []
    for e in entries:
        b = e.get("bbox") or [0, 0, 0, 0]
        if not b or len(b) < 4 or b[2] <= b[0]:
            continue
        pts.append({"bbox": b, "cx": (b[0] + b[2]) / 2.0, "cy": (b[1] + b[3]) / 2.0,
                    "token": e.get("token") or ""})
    groups = []
    for p in pts:
        hit = None
        for g in groups:
            if any(_adjacent(p["bbox"], q["bbox"], gap) for q in g):
                hit = g
                break
        if hit is None:
            groups.append([p])
        else:
            hit.append(p)

    out = []
    for g in groups:
        xs = [p["bbox"][0] for p in g] + [p["bbox"][2] for p in g]
        ys = [p["bbox"][1] for p in g] + [p["bbox"][3] for p in g]
        # 单元文本：按 x 再 y 排序拼接（同处标注的读序）
        toks = [p["token"] for p in sorted(g, key=lambda q: (round(q["bbox"][1] / 30), q["bbox"][0]))]
        joined = "".join(t.replace(" ", "") for t in toks)
        parsed = parse(joined)
        if not parsed["ok"]:
            # 整体拼不起来 → 逐条试，取最完整的那条
            best, bp = None, None
            for t in toks:
                q = parse(t)
                if q["ok"] and q["nominal"] is not None:
                    if bp is None or _richness(q) > _richness(bp):
                        best, bp = t, q
            parsed = bp or parsed
            joined = best or joined
        out.append({"bbox": [min(xs), min(ys), max(xs), max(ys)],
                    "tokens": toks, "text": joined,
                    "parsed": parsed if parsed["ok"] else None,
                    "kind": parsed.get("kind") if parsed["ok"] else None})
    return out


def _richness(p):
    """一个解析结果"结构完整度"打分（用于在一处标注的多个候选里挑）。"""
    s = 0
    if p["shape"]:
        s += 3
    if p["tol"]["mode"]:
        s += 2
    if p["count"]:
        s += 1
    if p.get("form"):
        s += 4
    return s


# ---------------------------------------------------------------- 形态清单（自检用）

KINDS = [
    "lin", "lin_sym", "lin_asym", "lin_one", "dia", "dia_sym", "rad",
    "count_dia_sym", "count_lin_sym", "thr", "form", "datum", "rough",
    "range", "angle", "chamfer", "weld_prefix",
]


# ---------------------------------------------------------------- 同处多读的主从关系

def _bare_number(p):
    """是不是"裸数字"：没有任何结构要素（无 count/shape/tol/form）。"""
    if not p or not p.get("ok"):
        return False
    return (p.get("count") is None and p.get("shape") is None
            and p["tol"]["mode"] is None and not p.get("form"))


def has_structure(p):
    """能不能当"主条目"：形态合法 + 不是裸数字。

    `176-07±0.1` 有 tol 字段（kind=one），按"有 tol 就是有结构"会把它当主，
    把真正读对的 `6-∅7±0.1` 判成从——方向反了（2026-12-08 实测）。
    所以主条目必须**先合法**。
    """
    if not p or not p.get("ok"):
        return False
    if not legal(p)[0]:
        return False
    return not _bare_number(p)


def link_same_place(items, iou_min=0.30):
    """同位置、文本不兼容的多条读数 → 建"主/从"关系（不改值、不并簇）。

    ## 为什么需要这一步

    `crosscheck._cluster` 有一条纪律：**文本毫无关系时不许并簇**（防"相邻两个不同
    标注被并成一簇"造成假冲突，实测 9 例）。这条纪律是对的，但代价是：
    **错读永远无法被别人纠正**。

    M50 p1 实测两例：
    | paddle | hunyuan | IoU | 后果 |
    |---|---|---|---|
    | `4520.1`（bbox 1588,480-1650,718） | `5.2±0.1`（1602,490-1639,629） | 0.59 | 两条都 SINGLE、都进人工，错的也交付 |
    | `1030.1`（2083,854-2136,1110） | `10-3.5±0.1`（2092,861-2129,997） | 0.62 | 同上 |

    正确做法不是"并簇"（会改投票、破坏纪律），而是**标主从**：
    结构完整的那条当"主"，裸数字当"从"（`dup_of` 指向主）。
    人工只看主条目，交付也只出主条目——但原始读数一条不删，可溯源。

    ## 判据（三条同时满足，宁严勿宽）

    1. 位置高度重叠：IoU ≥ 0.30（实测竖排 token 与横排的 IoU 只有 0.35~0.37：
       竖排 bbox 窄而高、横排宽而扁，IoU 天然偏低）；
    2. 一方是**裸数字**（无 count/shape/tol/form），另一方有结构；
    3. 两个数值**量级差 ≥ 8 倍**（`4520.1` vs `5.2` = 869 倍、`1030.1` vs `3.5` = 294 倍）——
       这个条件把"两个真不同但挨得近的标注"（如 `12` 与 `1.2`）也挡掉；
    4. 两个数值**不同**（相同就是写法差异，R4 已处理，不该抢）。

    返回被标为"从"的条目数。
    """
    def _iou(a, b):
        x0, y0 = max(a[0], b[0]), max(a[1], b[1])
        x1, y1 = min(a[2], b[2]), min(a[3], b[3])
        if x1 <= x0 or y1 <= y0:
            return 0.0
        inter = (x1 - x0) * (y1 - y0)
        ua = ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)
        return inter / max(1e-6, ua)

    n = 0
    parsed = {}
    for i, it in enumerate(items):
        parsed[i] = parse(it.get("token") or "")
    for i, it in enumerate(items):
        pi = parsed[i]
        # "从"的判据是"**自己不是结构完整的**"，而不是"必须是裸数字"：
        # `176-07±0.1` 有 tol 字段（kind=one）却不是合法形态，
        # 按裸数字判会把它跳过，于是真的读对的 `6-Ø7±0.1` 反而没人认领
        # （2026-12-08 实测：归一成功但主从没触发）。
        # 自己结构完整就不让位 —— 但**单边偏差除外**：`5+0.3` 是合法形态，
        # 可它比同处的 `9.5+0.3/-0.1`（上下偏差）少一半信息，且数值还错（9.5→5）。
        # 单边偏差在图纸上应该总能找到对应的一侧公差，找不到才留给自己。
        if has_structure(pi) and pi["tol"]["mode"] != "one":
            continue
        bi = it.get("bbox") or [0, 0, 0, 0]
        if not bi or bi[2] <= bi[0]:
            continue
        best, best_iou = None, 0.0
        for j, jt in enumerate(items):
            if i == j:
                continue
            pj = parsed[j]
            if not has_structure(pj):
                continue                  # 对方必须合法且有结构
            bj = jt.get("bbox") or [0, 0, 0, 0]
            if not bj or bj[2] <= bj[0]:
                continue
            v = _iou(bi, bj)
            # "单边 vs 上下偏差"这类形态证据很强，位置容差可以放宽到 0.7×iou_min：
            # `5+0.3`(1090,622-1185,671) 与 `9.5+0.3/-0.1`(981,632-1179,689) 的 IoU 只有 0.28，
            # 按 0.30 会漏掉（M50 p2 实测）。
            # 我这一侧是单边偏差、对方是上下偏差 → 形态证据强，容差放宽
            _weak = (pi["tol"]["mode"] == "one" and parsed[j]["tol"]["mode"] == "asym")
            if v < (iou_min * 0.7 if _weak else iou_min):
                continue
            vi, vj = pi.get("nominal"), pj.get("nominal")
            if vi is None or vj is None or min(abs(vi), abs(vj)) < 1e-9:
                continue
            ratio = max(abs(vi), abs(vj)) / min(abs(vi), abs(vj))
            # 两条路可以"让位"：
            #   a) 量级差 ≥8 倍（`4520.1` vs `5.2`）—— 明显是拼接污染；
            #   b) 我这侧是**单边偏差**、对方是**上下偏差**（`5+0.3` vs `9.5+0.3/-0.1`）
            #      —— 同一处不可能既有单边又有上下偏差，后者信息更完整；数值还得不同。
            #   c) 数值相同、但我这边**没有公差**而对方有
            #      （`32.70.2` vs `32.7±0.2`：paddle 把 ± 吃掉了，只剩裸值）。
            #      同一处不可能有两条同值标注，所以这是"公差丢失"而不是"两个标注"。
            if abs(abs(vi) - abs(vj)) < 1e-6:
                if pi["tol"]["mode"] is None and pj["tol"]["mode"] is not None:
                    v = max(v, iou_min)     # 同值场景位置证据已足够，不再加严
                else:
                    continue
            else:
                _tol_weak = pi["tol"]["mode"] == "one"
                _tol_strong = pj["tol"]["mode"] == "asym"
                if ratio < 8.0 and not (_tol_weak and _tol_strong and ratio > 1.2):
                    continue
            if v > best_iou:
                best, best_iou = j, v
        if best is not None:
            # **不许写 `"#%d" % best`（列表索引）**：`link_same_place` 在 crosscheck 之前跑，
            # 而 crosscheck 末尾有 `items.sort()`，索引会全变 —— 实测 6 条 dup_of 因此指到了自己
            # （`I0087` 的 dup_of 是 `#87`），全部 review_required=False 被静默放行。
            # 正解：存**对象 id**（sort 不改变对象身份），由 output_contract 在 id 分配完后解析。
            # 注意：索引也不行 —— `link_same_place` 在 crosscheck.sort() **之前**跑，
            # 而 build 收到的是排序后的列表，索引同样错位（第一版改 `_dup_idx` 就栽在这）。
            it["_dup_objid"] = id(items[best])
            it.pop("dup_of", None)
            it.pop("_dup_idx", None)
            it["review_required"] = False
            it["supersede_reason"] = "同处主从：%s（IoU=%.2f）有完整结构，本条约读数视为污染" \
                                     % (items[best].get("token"), best_iou)
            n += 1
    return n


# ---------------------------------------------------------------- token 归一

def normalize_tokens(items, skip_forms=True):
    """把读数按语法重写成规范串（剥掉容器编号、统一 Ø、补全数量前缀）。

    ## 为什么必须在链路里做

    OCR 会把"容器编号 + 尺寸"拼成一个数：
    | 引擎原始读数 | 图上真值 | 拼成了什么 |
    |---|---|---|
    | `3/4-5.2±0.1` | `4-5.2±0.1` | 编号 3 被当成分数分子 |
    | `9/10-3.5±0.1` | `10-3.5±0.1` | 编号 9 被当分子 |
    | `12 6-∅7±0.1` | `6-Ø7±0.1` | 编号 12 粘在数量前缀前 |
    | `4520.1` | （同处另有 `4-5.2±0.1`） | 编号+数量+尺寸全糊在一起 |

    前三条语法层能**完整还原**（parse 出 code/count/shape/sym，再 render 回去）。
    第四条还原不了（信息已丢），由 `link_same_place` 标主从处理。

    ## 只动"剥掉了容器编号"的条目（这条是安全边界）

    初版按"归一后更短"就替换，把技术要求整条毁了：
    `6.韦伯硬度≥12°` → parse 出名义值 6、尾巴是中文 → render 成 `6`，
    长度变短于是被替换 —— **一条技术要求变成一条尺寸**（离线实测 5 条）。
    `2026.11.10`（日期）→ `2026.11`、`96（h）`（硬度值）→ `96` 同样会被误改。

    所以判据收紧成：**必须解析出容器编号（anchor.code）才归一**。
    这类条目才真正是"编号被拼进尺寸"（`3/4-5.2`、`12 6-∅7`、`9/10-3.5`），
    其余一律不动。`skip_forms=True` 时跳过形位框。
    """
    n = 0
    for it in items:
        tok = (it.get("token") or "").strip()
        if not tok:
            continue
        if skip_forms and (it.get("domain") == "form_tol" or it.get("form")):
            continue
        p = parse(tok)
        if not p.get("ok"):
            continue
        ok, _why = legal(p)
        if not ok:
            continue
        if not p.get("anchor", {}).get("code"):
            continue                   # 没剥到编号 → 不是污染，不做任何改写
        new = render(p)
        if not new or new == tok:
            continue
        it["superseded_token"] = tok
        it["token"] = new
        _d = domain_of(new)
        if _d:
            it["domain"] = _d
        n += 1
    return n
