# -*- coding: utf-8 -*-
"""queue_metrics 单测（2026-12-11 轮次 13）。

核心被测逻辑不是「算得快不快」，而是**能不能抓出队列与 items 不自洽**。
真实事故：台账报 176/465，契约权威是 177/522，差 1 条（L97）+ 57 条（aux）。
如果当时有这个模块 + 测试，我会在台账写下错误数字的当天就被拦下。

TDD 说明（诚实记录）：本轮实现先落盘、测试后补。
补测时用「造一个差 1 条的契约」验证它确实会报错 —— 否则测试就是走过场。
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import queue_metrics as Q  # noqa: E402

results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def it(tok, dom="dimension", rv=True, bbox=None, page=1):
    return {"token": tok, "domain": dom, "review_required": rv,
            "bbox": bbox or [0, 0, 10, 10], "page": page}


print("[1] 自洽：队列与 items 一致")
items = [it("583±0.3"), it("2026.11.10", "aux"), it("A", "datum"),
         it("Ø6", "dimension", rv=False)]
rq = [items[0]]
aq = [items[1], items[2]]
ok, diffs = Q.check_queue_consistency(items, rq, aq)
check("[1] 自洽 ok=True", ok, True)
check("[1] diffs 空", diffs, [])

print("[2] review_queue 漏收 1 条（复现 L97 那种差 1）")
ok, diffs = Q.check_queue_consistency(items, [], aq)
check("[2] ok=False", ok, False)
check("[2] 报出漏收", [d[0] for d in diffs], ["review_queue 漏收"])
check("[2] 指出是哪条", diffs[0][1], "583±0.3")

print("[3] aux_queue 漏收（datum 被漏掉不能静默）")
ok, diffs = Q.check_queue_consistency(items, rq, [])
check("[3] ok=False", ok, False)
check("[3] 报出 2 条漏收", len([d for d in diffs if d[0] == "aux_queue 漏收"]), 2)

print("[4] 多收：把 datum 硬塞进 review_queue 必须报")
ok, diffs = Q.check_queue_consistency(items, rq + [items[2]], aq[:1])
check("[4] ok=False", ok, False)
check("[4] 报出 review 多出 datum",
      any(d[0] == "review_queue 多出" and d[1] == "A" for d in diffs), True)

print("[5] review_required=False 的条目两边都不该出现")
ok, diffs = Q.check_queue_consistency(items, rq, aq + [items[3]])
check("[5] rv=False 进了 aux -> 报多出", ok, False)
check("[5] 指出 Ø6", any(d[1] == "Ø6" for d in diffs), True)

print("[6] 空输入 / 空队列是「一致」不是「异常」")
check("[6] 全空 ok=True", Q.check_queue_consistency([], [], [])[0], True)
check("[6] 只有 items 无 review 项 ok=True",
      Q.check_queue_consistency([it("x", rv=False)], [], [])[0], True)

print("[7] token 相同但 bbox 不同 -> 是两个条目（不能按 token 去重）")
a = it("A", "datum", bbox=[0, 0, 10, 10])
b = it("A", "datum", bbox=[50, 50, 60, 60])
check("[7] 两条都进 aux 才一致",
      Q.check_queue_consistency([a, b], [], [a, b])[0], True)
check("[7] 只收一条要报漏收",
      Q.check_queue_consistency([a, b], [], [a])[0], False)

print("[8] contract_metrics 只读不改 doc")
doc = {"items": [it("583±0.3"), it("2026.11.10", "aux")],
       "review_queue": [it("583±0.3")], "aux_queue": [it("2026.11.10", "aux")]}
snap = json.dumps(doc, ensure_ascii=False, sort_keys=True)
m = Q.contract_metrics(doc)
check("[8] 不改入参", json.dumps(doc, ensure_ascii=False, sort_keys=True), snap)
check("[8] items/review/aux", (m["items"], m["review"], m["aux"]), (2, 1, 1))
check("[8] queue_ok", m["queue_ok"], True)

print("[9] aux 语义细分：datum 归「基准」不归「文本」")
doc2 = {"items": [it("A", "datum"), it("技术要求", "text"), it("4", "seq_mark"),
                  it("0.5", "other")],
        "review_queue": [],
        "aux_queue": [it("A", "datum"), it("技术要求", "text"),
                      it("4", "seq_mark"), it("0.5", "other")]}
m2 = Q.contract_metrics(doc2)
check("[9] aux_by_kind", m2["aux_by_kind"],
      {"基准": 1, "文本": 1, "序号": 1, "其他": 1})

print("[10] collect 聚合：多需求累加 + 无契约单列")
with tempfile.TemporaryDirectory() as td:
    for dem, n_ann, n_aux in (("A需求", 2, 1), ("B需求", 0, 3)):
        pd = os.path.join(td, dem, "解析", "P1")
        os.makedirs(pd)
        items_, rq_, aq_ = [], [], []
        for i in range(n_ann):
            x = it("d%d" % i, "dimension")
            items_.append(x); rq_.append(x)
        for i in range(n_aux):
            x = it("t%d" % i, "text")
            items_.append(x); aq_.append(x)
        with open(os.path.join(pd, "contract.json"), "w", encoding="utf-8") as f:
            json.dump({"items": items_, "review_queue": rq_, "aux_queue": aq_}, f)
    os.makedirs(os.path.join(td, "C未跑"))
    agg = Q.collect(td)
    check("[10] 合计 review", agg["review"], 2)
    check("[10] 合计 aux", agg["aux"], 4)
    check("[10] 合计 items", agg["items"], 6)
    check("[10] 逐需求 2 条", len(agg["per_demand"]), 2)
    check("[10] 无契约单列", agg["demands_without_contract"], ["C未跑"])
    check("[10] 全局自洽", agg["queue_ok"], True)

print("[11] collect 发现不自洽时 queue_ok=False 且带需求名")
with tempfile.TemporaryDirectory() as td:
    pd = os.path.join(td, "X需求", "解析", "P1")
    os.makedirs(pd)
    with open(os.path.join(pd, "contract.json"), "w", encoding="utf-8") as f:
        json.dump({"items": [it("583±0.3"), it("Ø6")],
                   "review_queue": [it("583±0.3")],   # 漏 1 条
                   "aux_queue": []}, f)
    agg = Q.collect(td)
    check("[11] queue_ok=False", agg["queue_ok"], False)
    check("[11] 差异带需求名", agg["queue_diffs"][0][0], "X需求")

print("[12] format_report 不重算（数字全部来自入参）")
m3 = {"items": 10, "review": 3, "aux": 7,
      "per_demand": [{"demand": "D", "files": 1, "items": 10,
                      "review": 3, "aux": 7}],
      "aux_by_kind": {"文本": 7}, "aux_by_domain": {"text": 7},
      "queue_ok": True, "queue_diffs": [],
      "demands_without_contract": []}
r = Q.format_report(m3)
check("[12] 首行含三个数",
      "items 10 / 标注待人工 3 / 非标注待核 7" in r, True)
check("[12] 含自洽标记", "队列自洽：✅" in r, True)

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("  FAIL %s  %s" % (name, detail))
print("\nQUEUE_METRICS TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                     "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
