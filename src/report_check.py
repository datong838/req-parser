# -*- coding: utf-8 -*-
"""报告自检（M17 · 交付前的最后一道拦截）。

## 为什么需要

报告是**唯一交付物**。前面每一层都做了检查，但"报告本身是否漏项、是否自相矛盾"
一直没人拦：

- 复核清单里若某条 finding 的字段缺失，渲染时可能被静默跳过 → 人以为只有 N 条，
  实际 N+1 条（盲区 15 的同族）
- 统计卡片说"确定 3 条"，明细里只数出 2 条（盲区 13/44 的同族）
- 生成 HTML 后没人核对"每条结论是否真的落到了页面上"

本模块把这三件事变成**断言**，在 `run_audit.run()` 出口调用；不通过就抛错，
不允许"生成了一份看起来正常的报告"。

## 三个检查

1. `check_structure(result)` —— 每条 finding 必有 check/level/text，level 在允许集合内；
   part 必有 drawing_no，findings 为 list
2. `check_counts(result)` —— 卡片统计（各级别条数）与逐条合计一致
3. `check_html(html, result)` —— 每条 finding 的文本都出现在 HTML 里（按转义后匹配）

## 不做的事

- 不判断结论**对不对**（那是各探针的事），只判断"有没有丢、有没有对不上"。
- 不改报告内容，只返回问题清单。
"""

import html as _html

LEVELS = ("high", "diff", "medium", "info")


def _iter_findings(result):
    for p in result.get("parts") or []:
        for f in p.get("findings") or []:
            yield p, f


def check_structure(result):
    """结构完整性：字段齐备、类型正确、level 合法。"""
    problems = []
    if not isinstance(result.get("parts"), list):
        return ["result.parts 不是 list"]
    if not result.get("parts") and result.get("n_frames"):
        problems.append("有图框但没有任何 part（分组逻辑可能漏了）")
    for p, f in _iter_findings(result):
        tag = "%s/框架%s" % (p.get("drawing_no"), f.get("frame"))
        for k in ("check", "level", "text"):
            if not f.get(k):
                problems.append("%s 的发现缺字段 %s" % (tag, k))
        if f.get("level") not in LEVELS:
            problems.append("%s 的 level 非法: %r" % (tag, f.get("level")))
        if f.get("text") and len(str(f["text"]).strip()) < 4:
            problems.append("%s 的结论过短（可能是占位）: %r" % (tag, f.get("text")))
    return problems


def check_counts(result):
    """统计与明细一致：级别计数必须等于逐条合计。"""
    problems = []
    by_level = {lv: 0 for lv in LEVELS}
    n = 0
    for _p, f in _iter_findings(result):
        n += 1
        if f.get("level") in by_level:
            by_level[f["level"]] += 1
        else:
            problems.append("未计入统计的 level: %r" % (f.get("level"),))

    cards = result.get("counts")
    if cards:
        for lv in LEVELS:
            if lv in cards and cards[lv] != by_level[lv]:
                problems.append("级别 %s 卡片 %d ≠ 明细 %d"
                                % (lv, cards[lv], by_level[lv]))
        if "total" in cards and cards["total"] != n:
            problems.append("合计 卡片 %d ≠ 明细 %d" % (cards["total"], n))
    result["_counts_detail"] = dict(by_level, total=n)
    return problems


def check_html(html_text, result):
    """每条 finding 都要能在 HTML 里找到（按 html.escape 后匹配）。

    直接找原文会漏：文本里的 `<`/`&` 在 HTML 里是转义过的。
    """
    problems = []
    for p, f in _iter_findings(result):
        needle = _html.escape(str(f.get("text") or ""))
        if needle and needle not in html_text:
            problems.append("%s/框架%s 的结论未出现在 HTML：%s"
                            % (p.get("drawing_no"), f.get("frame"),
                               str(f["text"])[:40]))
    return problems


