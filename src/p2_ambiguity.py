# -*- coding: utf-8 -*-
"""p2_ambiguity.py — 前缀歧义规则（D1 `1650.6` vs `650.6`），从 p2_hardspots 拆出。

函数体与拆分前逐字一致。只依赖 p2_config，不 import 任何通道 / 路由 / 引擎。
"""
from p2_config import CFG


def pick_digit_prefix_ambiguous(cands, short_pref=None):
    """cands: [(text, conf)] → (picked_text, conf, note)；不适用返回 (None, None, None)。"""
    if not CFG["D1"] or not cands:
        return None, None, None
    txts = [c[0] for c in cands]
    if short_pref is None:
        return None, None, None
    sp = str(short_pref).strip()
    for t, c in cands:
        if t == sp and any(o != sp and o.endswith(sp) and len(o) == len(sp) + 1 for o in txts):
            return sp, min(c if c is not None else 1.0, CFG["D1_CAP"]), "P2_D1_选短读:%s(长读并存留痕)" % sp
    return None, None, None
