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

# R1 前导箭头/装饰字符（图纸尺寸前的 ∇/▶/→ 是引线箭头，不是内容）
_R1_LEAD_GLYPH = re.compile(r"^[∇▼▶►→▷△√金±Ω]+")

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


_RE_ONE_SIDED = re.compile(r"\d\s*[+＋]\s*\d+(?:\.\d+)?$")


def is_asymmetric_tolerance(text):
    """是否"单侧公差"（只有上偏差，如 792.2+0.6）。

    工程含义：多为上下叠写的非对称公差（+0.6 / -0），下偏差被叠写或漏读。
    **不可**自动当 ± 处理；必须人工确认下偏差。
    """
    t = (text or "").strip()
    if not t or "±" in t:
        return False
    return bool(_RE_ONE_SIDED.search(t))


def plausibility(text):
    """判定 token 是否"值得人工复核"。返回 {plausible, kind, reason}。

    仅用于**单源项**分流：不可信的碎片进噪声桶（记录不丢弃），
    可疑但像真值的进人工队列。
    """
    t = (text or "").strip()
    if not t:
        return {"plausible": False, "kind": "空", "reason": "空串"}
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
