# -*- coding: utf-8 -*-
"""normalize.py — 符号域与数值归一（三票互证前统一口径）。

背景：三引擎会把同一个值读出不同形态：
  Ø48 / Φ48 / φ48 / %%C48 → 统一 φ48
  0 与 O 混淆（OCR 常错）、1 与 l、全角半角
不归一，三票制会误判"不一致"（其实一致）或漏判"不一致"（其实不同）。

归一函数都是**纯函数、确定性**，无随机、无模型。
"""
import re
import unicodedata

# 直径符号的各种形态 → 规范 φ
_PHI_VARIANTS = {
    "Ø", "Φ", "ø", "ϕ", "∅", "⌀",  # ⌀ 是真正的直径符号 U+2300
    "φ",  # 规范形（保留）
}

# 度数、正负号变体
_DEGREE_VARIANTS = {"°", "º", "˚"}
_PLUSMINUS = {"±", "﹢﹣"}


def normalize_symbols(text):
    """符号域统一：直径/度数/正负 + 全角→半角 + 去空白。纯文本，不动数字语义。"""
    if not text:
        return ""
    t = text
    # LaTeX 形式先还原（2026-12-07 实测：L2 会直接吐 `$6-\phi 8.5 \pm 0.1$`，
    # 不还原则契约里存的是字面量 "\phi"/"\pm"，符号域判定（直径/公差）全部失效，
    # 召回对账也把它们算成"未读到"）
    t = re.sub(r"\\[pP]hi\b|\\varnothing\b|\\emptyset\b", "φ", t)
    t = re.sub(r"\\pm\b", "±", t)
    t = re.sub(r"\\times\b", "×", t)
    t = re.sub(r"\\circ\b", "°", t)
    t = re.sub(r"\\[dt]frac\b", "", t)
    t = t.replace("$", "")
    # 直径符号 → φ（U+03C6 小写 phi，项目规范）
    t = re.sub(r"[ØΦøϕ∅⌀φ]", "φ", t)
    # 度数 → °
    t = re.sub(r"[º˚]", "°", t)
    # 全角数字/字母/符号 → 半角
    t = unicodedata.normalize("NFKC", t)
    # VLM 常把 ∅ 读成 V（实测：V6.2±0.1 实为 ∅6.2±0.1）。
    # 只在**纯尺寸形态**下替换：V + 数字(可带小数/公差)，其余（如 VW416）不动。
    t = re.sub(r"^[Vv](?=\d+(?:\.\d+)?(?:±\d+(?:\.\d+)?)?$)", "φ", t)
    # 空白折叠
    t = " ".join(t.split())
    return t.strip()


def normalize_number(token_text):
    """从文本里提取数值核心：去掉单位/符号前缀后缀，保留数字+小数点+公差符号。

    例：φ48 → φ48（保留符号域）；48±0.05 → 48±0.05；R10 → R10；M6×1.0 → M6×1.0
    注意：本函数**只做归一不做语义解析**，语义交给 M6 的规则。
    """
    return normalize_symbols(token_text)


def confusable_flag(text):
    """标记可能的视觉混淆（供 suspect 规则用，不自动判定）。

    返回 {"has_o_like": bool, "has_1_like": bool, ...}
    """
    flags = {}
    flags["has_letter_O"] = bool(re.search(r"[O]", text))
    flags["has_digit_0"] = bool(re.search(r"0", text))
    flags["has_lower_l"] = bool(re.search(r"l", text))
    flags["has_digit_1"] = bool(re.search(r"1", text))
    flags["has_phi"] = "φ" in normalize_symbols(text)
    return flags


def dimension_key(text):
    """严格键：符号前缀 + 数字片段。用于**投票**（符号域不同 = 真冲突）。

    例：φ48 → ('φ48',)；48±0.05 → ('48','±0.05')；φ6.2±0.1 → ('φ6.2','±0.1')
    注意：无数字的纯文本（如"外管(L)"）返回空元组，调用方应改用 compare_key。
    """
    t = normalize_symbols(text)
    frags = re.findall(r"(?:φ|R|M|±|°)?\d+(?:\.\d+)?", t)
    # 正负号（2026-12-12 轮次 28）：
    #   之前正则只认 `φ|R|M|±|°` 前缀，`+` `-` 被丢掉 →
    #   `+0.1` / `-0.1` / `0.1` 全归成 ('0.1',)，`same_dimension` 判 True。
    #   而 `+0.1` 与 `-0.1` 是**相反的偏差方向**，实测 7 条 dimension 域条目
    #   靠这个误判被判「两家一致」→ ACCEPT 静默放行（`0.1`⇔`-0.1` ×4 等）。
    #
    #   **只对「以 +/- 开头」的 token 生效**：中间的 `-` 多数是分隔符，
    #   `6-5±0.15`（6 处 × 5±0.15）的 `-` 是处数、`GB/T 23263-2009` 是标准号分隔，
    #   一律当负号会把处数/编号读歪。
    if frags:
        head = t.lstrip()
        if head[:1] in ("+", "-") and frags[0][:1] not in ("+", "-", "±"):
            frags[0] = head[0] + frags[0]
    return tuple(frags)


def loose_key(text):
    """宽松键：只取数字片段，**忽略符号前缀**。用于**位置落地**（ground）。

    为什么宽松：VLM 常把 ∅ 读成 V/O，前缀不同但数值一致时仍应落到同一位置；
    符号域是否一致留给投票阶段用严格键判定（冲突即进复核）。
    例：'V6.2±0.1' 与 'φ6.2±0.1' → 都是 ('6.2','±0.1')
    """
    t = normalize_symbols(text)
    frags = re.findall(r"\d+(?:\.\d+)?", t)
    return tuple(frags)


def compare_key(text):
    """投票用键：有数字走严格键，无数字回落到归一文本（避免所有文字塌缩成同一键）。

    这是修过的 bug：dimension_key('外管(L)')==() 与 dimension_key('贴布')==()
    会被判为"一致"，导致完全不同的文字被误采信。
    """
    k = dimension_key(text)
    if k:
        return k
    return ("TXT", normalize_symbols(text).lower())


def same_dimension(a, b):
    """两个读法是否指向同一尺寸（数值+符号域一致，忽略单位/空白/全角）。

    例：same_dimension("φ48", "Ø48") == True；same_dimension("φ48", "φ480") == False
    """
    return dimension_key(a) == dimension_key(b)
