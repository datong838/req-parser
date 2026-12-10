# -*- coding: utf-8 -*-
"""queue_metrics — 队列指标的唯一权威入口（2026-12-11 轮次 13）。

## 为什么需要

轮次 3~12 我在对话与台账里报的「标注待人工 176 / 文字待核 465」是**手算/离线估算值**，
而契约自带的 `review_queue` / `aux_queue` 权威值是 **177 / 522**。
逐需求对账：L97 离线算 29、实跑 30（差 1）；aux 差 57。

根因不是代码错，是**汇报路径没有单一来源**：
- `scripts/report_md.py` 用契约自带队列 → 交付文档一直是对的（G68 = 60/115）
- 我另写 `tmp/cap_boundary.py` 与临时 `python -c` 手算 → 与实跑差 1 条
- 台账抄了手算值 → 治理记录本身不可信

D-20/D-21 要求「能力指标 ≠ 验收指标、汇报必须带范围」，但**前提是数字本身正确**。
本模块把口径固化成一个可测入口：只读契约自带队列，不重算、不估算。

## 与 src/metrics.py 的区别

`src/metrics.py` 是方案 §7.2 的五个评测指标（TERR / HAR / P-R-F1 / IR'），
面向「特征级真值对账」；本模块面向「队列规模与自洽性」，不是同一件事，故不复用。

## 纪律

- 只读 `contract.json` 的 `review_queue` / `aux_queue` / `items`，**不自己判 review_required**
- 队列与 items 不自洽时**报警而不自行修正**（修正会让口径漂移静默发生）
- 对外数字（对话、台账、汇报）必须来自本模块输出
"""

import glob
import json
import os

# D-24 双队列口径：这些域算「标注」（验收相关），其余算「非标注参考信息」
ANNOT_DOMAINS = ("dimension", "form_tol", "tolerance", "range")

# aux 队列的语义细分（不改变总数，只让「文字待核」这个标签说得清）
AUX_KIND = {
    "text": "文本", "text_en": "文本", "label": "文本", "kv": "文本",
    "datum": "基准", "seq_mark": "序号",
}


def _key(x):
    """条目身份 = token + bbox + page。不用 id()（跨文件无意义）。"""
    b = x.get("bbox") or []
    try:
        bb = tuple(round(float(v), 2) for v in b)
    except (TypeError, ValueError):
        bb = tuple(str(v) for v in b)
    return (str(x.get("token") or ""), bb, x.get("page"))


def check_queue_consistency(items, review_queue, aux_queue,
                            annot_domains=ANNOT_DOMAINS):
    """校验契约自带队列与 items 是否自洽。

    判据（D-24 口径）
      review_queue == {items | review_required 且 domain ∈ annot_domains}
      aux_queue    == {items | review_required 且 domain ∉ annot_domains}

    返回 (ok, diffs)；diffs = [(类别, token)]，空表示一致。
    **不自洽只报不改** —— 让口径漂移暴露，而不是被静默修正。
    """
    items = items or []
    annot = set(annot_domains)
    want_review = {_key(i) for i in items
                   if i.get("review_required") and (i.get("domain") or "") in annot}
    want_aux = {_key(i) for i in items
                if i.get("review_required") and (i.get("domain") or "") not in annot}
    got_review = {_key(x) for x in (review_queue or [])}
    got_aux = {_key(x) for x in (aux_queue or [])}

    diffs = []
    for k in sorted(got_review - want_review, key=str):
        diffs.append(("review_queue 多出", k[0]))
    for k in sorted(want_review - got_review, key=str):
        diffs.append(("review_queue 漏收", k[0]))
    for k in sorted(got_aux - want_aux, key=str):
        diffs.append(("aux_queue 多出", k[0]))
    for k in sorted(want_aux - got_aux, key=str):
        diffs.append(("aux_queue 漏收", k[0]))
    return (not diffs), diffs


def contract_metrics(doc, annot_domains=ANNOT_DOMAINS):
    """单个契约的指标（只读，不改 doc）。"""
    items = doc.get("items") or []
    rq = doc.get("review_queue") or []
    aq = doc.get("aux_queue") or []
    ok, diffs = check_queue_consistency(items, rq, aq, annot_domains)

    by_dom_aux = {}
    for x in aq:
        d = x.get("domain") or "(空)"
        by_dom_aux[d] = by_dom_aux.get(d, 0) + 1
    kind = {}
    for d, n in by_dom_aux.items():
        k = AUX_KIND.get(d, "其他")
        kind[k] = kind.get(k, 0) + n

    return {
        "items": len(items),
        "review": len(rq),
        "aux": len(aq),
        "aux_by_domain": by_dom_aux,
        "aux_by_kind": kind,
        "queue_ok": ok,
        "queue_diffs": diffs,
    }


