# -*- coding: utf-8 -*-
"""repair.py — L1 读数的规则修复与可信性判定（M7 rule 后端的前置层）。

为什么需要（实测依据，2026-11-25）：
  单源 131 项里 58 项是"碎片/畸形"，L1 置信中位数仍是 1.00 —— **模型对垃圾也很自信**，
  置信度救不了。但碎片高度模式化，可用确定性规则修复或判废：

    '7.9++0.1' / '17.9+0.1'  → 7.9±0.1     （± 丢/重）
    '04.2±0.1'               → φ4.2±0.1    （∅ 读成 0）
    '金3.90.2'               → 3.9±0.2     （箭头 ∇ 变成汉字 + ± 丢）
    '8一3.20'                → 8-3.2±0.1   （破折号读成"一"）
    '.90.2' / '√'            → 判废（不可修复碎片）

设计原则：
  1. **修复必须留痕**：返回 applied 规则名，原文保留在 token.repair_from
  2. **修复不等于采信**：修复后的符号域仍可能不确定 → 交给 crosscheck 判 SYMBOL_SUSPECT
  3. **判废不是丢弃**：不可修复的碎片进 NOISE 桶（记录+计数），不进人工队列
     —— 人工复核时间是最稀缺资源，不能拿去核 '.' 和 '√'
  4. 一切纯函数、确定性、可单测
"""
import re

# ---- 可修复模式（每条都有对应测试）----

# R1 前导**纯装饰**字符（引线箭头 ▶/→/▷ 与误读字 金/Ω）。
# ⚠ P0-1（2026-12-09，M50 p1 #1/#4/#12 实测）：**容器符号 ▽△⊕ 已移出本字符集**。
#    它们是容器不是装饰——`▽[1]Ø5.2±0.1` 里的 ▽ 和三角序号 1 一旦被删，
#    剩下的 `105.2±0.1` 会把序号拼进名义值（实测就是这么错的）。
#    现在改由 container_sym.strip_leading_container() 切开并记进 anchor，
#    本正则只负责那些确实毫无语义的引线箭头。
_R1_LEAD_GLYPH = re.compile(r"^[▶►→▷金Ω]+")

# 容器符号交给专门模块（唯一口径，别在别处再写字面量）
try:
    import container_sym  # noqa: E402  (src 已入 sys.path)
except Exception:  # pragma: no cover —— 单测直 imp 时兜底
    container_sym = None

# R2 破折号/中文"一"当作连接符（8一3.2 → 8-3.2）
_R2_DASH = re.compile(r"(?<=\d)\s*[一—–－]\s*(?=\d)")

# R3 重复公差符号（++ → ±；±± → ±）
_R3_DOUBLE_PM = re.compile(r"[+＋]{2,}|±[±+＋]+")

# R4 直径符号读成 0：形如 "04.2±0.1" / "048" —— 仅当紧跟数字且整体像尺寸
_R4_ZERO_PHI = re.compile(r"^0(?=\d+(?:\.\d+)?(?:[±+\-]\d+(?:\.\d+)?)?$)")

# R6 ± 被读成 0：3.90.2 → 3.9±0.2；4.20.1 → 4.2±0.1；10.90.2 → 10.9±0.2
# 形态特征：<数值> + "0" + ".公差"（公差必须是小数，避免误伤 3.20 这类真值）
_R6_PM_ZERO = re.compile(r"^(\d+(?:\.\d+)?)0(\.\d+)$")


