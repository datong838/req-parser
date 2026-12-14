# -*- coding: utf-8 -*-
"""lexicon.py — 词表的唯一编译点（阈值之外的另一类"外部知识"）。

为什么要单独一个模块
--------------------
热处理词、表面结构正则、形位公差符号，`cov_check`（判定"图上有几处"）和
`feature_extract`（真正去抽）都要用。两处各写一份，迟早出现
"检查器认为有 6 处、提取器按 5 个词去找"这种**判据与实现不同源**的错——
那种错在报告里表现为"明明有却报漏"。

所以：词表放 `config/lexicon.json`，编译只在这里做一次，两边 import 同一个对象。
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import settings as _settings

LEX = _settings.lexicon()

HEAT_TERMS = list(LEX.get("heat_terms") or [])
# 用 alternation 而不是逐词 search：一次扫描，且顺序由词表决定（确定性）
HEAT_RE = re.compile("|".join(re.escape(t) for t in HEAT_TERMS)) if HEAT_TERMS \
    else re.compile(r"(?!x)x")

RA_RE = re.compile(LEX.get("surface_mark_pattern") or r"Ra\s*\d", re.I)

GT_SYMBOLS = "".join(LEX.get("gt_symbols") or [])


def _with_kb_symbols(s):
    """config/lexicon.json 的 gt_symbols ∪ 国标知识库的形位符号。

    2026-12-14：词表也有一份形位符号（14 个，GB/T 1182 表1 十四类）。
    知识库那份含别名（▱ ⊙ ◯ …）。`cov_check` 拿它判「图上有几处」，
    只认 14 个会漏掉 OCR 写成 ▱/⊚/◯ 的那些。**并集**而不是替换 ——
    配置是用户可改的保留项。
    """
    chars = set(s or "")
    try:
        from kb import get_kb
        from kb.semantic import _frame_symbols
        k = _frame_symbols(get_kb())
        if k:
            chars |= set(k)
    except Exception:
        pass
    return "".join(sorted(chars))


GT_SYMBOLS = _with_kb_symbols(GT_SYMBOLS)

TYPO_MAP = dict(LEX.get("heat_typo_map") or {})

# 材料牌号前缀（AL6063-T6 的 AL、SUS304 的 SUS、Q235B 的 Q……）。
# 编译点也在这里：spec_agree 与任何材料识别都 import 同一份（判据与实现同源）。
MATERIAL_PREFIXES = [x for x in (LEX.get("material_prefixes") or [])
                     if isinstance(x, str) and x]
# 45 钢的边界（2026-11-26 实测三处踩坑，全在这一行正则上）：
#   ① '45-60' 的头部 45：负前瞻 (?![...]) 正确排除
#   ② '30-45' 的尾部 45：后面无字符，前瞻通过 → 误抓（组2 实测假材料）
#      修法：加负回顾 (?<!...)，区间两端都排
#   ③ '0.45' 的小数 45：前后断言都不含 '.' → 误抓
#      修法：两个断言都加 '.'
#   ④ 'ST279'（色板编号）：T2 在前缀表里，子串 T279 被匹配。修法：前缀分支的
#      回顾断言也加字母——但中文不算（"材料AL6063" 的 AL 前是中文，必须能匹配）。
#      全字母排除曾把前缀类全杀（AL6063-T6/Q235B/SUS304 全空，实测抓到）——
#      [A-Za-z] 恰好只排 ASCII 字母，中文不受影响，正好是想要的。
RE_MAT = re.compile(
    r"(?<![.\-~0-9A-Za-z])((?:%s)\s*\d{1,4}(?:-?[A-Z0-9]{1,4})?|40Cr|"
    r"(?<![.\-~0-9])45(?![.\-~0-9]))"
    % "|".join(sorted(MATERIAL_PREFIXES, key=len, reverse=True))
) if MATERIAL_PREFIXES else re.compile(r"(?!x)x")


def typo_hint(text):
    """图上写法与规范术语不一致时，返回一句"哪个词、应为哪个"的说明。"""
    hits = []
    for wrong, right in TYPO_MAP.items():
        if wrong and wrong in (text or "") and right not in (text or ""):
            hits.append("「%s」→「%s」" % (wrong, right))
    return ("图上原文写作 %s，与规范术语不一致——按原文保留，不代客户纠错"
            % "、".join(hits)) if hits else ""
