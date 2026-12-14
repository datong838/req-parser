# -*- coding: utf-8 -*-
"""container_sym.py — 标注「容器符号」唯一口径（P0-1，2026-12-09 演练驱动新增）。

为什么要有这个模块（M50 / G68 实测证据）：
    `src/repair.py` 的 R1_去前导箭头 字符集里含 `▽△`，命中即 **删掉**；
    `src/output_contract.parse_dimension` 又用 `^[V△▲]` 把前导标记剥掉后递归。
    结果是图纸上的**容器符号被当成可丢弃的装饰**：

      M50 p1 #1  `[1]Ø5.2±0.1`  → `105.2±0.1`   （▽ 三角里的序号 1 被拼进名义值）
      M50 p1 #4  `[12]6-Ø7±0.1` → `176-07±0.1` （同上，12 粘到 6-Ø7 前面）
      M50 p1 #12 `⊕φ0.4 A B C`  → 裸 `0.4`      （形位框 ⊕ 与基准 A B C 全丢）
      M50 p2 #4  `▽2-φ2.4±0.1`  → `2-02.4±0.1`  （▽ 丢 + Ø 读成 0，两连击）

    而 `annot_grammar._strip_anchor` 里**本来就有完整的容器模型**（symbol + code），
    问题出在 token 流进 grammar **之前**就被 repair / parse_dimension 拆成了残骸。
    本模块把「哪些字符是容器、容器里的内容怎么切」收成一处唯一事实，
    repair 与 output_contract 都改调这里，杜绝两边各写一份字符集再打架。

纪律（对齐感知层 v2 定稿 §3.1 准绳 5「实体识别 ≠ 属性认定」）：
    - 本模块**只做切割与归类**，不判通孔/盲孔、不认公差等级、不下任何结论；
    - 容器里的数字一律记 `code`（符号参数），**永远不进 nominal**；
    - 形位公差框整体（符号 + 数值 + 基准序列）绑成一个单元，交 grammar 判 domain，
      本模块不把它拆成散 token 去污染 dimension 域；
    - 纯函数、确定性、不依赖模型。

用法：
    from container_sym import split_container, CONTAINER_CHARS
    head, rest, info = split_container("[12]6-Ø7±0.1")
    # head='[12]'  rest='6-Ø7±0.1'  info={'symbol':'▽','code':'12','kind':'weld'}
"""
import re

# ---------------------------------------------------------------- 字符表

# 焊接/关键尺寸锚点：图形上是倒三角，OCR 常见误读形态全收进来。
# ⚠ 注意与旧 repair.R1 的区别：**这里收进来是为了「切开并记住」，不是为了删掉**。
_WELD_CHARS = "▽▼∇∨√△▵"

# 形位公差符号（框格首格）。⊕ 是同轴度/位置度的常见 OCR 落点，真值可能是 ⌖◎⊥∥∠⏥ 等。
#
# 2026-12-14：改从**国标知识库**取（GB/T 1182-2018 表1）。原来这里写死 9 个字符，
# tol_conform 那边写死另一组 9 个（含 ⊚ 不含 ⏥○），**两份还不一致**。
# 知识库是单一数据源，新增/改符号时各层自动跟着变。
# 兜底表保留：知识库缺失时链路不停摆。
_FORM_CHARS_FALLBACK = "⊕⌖◎⊥∥∠⏥□○"


def _load_form_chars():
    """知识库形位符号 ∪ 本层 OCR 落点。

    兜底表里的 `□` / `⊚` 不在国标（是 OCR 误读时常见的写法），
    但本层是用来判「框格首格是不是形位符号」的，这些误读形态必须能认。
    所以是**并集**，不是替换。
    """
    chars = set(_FORM_CHARS_FALLBACK)
    try:
        from kb import get_kb
        from kb.semantic import _frame_symbols
        s = _frame_symbols(get_kb())
        if s:
            chars |= set(s)
    except Exception:
        pass
    return "".join(sorted(chars))


_FORM_CHARS = _load_form_chars()

# 上述两类合流 —— repair 层判「前导是不是容器」只准查这张表，不许再另写字面量。
CONTAINER_CHARS = _WELD_CHARS + _FORM_CHARS

# 直径类前缀（与 annot_grammar 同口径）
_DIA_CHARS = "φ∅ØΦø⌀"