def repair(text):
    """对单个 token 文本做规则修复。返回 (new_text, applied_rules)。

    applied_rules 为空表示未改动。修复后仍需 normalize/compare。
    """
    if not text:
        return text, []
    t = text.strip()
    rules = []

    # ---- P0-1：先切容器（▽/⊕ + 三角编号），切出来的东西记进 rules 留痕，绝不静默删 ----
    if container_sym is not None:
        _t2, _info = container_sym.strip_leading_container(t)
        if _info.get("symbol"):
            t = _t2
            rules.append("R1b_容器剥离:%s" % _info["symbol"])
            if _info.get("code"):
                rules.append("R1c_容器编号留存:%s" % _info["code"])  # 编号进 code，不进数值
        # 形位框整串（⊕φ0.4 A B C）：剥掉首符号后剩下的 φ0.4 A B C 交给 grammar 当单元，
        # 这里不再动数字，避免 R4/R6 在基准字母上乱猜。

    m = _R1_LEAD_GLYPH.match(t)
    if m and m.end() < len(t):
        t = t[m.end():]
        rules.append("R1_去前导箭头")

    if _R2_DASH.search(t):
        t = _R2_DASH.sub("-", t)
        rules.append("R2_破折号归位")

    if _R3_DOUBLE_PM.search(t):
        t = _R3_DOUBLE_PM.sub("±", t)
        rules.append("R3_公差符号去重")
    # 【已删除 R3b：单正号 ≠ ±】
    # 实测反例（2026-11-25 肉眼核对）：图纸 `792.2 +0.6/-0` 是**上下叠写的非对称公差**，
    # 早期把 "+0.6" 臆断成 "±0.6" → 凭空造出对称公差，属数据失真。
    # 单侧公差必须保留原形，并标记为"需人工补下偏差"（见 is_asymmetric_tolerance）。

    if _R4_ZERO_PHI.match(t):
        t = "φ" + t[1:]
        rules.append("R4_零补为直径")

    m6 = _R6_PM_ZERO.match(t)
    if m6:
        # "3.90.2" = "3.9" + (丢失的 ±) + "0.2"；那个 0 是公差前导零，必须保留
        t = "%s±0%s" % (m6.group(1), m6.group(2))
        rules.append("R6_零补为公差")

    # ---- P0-2（2026-12-09，M50 p2 #4 `2-φ2.4`→`2-02.4`、p1 #4 `176-07±0.1`、#2 `4520.1` 实测）
    # R4 只认 `^0\d`，像 `176-07`、`2-02.4`、`4520.1` 里那个「Ø 读成 0」根本够不着，
    # 于是 `02.4` 当作名义值进了契约。这里统一补一道**前导零归约**：
    #   · 数字段（含被 - / 数量前缀隔开的段）出现前导 0 → 删掉（`02.4`→`2.4`）
    #   · 纯小数 `0.5` / `0.2` 的位值零**不动**
    #   · 只改"零"，不猜"这是不是 φ"——φ 还原交给 parse_dimension 的符号域（C021 同款纪律）
    # 件号/图号（含字母且数字段≥4位，如 26111A00263-01）整体跳过——那是编号不是尺寸
    if not (_RE_PARTNO.match(t) if t[:1].isalnum() else False) or not any(c.isalpha() for c in t):
        t, _n = _RE_LEAD_ZERO.subn("", t)
        if _n:
            rules.append("R7_前导零归约")

    # R6 曾把 `4520.1`（竖排 `4-5.2±0.1` 被压扁）凭空补成 `452±0.1`——造出了图上没有的公差。
    # 归约后若形态仍不成立，就原样交下游判噪声，不再自作聪明补符号。
    return t.strip(), rules


# ---- 可信性判定（决定进人工队列还是噪声桶）----

_RE_DIM = re.compile(r"^[φR]?\d+(?:\.\d+)?(?:[±+\-]\d+(?:\.\d+)?)?(?:[A-Z]{0,2})$")
# 日期（标题栏常见 2026.11.12 / 2026-11-12 / 2026/11/12）
_RE_DATE = re.compile(r"^\d{4}[./\-]\d{1,2}[./\-]\d{1,2}$")
_RE_PARTNO = re.compile(r"^[0-9A-Z][0-9A-Z\-]{5,}$")
_RE_TEXT = re.compile(r"^[\u4e00-\u9fa5A-Za-z()（）\-\.\+ ]{2,}$")
_RE_SINGLE_LABEL = re.compile(r"^[A-Z\u4e00-\u9fa5]$")
# 单/双字母 + 数字的短代号：M6 螺纹、R5 圆角、C1 倒角、G1/2 管螺纹、2H 配合等级。
# 缺这条会掉进末尾的"无有效数字/文字"判废分支——实测 M6 被当成 OCR 碎片丢进噪声桶
# （2026-12-03 发现）。判废口径是"不像真值"，M6 是标准写法，必须放行。
_RE_CODE = re.compile(r"^(?:[A-Za-z]{1,2}\d{1,3}|\d{1,2}[A-Za-z]{1,2})$")


# P0-3（2026-12-09，M50 p1 #6 `855 +0.6/-0`、p2 #1 `0.5 +0.3/-0.1` 实测）：
#   旧正则只认「数字 + 单正号 + 数字$」，带 `/-0` 或 `/-0.1` 的**一条都匹配不上**，
#   于是 `855+0.6/-0` 走不进 asym 分支，名义值 855 被剥掉只剩 `+0.6`。
#   现在把可选的 `/ -下偏差` 尾巴吃进来，且 `/-0` 必须原样保留（不许当"没有下偏差"）。
_RE_ONE_SIDED = re.compile(
    r"\d\s*[+＋]\s*\d+(?:\.\d+)?\s*(?:[/／]\s*[-−－]\s*\d+(?:\.\d+)?)?$"
)

