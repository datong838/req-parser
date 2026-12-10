# -*- coding: utf-8 -*-
"""aux_classify.py — 形态判据：把「被 OCR 当尺寸收录、但形态上不可能是尺寸」的条目移出标注队列。

为什么有这个模块（2026-12-10 实测 217 条标注待人工）
--------------------------------------------------
按页面区域分：视图区 135 / 非视图区 82。
但**区域不能单独作为判据** —— 非视图区那 82 条里，`Ø6±0.1`、`1022 ±0.1`、`615+0.30`、
`4-6+0.1` 都是真尺寸，只是靠在页边/标题栏。整块归 aux = 误杀 58 条。
所以主力判据是**形态**，区域只用于解释"为什么它长在这儿"。

四类处置（逐条有据，零丢弃）
--------------------------
C025_NON_DIMENSION_TEXT   含中文 ≥6 字的整句（技术要求/检验要求）→ domain=text
C026_META_LABEL           日期 / 零件号 / 发行章 → domain=aux
C027_ORPHAN_TOL_FRAGMENT  只有偏差值没有主值（`+0.20` / `-0.1`）→ domain=aux
C023_OCR_NOISE_FRAGMENT   前导零（`02`）/ 纯符号（`⊕`）→ status=NOISE

**一律不判废、不改 token、不删条目**（C023 沿用既有语义：占 aux 队列但仍 review_required）。

v1 误杀实录（2026-12-10 当天废弃，留作回归样本）
------------------------------------------------
  · `1650.6±0.4` / `1482.4±0.3` 被 `^\\d{4}[.]` 判成日期     -> 含公差语义一律 SAFE
  · `0.8` / `0.2` / `0.5` 被 `^\\+?0{1,2}(\\.\\d+)?$` 判成垃圾 -> 合法小数必须 SAFE
  · `+0.20` 被判「前导零垃圾」                                  -> 它是公差残片，单独立 C027
v2 上线：40 条候选中逐条人工核过 40 条无豁免，落地 34 条（6 条裸零按既有判据刻意不动）。

裸零为什么不动
--------------
`p2_hardspots` 的裸零判据刻意只判 `bbox 短边 <25px` 的（尺寸线端点）。
短边 ≥25px 的 `0` 可能是图上真标，交给人，本模块不越权。
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Sequence

REASON_TEXT = "C025_NON_DIMENSION_TEXT"
REASON_META = "C026_META_LABEL"
REASON_ORPHAN = "C027_ORPHAN_TOL_FRAGMENT"
REASON_NOISE = "C023_OCR_NOISE_FRAGMENT"

ANNOT_DOMAIN = {"dimension", "form_tol", "tolerance", "range", "datum"}

_ENABLED = os.environ.get("AUX_CLASSIFY", "1") != "0"

# 含公差语义：± 无条件算；`+/-数字` 只在**非日期/非零件号**形态下才算偏差
# （`2026-10` 的 `-1`、`CA02-02-2024` 的 `-0` 都曾被误当负偏差，见 v1 误杀实录）
RE_PM = re.compile(r"±")
RE_SIGN_NUM = re.compile(r"[+\-]\s?\d")
# 只有偏差、没有主值：`+0.20` / `-0.1` / `+00.5`
RE_TOL_FRAG = re.compile(r"^[+\-]\s?0*\.?\d+$")
# 整体日期：2026.0 / 2026-10 / 2026.10.20
RE_DATE_FULL = re.compile(r"^20\d{2}[.\-/]\d{1,2}([.\-/]\d{1,2})?$")
# 日期 + 中文尾（发行章）
RE_DATE_CN = re.compile(r"^20\d{2}[.\-/]\d{1,2}([.\-/]\d{1,2})?\s*[\u4e00-\u9fa5]+$")
# 零件号 / 图号：CA02-02-2024、CB07-01-2022
RE_PARTNO = re.compile(r"^[A-Z]{2,}\d{2,}[-]\d")
RE_LEADZERO = re.compile(r"^0\d+$")
# 轮次 12（181 条形态体检）：零成本可判的只剩三类残渣
# 图号被截断：`26111A00260-`（5 位+字母+4 位+横杠，序号没读出来）
RE_DRAWNO_TRUNC = re.compile(r"^\d{4,6}[A-Z]\d{3,5}-?$")
# 图幅页码碎片：`of 2` / `2 of`（Sheet 2 of 4 被拆散）
RE_PAGE_FRAG = re.compile(r"^(of|OF)\s*\d{1,3}$|^\d{1,3}\s*(of|OF)$")
# 整表被读成一串：`120<81~12051~8031~5011~3010>`（≥2 个区间形态，真尺寸不会这样）
RE_RANGE_LIKE = re.compile(r"\d+\s*[~～\-]\s*\d+")
RE_BARE_ZERO = re.compile(r"^0+$|^0\.0+$")
RE_SYM_ONLY = re.compile(r"^[^\w\u4e00-\u9fa5]+$")
RE_CN = re.compile(r"[\u4e00-\u9fa5]")
RE_HAS_NUM = re.compile(r"\d")

MIN_CN_LEN = 6          # 含中文整句的下限：短于此可能是「材」「料」这类单字标注


def _tok(it: Dict[str, Any]) -> str:
    return str(it.get("token") or it.get("text") or "").strip()


def classify_token(text: str) -> Optional[Dict[str, str]]:
    """单条判据。返回 None 表示不动（SAFE）；否则返回 {kind, reason, why, domain, status}。

    判据顺序不可调换：**带公差语义的最后一道保护在最前面**。
    """
    t = (text or "").strip()
    if not t:
        return None

    # 1) 只有偏差没有主值 -> 公差残片（必须先判，否则会被下面的 ± 保护吞掉）
    if RE_TOL_FRAG.match(t) and not t[0].isdigit() and len(t) <= 8:
        return {"kind": "公差残片", "reason": REASON_ORPHAN,
                "why": "只有偏差值无主值，非独立尺寸",
                "domain": "aux", "status": None}

    # 2) ± 出现 -> 只可能是尺寸（日期/零件号不会有 ±）
    if RE_PM.search(t) and len(t) > 2:
        return None

    # 3) 整体日期形态
    if RE_DATE_FULL.match(t):
        return {"kind": "日期", "reason": REASON_META,
                "why": "日期形态整体匹配", "domain": "aux", "status": None}

    # 4) 零件号 / 图号
    if RE_PARTNO.match(t):
        return {"kind": "零件号", "reason": REASON_META,
                "why": "零件号/图号形态", "domain": "aux", "status": None}

    # 图号被截断（`26111A00260-`）：5 位数字 + 字母 + 4 位数字 + 横杠，序号缺失
    if RE_DRAWNO_TRUNC.match(t):
        return {"kind": "图号截断", "reason": REASON_META,
                "why": "图号被截断（序号未读到）", "domain": "aux", "status": None}

    # 图幅页码碎片（`of 2` / `2 of`）
    if RE_PAGE_FRAG.match(t):
        return {"kind": "页码碎片", "reason": REASON_META,
                "why": "图幅页码（Sheet N of M 被拆散）", "domain": "aux", "status": None}

    # 整表被读成一串：含 ≥2 个 `~`（区间分隔符）。真尺寸公差用 `-`，不会连出两个 `~`
    if t.count("~") >= 2 or t.count("～") >= 2:
        return {"kind": "整表粘连", "reason": REASON_NOISE,
                "why": "多个区间形态串在一起（整表被当成一条）",
                "domain": "aux", "status": "NOISE"}

    # 5) 日期 + 中文尾（发行章）
    if RE_DATE_CN.match(t):
        return {"kind": "日期+文字", "reason": REASON_META,
                "why": "日期/发行章", "domain": "aux", "status": None}

    # 6) 整句说明（中文 >=6 字）
    if RE_CN.search(t) and len(t) >= MIN_CN_LEN:
        return {"kind": "说明文字", "reason": REASON_TEXT,
                "why": "整句要求，非尺寸", "domain": "text", "status": None}

    # 7) 带符号偏差的数字 -> 尺寸（`615+0.30` 这类）
    if RE_SIGN_NUM.search(t) and RE_HAS_NUM.search(t):
        return None

    # 8) 裸零：本模块不越权（既有判据按短边 25px 判定），只报不改
    if RE_BARE_ZERO.match(t):
        return None

    if RE_LEADZERO.match(t):
        return {"kind": "前导零", "reason": REASON_NOISE,
                "why": "前导零非合法数", "domain": "aux", "status": "NOISE"}

    if RE_SYM_ONLY.match(t):
        return {"kind": "纯符号", "reason": REASON_NOISE,
                "why": "只有符号没有值", "domain": "aux", "status": "NOISE"}

    return None


def classify(items: Sequence[Dict[str, Any]], log=None) -> Dict[str, Any]:
    """原地处置 items 里的形态非法条目。

    只碰 `domain ∈ ANNOT_DOMAIN 且 review_required=True` 的条目；
    已 ACCEPT / 已判 NOISE / 已重判 seq_mark 的一律跳过。
    返回 {"moved": [...], "counts": {...}}，moved 每条带 token/page/bbox/原域/新域/原因。
    """
    moved: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}

    if not _ENABLED:
        return {"moved": moved, "counts": counts, "enabled": False}

    for it in items:
        dom = it.get("domain") or ""
        if dom not in ANNOT_DOMAIN:
            continue
        if not it.get("review_required"):
            continue
        if (it.get("status") or "") in ("NOISE", "ACCEPT", "GEOM_ACCEPT", "AUTO_PASS",
                                        "STRUCT_EVIDENCE", "C014_CONFLICT"):
            continue

        t = _tok(it)
        v = classify_token(t)
        if v is None:
            continue

        old_dom = dom
        it["domain"] = v["domain"]
        if v["status"]:
            it["status"] = v["status"]
        it["aux_classify"] = {"kind": v["kind"], "reason": v["reason"],
                              "old_domain": old_dom, "token": t}
        it["note"] = ((it.get("note") or "") +
                      "｜形态判据 %s（%s）：%s" % (v["reason"], v["kind"], v["why"])).strip("｜")
        l4 = dict(it.get("l4") or {})
        l4.update(reason_code=v["reason"],
                  note="%s -> %s（%s）" % (old_dom, v["domain"], v["why"]),
                  provisional=True)
        it["l4"] = l4

        counts[v["reason"]] = counts.get(v["reason"], 0) + 1
        moved.append({
            "token": t, "page": it.get("page"), "bbox": it.get("bbox"),
            "old_domain": old_dom, "new_domain": v["domain"],
            "status": v["status"], "kind": v["kind"], "reason": v["reason"],
            "why": v["why"], "id": it.get("id"),
        })

    if log and moved:
        log("[AUX] 形态判据移出标注队列 %d 条：%s" % (
            len(moved), " ".join("%s=%d" % (k, n) for k, n in sorted(counts.items()))))
    return {"moved": moved, "counts": counts, "enabled": True}


__all__ = ["classify", "classify_token", "REASON_TEXT", "REASON_META",
           "REASON_ORPHAN", "REASON_NOISE"]