# 纯字母误读（三角被读成 W/V/Y/F）。**只在紧跟下面这些字符时才当三角**，
# 否则会把真字母吃掉（`Valve` / `V型槽` 不许动首字母）。
# 这条口径抄自 `annot_grammar._strip_anchor` 第 2 条 —— 2026-12-10 实测：
# P0-1 把容器切分收进本模块时漏了 `V`，M50 `V∅5.2±0.1` 于是解析不出名义值
# （`parse_dimension` 走 `split_container` → 只剩 `V∅5.2±0.1` 原样），
# 导致 `geom_authority._num` 拿不到 5.2 → 数模 Ø5.2 绑不上 → C013 消失 → golden 掉一条。
_WELD_OCR = "WVYF"
# ⚠ 刻意比 annot_grammar._strip_anchor 更窄：**只认后面紧跟 Ø 类符号或 `[` 的**。
# 理由：本模块的 rest 会直接进 `parse_dimension`，剥成裸数字就会被当成一条尺寸读数
# （`F20` 是焊接代号，剥完剩 `20` → 凭空多一条名义值 20）。grammar 那边不需要这个限制，
# 因为它剥完还要求 rest 能走完 FSM，裸数字走不通。
_RE_WELD_OCR = re.compile(r"^[" + _WELD_OCR + r"](?=\s*[\[" + _DIA_CHARS + r"R])")

# 容器里的编号：`[12]` / `（3）` / `【20】`。≤2 位，超出多半是别的東西。
_RE_BRACKET_CODE = re.compile(r"^[\[\(【〈]\s*(\d{1,2})\s*[\]\)】〉]")

# 三角/形位框后紧跟的「裸编号」：`▽12按扭`、`▽10-5.5±0.1` 里的 10 是处数不是编号，
# 所以只在「编号 + 非 `-` 起点」时吃，口径与 annot_grammar._strip_anchor 第 5 条一致。
_RE_BARE_CODE = re.compile(r"^(\d{1,2})(?=[^\d.\-/~]|$)")

# 形位公差框尾巴的基准序列：`A B C` / `ABC` / `A B C(M)` / `(M)` / `Ⓜ`
_RE_DATUM_TAIL = re.compile(r"^\s*[（(]?\s*[A-Z](?:\s*(?:\([MmⓂ]\))?\s*[A-Z]){0,4}\s*(?:\([MmⓂ]\))?\s*[)）]?\s*$")

# 形位框整体：`⊕` + 可选 φ + 数值 + 可选公差 + 可选基准序列（用 search，允许前面已剥掉符号）
_RE_FORM_FRAME = re.compile(
    r"^(?P<sym>[" + _FORM_CHARS + r"])\s*"
    r"(?P<body>[φ∅ØΦø⌀]?\s*\d+(?:\.\d+)?(?:\s*[±+\-]\s*\d+(?:\.\d+)?)?)"
    r"(?:\s+(?P<datum>[A-Z](?:\s*(?:\([MmⓂ]\))?\s*[A-Z]){0,4}\s*(?:\([MmⓂ]\))?))?\s*$"
)


# ---------------------------------------------------------------- 判定

def is_container_char(ch):
    """单字符是不是容器符号。"""
    return bool(ch) and ch in CONTAINER_CHARS


def is_weld_char(ch):
    return bool(ch) and ch in _WELD_CHARS


def is_form_char(ch):
    return bool(ch) and ch in _FORM_CHARS


def looks_like_form_frame(text):
    """整串是不是一个「形位公差框」单元（`⊕φ0.4 A B C` / `⊥0.6 A`）。"""
    return bool(_RE_FORM_FRAME.match((text or "").strip()))


# ---------------------------------------------------------------- 切割