# P0-2：数字段前导零。`(?<![.\d])` 保证 `0.5` 的位值零、`1.05` 中间的零都不被动到；
# 匹配的是「零后面还有数字」的 0X / 0X.Y 形态（`02.4`→`2.4`、`07`→`7`、`4520.1` 里的 `0` 不动，
# 因为那个 0 前面是数字 2，被 `(?<![.\d])` 挡住——那种粘连交给 grammar 形态守卫判畸形）。
_RE_LEAD_ZERO = re.compile(r"(?<![.\d])0+(?=[1-9])")

# 上下偏差整体（含名义值）形态，供 is_asymmetric_tolerance 判「这是不是一对」
_RE_ASYM_PAIR = re.compile(
    r"\d+(?:\.\d+)?\s*[+＋]\s*\d+(?:\.\d+)?\s*[/／]\s*[-−－]\s*\d+(?:\.\d+)?"
)


def is_asymmetric_tolerance(text):
    """是否"非对称公差"（上下偏差 `+a/-b`，或只有上偏差 `+a`）。

    工程含义：多为上下叠写的非对称公差（+0.6 / -0）。
    **不可**自动当 ± 处理；`/-0` 也要原样留着（图上写了就是写了）。
    """
    t = (text or "").strip()
    if not t or "±" in t:
        return False
    return bool(_RE_ONE_SIDED.search(t) or _RE_ASYM_PAIR.search(t))


def split_asym(text):
    """把 `855 +0.6/-0` 拆成 (nominal, upper, lower)；不是上下偏差则返回 None。

    P0-3：拆出来的 lower 可能是字符串 `"0"`（图上就是 `/-0`），
    **绝不能**因为它是 0 就丢掉——丢了下游就分不清"图上写 -0"和"图上没写下偏差"。
    """
    t = (text or "").strip().replace("\u2212", "-").replace("\uff0d", "-").replace("／", "/")
    m = re.match(r"^([φ∅ØΦø⌀Rr]?\d+(?:\.\d+)?)\s*[+＋]\s*(\d+(?:\.\d+)?)"
                 r"(?:\s*/\s*[-−－]\s*(\d+(?:\.\d+)?))?\s*$", t)
    if not m:
        return None
    return m.group(1), "+" + m.group(2), ("-" + m.group(3) if m.group(3) is not None else None)


