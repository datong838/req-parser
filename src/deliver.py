# -*- coding: utf-8 -*-
"""交付闸门：`blocked` 的契约**写不进交付目录**（方案 §8.2 使用约束①）。

为什么要有这一层
----------------
`quality.blocked` 在 Schema 里是 `const: false`，看起来"blocked 的契约天然过不了校验"。
但这只是**校验**，不是**拦截**：只要有人不跑校验直接 `json.dump`，blocked 契约照样落地。
把"不许写"写成 if/raise，才有资格叫约束。

两个入口
--------
- `write_deliverable(doc, coverage, outdir)`：只有「Schema 通过 + 覆盖度 PASS + blocked=false」
  三件同时成立才写；任一不成立抛 `DeliveryRefused`，**一个字节都不写**。
- `write_review(...)`：blocked 的产物只能走这里，落在 needs_review/ 下，连同覆盖度报告。

为什么"覆盖度 PASS"是独立条件
------------------------------
Schema 校验只看结构，`blocked=false` 是常量；真正判断"该有的有没有"的是 coverage。
把它作为独立前置条件，是为了防止有人把 `blocked` 当开关手动置 false 来绕过。
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contract_v2
import report_check


class DeliveryRefused(Exception):
    """拒绝交付。理由必须是可核对的字符串列表，不许只写"不合格"。"""

    def __init__(self, reasons):
        self.reasons = list(reasons)
        Exception.__init__(self, "拒绝写入交付目录：\n  - " + "\n  - ".join(self.reasons))


def _dump(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return path


def check_deliverable(doc, coverage=None):
    """→ 拒绝理由列表（空表示可交付）。**不抛异常**，便于先收集全部理由。"""
    reasons = []
    blocked = (doc.get("quality") or {}).get("blocked")
    if blocked is not False:
        reasons.append("quality.blocked=%r（必须是 false；blocked 契约只能走 needs_review/）"
                       % (blocked,))
    errs = contract_v2.validate(doc)
    if errs:
        reasons.append("契约校验未通过 %d 项（首条：%s: %s）"
                       % (len(errs), errs[0][0], errs[0][1]))
    # 写盘前的最后一道：行字段齐备（Schema 管"类型对不对"，这里管"写到磁盘还在不在"）
    gaps = report_check.check_contract(doc)
    if gaps:
        reasons.append("契约完整性 %d 项（首条：%s）" % (len(gaps), gaps[0]))
    if coverage is None:
        reasons.append("没有覆盖度报告——『该有的有没有』没人判过，不许当它过了")
    elif coverage.get("verdict") != "PASS":
        for b in (coverage.get("blocking") or ["覆盖度未通过（无具体理由，这本身就是 bug）"]):
            reasons.append("覆盖度 %s：%s" % (coverage.get("verdict"), b))
    return reasons


def write_deliverable(doc, coverage, outdir, doc_id=None):
    """三件全过才写。→ 写出的契约路径"""
    reasons = check_deliverable(doc, coverage)
    if reasons:
        raise DeliveryRefused(reasons)
    did = doc_id or doc.get("doc_id") or "unknown"
    base = os.path.join(outdir, did)
    p = _dump(doc, os.path.join(base, "parsed_requirement.json"))
    _dump(coverage, os.path.join(base, "coverage.json"))
    return p


def write_review(doc, coverage, review_items, outdir, doc_id=None, extra=None):
    """blocked 产物只能走这里。→ 目录路径

    仍然写契约原文（`contract_draft.json`），但**文件名带 draft**，
    且同目录必有 coverage.json —— 谁想把它当成品拿走去用，会先看见这两个词。
    """
    did = doc_id or doc.get("doc_id") or "unknown"
    base = os.path.join(outdir, did)
    _dump(doc, os.path.join(base, "contract_draft.json"))
    _dump(coverage, os.path.join(base, "coverage.json"))
    payload = {"note": "覆盖度未通过，本契约不进交付目录；下列条目需人裁决",
               "coverage_verdict": (coverage or {}).get("verdict"),
               "blocking": (coverage or {}).get("blocking") or [],
               "count": len(review_items or []),
               "items": review_items or []}
    if extra:
        payload.update(extra)
    _dump(payload, os.path.join(base, "needs_review.json"))
    return base