def collect(base_dir, annot_domains=ANNOT_DOMAINS):
    """扫批次目录：`<base>/<需求>/解析/<PDF>/contract.json`。

    只统计**存在契约**的需求（未跑的需求算缺失，不算 0）。
    """
    tot = {"items": 0, "review": 0, "aux": 0}
    aux_by_domain, aux_by_kind = {}, {}
    per, diffs_all, missing = [], [], []

    for dem in sorted(os.listdir(base_dir)):
        d = os.path.join(base_dir, dem)
        if not os.path.isdir(d):
            continue
        cps = sorted(glob.glob(os.path.join(d, "解析", "*", "contract.json")))
        if not cps:
            missing.append(dem)
            continue
        sub = {"demand": dem, "files": len(cps),
               "items": 0, "review": 0, "aux": 0, "queue_ok": True}
        for cp in cps:
            with open(cp, encoding="utf-8") as f:
                m = contract_metrics(json.load(f), annot_domains)
            for k in ("items", "review", "aux"):
                sub[k] += m[k]
                tot[k] += m[k]
            for kk, vv in m["aux_by_domain"].items():
                aux_by_domain[kk] = aux_by_domain.get(kk, 0) + vv
            for kk, vv in m["aux_by_kind"].items():
                aux_by_kind[kk] = aux_by_kind.get(kk, 0) + vv
            if not m["queue_ok"]:
                sub["queue_ok"] = False
                diffs_all.extend([(dem,) + tuple(x) for x in m["queue_diffs"]])
        per.append(sub)

    tot["aux_by_domain"] = dict(sorted(aux_by_domain.items(), key=lambda z: -z[1]))
    tot["aux_by_kind"] = dict(sorted(aux_by_kind.items(), key=lambda z: -z[1]))
    tot["per_demand"] = per
    tot["queue_diffs"] = diffs_all
    tot["queue_ok"] = not diffs_all
    tot["demands_without_contract"] = missing
    return tot


def format_report(m):
    """人读格式。**所有数字只来自入参，不在这里重算。**"""
    L = ["items %d / 标注待人工 %d / 非标注待核 %d"
         % (m["items"], m["review"], m["aux"]), ""]
    L.append("%-14s %5s %6s %7s %5s" % ("需求", "契约", "items", "标注待", "非标注"))
    for s in m["per_demand"]:
        L.append("%-14s %5d %6d %7d %5d"
                 % (s["demand"], s["files"], s["items"], s["review"], s["aux"]))
    L.append("")
    L.append("非标注待核按语义：%s"
             % "  ".join("%s=%d" % (k, v) for k, v in m["aux_by_kind"].items()))
    L.append("非标注待核按 domain：%s"
             % "  ".join("%s=%d" % (k, v) for k, v in m["aux_by_domain"].items()))
    L.append("")
    L.append("队列自洽：%s%s"
             % ("✅" if m["queue_ok"] else "❌ %d 条不一致" % len(m["queue_diffs"]),
                "" if m["queue_ok"] else "（明细见 queue_diffs）"))
    if m["demands_without_contract"]:
        L.append("无契约（未跑）：%s" % ", ".join(m["demands_without_contract"]))
    return "\n".join(L)


def main(argv=None):
    """CLI：`python src/queue_metrics.py <批次目录>`。

    **不接受硬编码默认路径**（test_no_hardcoded 会红，且默认路径会让"跑错目录却出数"静默发生）。
    """
    import sys
    argv = list(argv if argv is not None else sys.argv[1:])
    base = argv[0] if argv else os.environ.get("REQ_BASE")
    if not base or not os.path.isdir(base):
        print("用法：python src/queue_metrics.py <批次目录>\n"
              "  或设 REQ_BASE=<批次目录>（目录必须存在）", file=sys.stderr)
        return 2
    m = collect(base)
    print(format_report(m))
    # 不自洽时非零退出，让它能被脚本/CI 拦住
    return 0 if m["queue_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
