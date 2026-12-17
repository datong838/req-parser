# -*- coding: utf-8 -*-
"""p2_grammar.py — 标注语法规则（A6 裸数范围 / A8 粘连拆分），从 p2_hardspots 拆出。

调用方：annot_grammar.parse（A8）、sweep_items（A8）。函数体与拆分前逐字一致。
只依赖 p2_config（CFG/正则常量），不 import 通道 / 路由 / 引擎 / 其它规则模块。
"""
import re

from p2_config import CFG, _DIA


_RE_A6_RANGE = re.compile(r"^(\d{1,3})\s*[-—–－~～]\s*(\d{1,3}(?:\.\d+)?)$")


def is_range_not_count(text):
    """A6 判据：整串就是 `裸数-裸数` → 范围（True）；否则 None（不表态，交原 FSM）。"""
    if not CFG["A6"]:
        return None
    t = (text or "").strip()
    if any(ch in t for ch in _DIA + "RM□±+") or "×" in t or "x" in t.lower():
        return None
    m = _RE_A6_RANGE.match(t)
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    if a == b:
        return None                      # `5-5` 不像范围，别乱改
    return True


def split_count_leading(text):
    """A6 前置切分：`5 10-3.5`（三角编号 5 + 范围）→ (["10-3.5"], code="5")。

    只在「后半段确是裸数范围」时才切，避免动到 `12 6-Ø7±0.1` 这种真处数。
    返回 (candidates_list, code_or_None)；不需要切时返回 ([text], None)。
    """
    if not CFG["A6"]:
        return [text], None
    t = (text or "").strip()
    m = re.match(r"^(\d{1,2})\s{1,3}(\d{1,3}\s*[-—–－~～]\s*\d{1,3}(?:\.\d+)?)$", t)
    if m and int(m.group(1)) <= 60 and is_range_not_count(m.group(2)):
        return [m.group(2)], m.group(1)
    return [t], None


_RE_A8 = re.compile(r"^(\d{1,3})\s+((?:[%s]?)\d+(?:\.\d+)?\s*(?:±\s*\d+(?:\.\d+)?"
                    r"|[+＋]\s*\d+(?:\.\d+)?\s*[/／]?\s*[-−－]?\s*\d*(?:\.\d+)?))$" % _DIA)


def split_glued_dims(text):
    """A8：返回拆分后的 list（长度 1 表示没拆）。原串永远留在 `glued_from` 里备查。"""
    if not CFG["A8"]:
        return [text]
    t = (text or "").strip()
    if "±" not in t and "+" not in t and not any(ch in t for ch in _DIA):
        return [t]                       # 没结构可依，不拆（`10 15` 可能是真的一串序号）
    if "×" in t or "x" in t.lower() or "/" in t:
        return [t]
    m = _RE_A8.match(t)
    if not m:
        return [t]
    a, b = m.group(1).strip(), re.sub(r"\s+", "", m.group(2))
    if not b:
        return [t]
    return [a, b]


def audit_text(text):
    """A6/A8 的一道闸：返回 {"range":..., "split":[...]}，供 annot_grammar / 调用方取用。"""
    return {
        "is_range": is_range_not_count(text),
        "split": split_glued_dims(text),
    }