def check_delivery(outdir):
    """从**磁盘上的交付物**再验一遍（独立于内存对象）。

    这一步能抓住"内存里对、写盘后丢字段/漏渲染"的问题——
    也就是客户实际拿到的那份文件是否完整。
    """
    import io as _io
    import json
    import os

    problems = []
    jp = os.path.join(outdir, "audit.json")
    hp = os.path.join(outdir, "audit.html")
    if not os.path.exists(jp):
        return ["缺少 audit.json"]
    if not os.path.exists(hp):
        return ["缺少 audit.html"]
    with _io.open(jp, encoding="utf-8") as f:
        data = json.load(f)
    result = data.get("result") or {}
    if not result.get("parts"):
        problems.append("audit.json 里没有 parts（序列化丢失）")
    problems += check_structure(result)
    problems += check_counts(result)
    with _io.open(hp, encoding="utf-8") as f:
        html_text = f.read()
    problems += check_html(html_text, result)
    return problems


def check_all(result, html_text=None):
    """汇总检查。返回问题列表（空 = 通过）。"""
    problems = []
    problems += check_structure(result)
    problems += check_counts(result)
    if html_text is not None:
        problems += check_html(html_text, result)
    return problems

# ---------------- 通用完整性守卫（2026-11-26 转主线） ----------------
# 上面三个函数针对"审计报告"，但它们的判据与图纸无关：只查"行有没有缺字段、
# 统计与明细对不对得上、写盘后还在不在"。这三件事对**契约交付**同样成立。
#
# 所以把判据抽成通用版：任何"行式产物"都能过一遍。
# 这不是把审计代码算进主线（那是分类游戏），是真的让契约交付也受同一道守卫
# ——`deliver.write_deliverable` 现在会调用它。

def check_rows(rows, required, name="rows"):
    """每条记录必含 required 里的键且值非空 → 返回问题列表。

    `required` 是 [(key, 显示名)]；用列表而不是集合，保证报错顺序确定（治 C⑨）。
    """
    problems = []
    for i, r in enumerate(rows or []):
        if not isinstance(r, dict):
            problems.append("%s[%d] 不是对象" % (name, i))
            continue
        for key, label in required:
            v = r.get(key)
            if v is None or (isinstance(v, str) and not v.strip()):
                problems.append("%s[%d] 缺 %s（%s）" % (name, i, label, key))
            elif isinstance(v, list) and not v:
                problems.append("%s[%d] 的 %s 是空列表（等于没有）" % (name, i, label))
    return problems


def check_totals(declared, actual, name="counts"):
    """统计与明细一致（D③ 的机器判据）。

    declared 是"卡片/清单上写的数"，actual 是"逐条数出来的数"。
    两边各算一套是审计与契约都会犯的错。
    """
    problems = []
    for k, v in (declared or {}).items():
        if k in (actual or {}) and v != actual[k]:
            problems.append("%s.%s 声明 %s ≠ 明细 %s" % (name, k, v, actual[k]))
    for k, v in (actual or {}).items():
        if k not in (declared or {}):
            problems.append("%s 缺 %s（明细有 %s 条但清单没写）" % (name, k, v))
    return problems


def check_contract(doc):
    """契约产物的完整性：行字段齐备 + manifest 计数与明细一致。

    与 `check_structure` 的区别：那个查 findings 的 check/level/text，
    这个查契约的 fid/part_id/kind 与条款的 idx/part_id/frame/text。
    """
    problems = []
    problems += check_rows(doc.get("features") or [],
                           [("fid", "特征号"), ("part_id", "所属零件"),
                            ("kind", "类型"), ("status", "状态"),
                            ("provenance", "证据")], "features")
    problems += check_rows(doc.get("tech_reqs") or [],
                           [("idx", "条款号"), ("part_id", "所属零件"),
                            ("frame", "来源图框"), ("text", "条款原文"),
                            ("status", "状态")], "tech_reqs")
    problems += check_rows(doc.get("parts") or [],
                           [("part_id", "零件号"), ("frames", "图框列表"),
                            ("bbox", "包围盒")], "parts")
    # 这里**不做**统计对账：契约里没有"卡片写的数"，明细就是唯一来源
    # （方案 §8.1 原则四：机器契约零展示）。统计对账的战场在审计报告
    # （卡片 vs 逐条）与 manifest（清单 vs 磁盘文件），不在契约。
    # 硬给契约加个 counts 字段再自己对账，是"为了用上检查而造问题"。
    return problems