def plausibility(text):
    """判定 token 是否"值得人工复核"。返回 {plausible, kind, reason}。

    仅用于**单源项**分流：不可信的碎片进噪声桶（记录不丢弃），
    可疑但像真值的进人工队列。
    """
    t = (text or "").strip()
    if not t:
        return {"plausible": False, "kind": "空", "reason": "空串"}
    # P2（A7/C3，2026-12-09 新基线重做）：A7 提到 _RE_DIM 之前——`222` 在新基线里
    # 会被 _RE_DIM 当合法尺寸放行（旧 C023 只拦了 isdigit 之后的路径，实际拦不到）。
    # C3 只吃「多字母碎渣 OA/AO」和「无意义单汉字（称/号残渣）」，单大写基准字母 A/B 不碰。
    try:
        import p2_hardspots as _p2
        if _p2.is_repeat_run_noise(t):
            return {"plausible": False, "kind": "箭头碎片",
                    "reason": "P2_A7_同数字连打≥3(%s)" % t}
        if _p2.is_junk_fragment(t) and not _p2._RE_SINGLE_LABEL.match(t):
            return {"plausible": False, "kind": "OCR碎渣",
                    "reason": "P2_C3_无意义碎片(%s)" % t}
    except Exception:
        pass
    if _RE_DATE.match(t):
        return {"plausible": True, "kind": "日期", "reason": "日期形态（标题栏常见）"}
    if _RE_DIM.match(t):
        return {"plausible": True, "kind": "尺寸", "reason": "符合尺寸形态"}
    if _RE_PARTNO.match(t):
        return {"plausible": True, "kind": "编号", "reason": "符合料号/编号形态"}
    if _RE_TEXT.match(t):
        return {"plausible": True, "kind": "文字", "reason": "文字串"}
    # 含 ≥2 个汉字就是文字串（技术要求/NOTE 行）。
    # 上面 `_RE_TEXT` 的字符类没有中文标点，`不可刮手。`、`缺料、弯曲、变形。`
    # 这类**完整句子**会被末尾判废成"OCR 碎片"——实测 114 条噪声里 50 条是这种
    # 技术要求文本，标成碎片会让人（和下游）把需求条款当垃圾跳过。
    if len(re.findall(r"[\u4e00-\u9fa5]", t)) >= 2:
        return {"plausible": True, "kind": "文字", "reason": "含汉字的文本串（技术要求/NOTE）"}
    if _RE_SINGLE_LABEL.match(t):
        return {"plausible": True, "kind": "单字标注", "reason": "单字母/汉字（基准标注）"}
    if _RE_CODE.match(t):
        return {"plausible": True, "kind": "代号",
                "reason": "字母+数字短代号（螺纹/圆角/倒角/等级）"}
    # P0-4（G68 汇总 #33/#35/#44/#72 一连串裸 `0`，#65/#66/#71 `222`/`333` 实测）：
    # 旧代码 `t.isdigit()` 一律放行，箭头端点/尺寸线端点被读成的 `0` 全占着 dimension 域。
    # 现在：裸 0 → 噪声桶；同数字连打 ≥3 次 → 噪声桶；其余纯数字（序号/数量）仍保守放行。
    try:
        import container_sym as _cs
    except Exception:
        _cs = None
    if _cs is not None and _cs.is_bare_zero_junk(t):
        return {"plausible": False, "kind": "碎片",
                "reason": "C023 裸零（尺寸线/箭头端点误读，非尺寸）"}
    if _cs is not None and _cs.is_dup_digit_junk(t):
        return {"plausible": False, "kind": "碎片",
                "reason": "C023 同数字连打（疑似焊接三角序号粘连）"}
    if t.isdigit():
        return {"plausible": True, "kind": "数字", "reason": "纯数字（数量/序号存疑但可能是真值）"}
    # 孤立点开头/结尾（.90.2、4.2.）→ 明确碎片
    if t.startswith(".") or t.endswith("."):
        return {"plausible": False, "kind": "碎片", "reason": "孤立小数点，明确碎片"}
    # 含 ≥2 个数字但不符合标准形态（如 4.20.1 = 4.2±0.1 丢符号）
    # **保守放行**：宁可多一条人工项，也不把真值判成噪声（不丢弃原则）
    if sum(ch.isdigit() for ch in t) >= 2:
        return {"plausible": True, "kind": "疑似畸形",
                "reason": "含数字但形态异常（可能丢了符号），需人工确认"}
    # 其余：无数字、非文字、非标注 → OCR 碎片
    return {"plausible": False, "kind": "碎片", "reason": "不含任何有效数字/文字（疑似 OCR 碎片）"}


# ---------------- 印章/杂字识别（只打标签，不改裁决） ----------------


def _is_cjk_short(text, max_len=3):
    """纯 CJK 短串（无数字/字母），长度 ≤ max_len。"""
    t = (text or "").strip()
    if not t or len(t) > max_len:
        return False
    cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fa5")
    return cjk == len(t)


def _center(b):
    return ((float(b[0]) + float(b[2])) / 2.0, (float(b[1]) + float(b[3])) / 2.0)


def tag_seal_clusters(items, radius=160.0, min_cluster=4, max_len=3):
    """标记"疑似印章/杂字"簇：密集区域内 ≥min_cluster 个纯 CJK 短串。

    实测动机（2026-11-25 T01）：图上有盖章，OCR 读出一堆竖排单字
    '院/成/查/并/工力/透材/限月成' 与 'Administrator'（系统用户名），
    它们会挤占人工队列。**只打标签**（kind/noise_cluster），不改裁决状态，
    由复核界面单独分区，人工可一次判掉。

    返回打标签后的新列表（不改入参）。
    """
    idx = [i for i, it in enumerate(items)
           if _is_cjk_short(it.get("token", ""), max_len)]
    clusters = []
    for i in idx:
        ci = _center(items[i].get("bbox") or [0, 0, 0, 0])
        placed = False
        for c in clusters:
            dx = abs(ci[0] - c["cx"])
            dy = abs(ci[1] - c["cy"])
            if dx <= radius and dy <= radius:
                c["members"].append(i)
                c["cx"] = (c["cx"] * (len(c["members"]) - 1) + ci[0]) / len(c["members"])
                c["cy"] = (c["cy"] * (len(c["members"]) - 1) + ci[1]) / len(c["members"])
                placed = True
                break
        if not placed:
            clusters.append({"cx": ci[0], "cy": ci[1], "members": [i]})

    out = [dict(it) for it in items]
    for c in clusters:
        if len(c["members"]) >= min_cluster:
            for i in c["members"]:
                out[i]["noise_cluster"] = "seal"
                out[i]["kind"] = "印章杂字"
                out[i]["note"] = (out[i].get("note", "") +
                                  " ｜ 疑似印章/杂字（密集单字簇），建议忽略").strip()
    return out
