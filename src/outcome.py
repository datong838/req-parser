# -*- coding: utf-8 -*-
"""outcome.py — 四态出口：把每条 item 归到 extracted / need_confirm / conflict / aux。

为什么要有这个（D-20/D-21）
-------------------------
"标注待人工 181 条"是个混合数：里面有"两家读出不同值"（真冲突）、
有"只有一家读到"（不敢定的），性质完全不同。混在一起报，既说不清"我们能交付多少"，
也容易被当成"离 100% 差多少"。四态把出口说清楚。

权威来源：schema/reason_codes.json 的 `disposition` 字段
----------------------------------------------------
**按码名猜会错**，2026-12-10 探针实测三例：
  · `C014_GEOM_AUTHORITY_CONFLICT` 名字带 CONFLICT，disposition 却是 need_confirm
  · `C009_OFFSET_AMBIGUOUS` 是"存原值 + 换算责任在 KB"，也是 need_confirm
  · `C015_GRANULARITY_DIFF` 是 accept(provisional)，判 conflict 会误伤 19 条
所以本模块的映射表**逐码照抄 disposition**，不写规则推导。
disposition 本身是自由文本（"可 accept"/"accept(provisional)"/"最高 need_confirm"…），
程序解析不可靠 —— 故手工登记，并由 `missing_codes()` + 单测保证
"注册表里每个 C 段码都登记了 outcome"，新增码忘了登记就红。

纪律
----
· **只读**：不改 domain / status / review_required（零丢弃不变）
· 未知码 / 空域 / 空状态一律 **need_confirm**（fail-closed，绝不默认 extracted）
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

# 标注域：只有这四个域进"交付面"（datum 是基准记号，按 D-24 归 aux）
ANNOT_DOMAINS = {"dimension", "form_tol", "tolerance", "range"}

EXTRACTED = "extracted"
NEED = "need_confirm"
CONFLICT = "conflict"
AUX = "aux"
ALL = (EXTRACTED, NEED, CONFLICT, AUX)

# ---- 逐码登记（照抄 disposition，不推导）----
CODE_OUTCOME: Dict[str, str] = {
    "C001_SINGLE_SOURCE": NEED,            # need_confirm（永不 AUTO_PASS）
    "C002_TWO_SOURCE_NO_ARB": NEED,        # need_confirm（2 家永不升 AUTO_PASS）
    "C003_L4_NO_DECISION": NEED,           # need_confirm + 附两候选值
    "C004_CONTRADICT": CONFLICT,           # conflict（进 L4 工单）—— 唯一真冲突码
    "C005_OCR_GAP_VALUE": NEED,            # 最高 need_confirm
    "C006_THREAD_GENDER_INFERRED": NEED,   # need_confirm（禁止推断）
    "C007_UNIT_OUT_OF_RANGE": NEED,        # need_confirm + 原值原单位保留
    "C008_FIELD_NOT_IN_CONTRACT": AUX,     # 本仓保留，标 no_downstream_path
    "C009_OFFSET_AMBIGUOUS": NEED,         # 存原值 + 换算责任在 KB（不是冲突）
    "C010_TOL_UNPARSED": NEED,             # need_confirm + raw_text 原样保留
    "C011_KB_REJECTED": NEED,              # 回写 + 同 run_id 重投
    "C012_AMBIGUOUS_REF": NEED,            # need_confirm
    "C013_GEOM_AUTHORITY_MATCH": EXTRACTED,   # accept(provisional)
    "C014_GEOM_AUTHORITY_CONFLICT": NEED,     # need_confirm（名字误导，看 disposition）
    "C015_GRANULARITY_DIFF": EXTRACTED,       # accept(provisional)
    "C016_STRUCT_CORROBORATION": EXTRACTED,   # accept(provisional)
    "C017_NUM_TRUNCATED": EXTRACTED,          # accept 位数完整那条
    "C018_CONTAINER_READ": EXTRACTED,         # 可 accept（conf≥闸门且几何合法）
    "C019_GRAMMAR_ILLEGAL": NEED,             # 不得升格
    "C020_GRAMMAR_FILTER": EXTRACTED,         # accept（记淘汰理由）
    "C021_FOCUS_SYMBOL_REFILL": EXTRACTED,    # 可 accept（只补符号不改数值）
    "C022_FOCUS_SYMBOL_SINGLE": NEED,         # 不得自动改 token；转人工复核
    "C023_OCR_NOISE_FRAGMENT": AUX,           # 占人工队列但非交付标注
    "C024_SEQ_INDEX_AUX": AUX,                # domain 重判 seq_mark
    "C025_NON_DIMENSION_TEXT": AUX,           # domain 重判 text
    "C026_META_LABEL": AUX,                   # domain 重判 aux
    "C027_ORPHAN_TOL_FRAGMENT": AUX,          # domain 重判 aux
    "C028_UNIT_READ_CONFIRM": EXTRACTED,      # 整体读确认（加票 ACCEPT）
}

# 无 reason_code 时按 status 兜底（仅用于 L4 未参与的条目）
STATUS_OUTCOME: Dict[str, str] = {
    "ACCEPT": EXTRACTED,
    "AUTO_PASS": EXTRACTED,
    "DIRECT": EXTRACTED,
    "GEOM_ACCEPT": EXTRACTED,
    "SINGLE": NEED,
    "ASYM_TOLERANCE": NEED,
    "SYMBOL_SUSPECT": NEED,
    "CONFLICT": CONFLICT,
    "C014_CONFLICT": CONFLICT,
    "NOISE": AUX,
    "OCR_NOISE": AUX,
    "STRUCT_EVIDENCE": AUX,
}


def classify(it: Dict[str, Any]) -> str:
    """单条归态。只读，不改任何字段。"""
    dom = (it.get("domain") or "").strip()
    if not dom:                              # 没域名 = 元数据不全，fail-closed
        return NEED
    if dom not in ANNOT_DOMAINS:
        return AUX

    rc = ((it.get("l4") or {}).get("reason_code")) or ""
    if rc:
        v = CODE_OUTCOME.get(rc)
        if v is not None:
            return v
        return NEED                          # 未知码：不猜，交人

    st = (it.get("status") or "").strip()
    v = STATUS_OUTCOME.get(st)
    if v is not None:
        return v
    return NEED                              # 未知状态：fail-closed


def missing_codes() -> List[str]:
    """注册表 C 段里尚未登记 outcome 的码（应为空；非空则单测红）。"""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        p = os.path.join(here, "..", "schema", "reason_codes.json")
        with open(os.path.normpath(p), "r", encoding="utf-8") as fh:
            reg = json.load(fh)
        codes = [c["code"] for c in reg["segments"]["C"]["codes"]]
    except Exception:
        return ["<注册表读取失败>"]
    return [c for c in codes if c not in CODE_OUTCOME]


def summarize(items) -> Dict[str, int]:
    """批量统计四态，附带"标注域交付面"三项（extracted/need/conflict）。"""
    out = {k: 0 for k in ALL}
    for it in items:
        out[classify(it)] = out.get(classify(it), 0) + 1
    return out


__all__ = ["classify", "summarize", "missing_codes", "CODE_OUTCOME",
           "STATUS_OUTCOME", "ANNOT_DOMAINS", "ALL"]
