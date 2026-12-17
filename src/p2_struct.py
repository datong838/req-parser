# -*- coding: utf-8 -*-
"""p2_struct.py — 结构佐证收紧规则（C016 零件号/图号识别），从 p2_hardspots 拆出。

调用方：crosscheck._struct_usable（只收紧不放行）。函数体与拆分前逐字一致。
只依赖 p2_config，不 import 通道 / 路由 / 引擎 / 其它规则模块。
"""
import re

from p2_config import CFG


_RE_PARTNO_ALNUM = re.compile(r"^[0-9]{2,}[A-Za-z][0-9A-Za-z\-]{2,}$")   # 26111A00262-01


_RE_PARTNO_DIGITS = re.compile(r"^\d{5,}$")                                # 26111 这种截断位


_RE_PARTNO_MIXED = re.compile(r"^[0-9A-Za-z]{2,}-[0-9]{2,}$")              # 26111A00262-0101 尾段


def is_part_number_token(text):
    """C016：这串是不是「零件号/图号」而不是尺寸。crosscheck._struct_usable 里加一道，
    命中就不许拿去给尺寸读数佐证。**只在原判据之上多拦，不放行任何新条目。**"""
    if not CFG["C016"]:
        return False
    t = (text or "").strip().replace(" ", "")
    if not t:
        return False
    if _RE_PARTNO_DIGITS.match(t):
        return True
    if _RE_PARTNO_ALNUM.match(t) and sum(ch.isdigit() for ch in t) >= 4:
        return True
    if _RE_PARTNO_MIXED.match(t) and sum(ch.isdigit() for ch in t) >= 5:
        return True
    return False