def split_container(text):
    """把前导容器从 token 里切出来。

    返回 ``(head, rest, info)``：
      head — 被切走的前导原文（含符号与方括号编号），无则空串
      rest — 剩余待解析串（**绝不含容器编号**）
      info — {"symbol": "▽"|"⊕"|None, "code": "12"|None,
              "kind": "weld"|"form"|None, "datum": "A B C"|None}

    设计要点：
      1. 连续多个容器符号（`▽▽[0.1]0.5`）循环剥，symbol 记最后一个有意义的；
      2. 方括号编号优先于裸编号，且**剥出来就不再回灌数值**；
      3. 形位框若整串就是框本身（含基准尾），标记 kind=form，**rest 只给数值部分**
         （符号/基准进 info）；原实现把整串回灌导致调用方解析失败（2026-12-09 修）；
      4. 不抛异常、不改数字语义，纯切割。
    """
    s = (text or "").strip().replace("　", " ")
    info = {"symbol": None, "code": None, "kind": None, "datum": None}
    head_parts = []

    # 整串就是形位框 → 不切，标记后原样交出去
    mfrm = _RE_FORM_FRAME.match(s)
    if mfrm:
        info["symbol"] = mfrm.group("sym")
        info["kind"] = "form"
        info["datum"] = (mfrm.group("datum") or "").strip() or None
        # 2026-12-09 修：原实现 return "", s, info（整串回灌），
        # 调用方 parse_dimension 还要靠 rest 解析数值，拿回整串必然失败
        # （G68 `⊕Ø0.5 A B C D(M)` → nominal=None）。rest 只给数值部分。
        return "", (mfrm.group("body") or "").strip(), info

    changed = True
    while changed and s:
        changed = False
        # 1) 容器符号（可连续多个）
        if s and is_container_char(s[0]):
            ch = s[0]
            info["symbol"] = "▽" if is_weld_char(ch) else ch
            info["kind"] = "weld" if is_weld_char(ch) else "form"
            head_parts.append(ch)
            s = s[1:].lstrip()
            changed = True
            continue
        # 1b) 三角被读成纯字母 W/V/Y/F（`V∅5.2±0.1`）——只在紧跟数字/Ø/[ 时认，
        #     否则 `Valve` 首字母会被吃掉（口径同 annot_grammar._strip_anchor 第 2 条）
        if s and _RE_WELD_OCR.match(s):
            info["symbol"] = "▽"
            info["kind"] = "weld"
            head_parts.append(s[0])
            s = s[1:].lstrip()
            changed = True
            continue
        # 2) 方括号编号（必须在符号之后、尺寸之前）
        mb = _RE_BRACKET_CODE.match(s)
        if mb and info["kind"] == "weld":
            info["code"] = mb.group(1)
            head_parts.append(mb.group(0))
            s = s[mb.end():].lstrip()
            changed = True
            continue
        # 3) 三角后的裸编号（`▽12 6-Ø7`），严口径：后面不能是 `-/~/数字.`
        if info["kind"] == "weld" and info["code"] is None:
            mb2 = _RE_BARE_CODE.match(s)
            if mb2:
                rest_probe = s[mb2.end():].lstrip()
                if rest_probe and not rest_probe.startswith(("-", "/", "~")) and \
                        (rest_probe[0].isdigit() or rest_probe[0] in "φ∅ØΦø⌀R□M"):
                    info["code"] = mb2.group(1)
                    head_parts.append(mb2.group(1))
                    s = rest_probe
                    changed = True

    # 形位框但前面还粘了别的（极少见）：把基准尾从 rest 里摘出来单独记
    if info["kind"] == "form" and info["datum"] is None:
        md = re.search(r"\s+([A-Z](?:\s*(?:\([MmⓂ]\))?\s*[A-Z]){0,4}\s*(?:\([MmⓂ]\))?)\s*$", s)
        if md and _RE_DATUM_TAIL.match(md.group(1)):
            info["datum"] = md.group(1).strip()
            s = s[:md.start()].strip()

    return "".join(head_parts), s, info


def strip_leading_container(text):
    """只切前导、不整串匹配形位框的精简版（repair 层用，避免改形位框本体）。

    返回 ``(rest, info)``。与 split_container 的差别：整串形位框时**也照样切掉首符号**，
    因为 repair 是逐 token 规则层，保留原串交给 grammar 反而会绕过 repair 的其它规则。
    """
    s = (text or "").strip()
    info = {"symbol": None, "code": None, "kind": None}
    if s and is_container_char(s[0]):
        ch = s[0]
        info["symbol"] = "▽" if is_weld_char(ch) else ch
        info["kind"] = "weld" if is_weld_char(ch) else "form"
        s = s[1:].lstrip()
    elif s and _RE_WELD_OCR.match(s):
        # 三角被读成 W/V/Y/F，口径同 split_container 的 1b
        info["symbol"] = "▽"
        info["kind"] = "weld"
        s = s[1:].lstrip()
    mb = _RE_BRACKET_CODE.match(s)
    if mb and info["kind"] == "weld":
        info["code"] = mb.group(1)
        s = s[mb.end():].lstrip()
    return s, info


# ---------------------------------------------------------------- 噪声判定（P0-4 配套）

def is_bare_zero_junk(token, nominal=None):
    """裸 `0` / `00` / `0.` 这类「尺寸线端点被读成字」的判废口径。

    G68 汇总实测：`#33 0`、`#35 0`、`#44 0`、`#72 0` 一连串裸 0 占着 dimension 域，
    全是箭头和尺寸线端点。判据刻意收窄——**只有**无符号、无公差、名义值就是 0
    才判废；`0.5`、`0.2` 这种纯小数绝不能误伤。
    """
    t = (token or "").strip()
    if nominal is None:
        nom = t
    else:
        nom = str(nominal)
    nom = nom.strip().lstrip("φ∅ØΦø⌀Rr")
    if nom in ("0", "00", "0.", ""):
        # 原串里必须真的没有符号/公差，避免把 "φ0.5" 之类误杀
        if not re.search(r"[±+\-/%]", t) and not re.search(r"\d\.\d", t):
            return True
    return False


_RE_DUP_DIGIT = re.compile(r"^(\d)\1{2,}$")   # 222 / 333 / 1111


def is_dup_digit_junk(token):
    """`222` / `333` 这类同一数字连打 ≥3 次（G68 汇总 #65/#66/#71，焊接三角序号粘连）。

    只判「纯重复数字、无符号无小数点」，`1000`（真值）不会被误伤——因为 1/0 不是同一数字连打。
    ⚠ `888` 理论上可能是真值，但工程图上 3 位同数字尺寸极罕见，判废后进 NOISE 桶
    （**记录不删除**，与 repair 模块「判废不是丢弃」一致），人工一眼可捞回。
    """
    t = (token or "").strip()
    return bool(_RE_DUP_DIGIT.match(t))
