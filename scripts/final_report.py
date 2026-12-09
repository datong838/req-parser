# -*- coding: utf-8 -*-
"""final_report.py — 一次性出全批次指标总表（只读契约，不跑链路）。

用户要看的三个数必须分开：
  ① golden N 条（人工核对，验收口径）
  ② 契约 M 条（全量）
  ③ 标注待人工 K 条（能力指标，机器拿不准）

双队列（2026-12-09）：review_queue=标注、aux_queue=文字，分开统计。

用法：
  python scripts/final_report.py
  python scripts/final_report.py --demand "2 M50"
"""
import argparse
import collections
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
BASE = "D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def load(dem):
    pd = os.path.join(BASE, dem, "解析")
    if not os.path.isdir(pd):
        return None
    items, ann, aux, rv_all = 0, 0, 0, 0
    pages = 0
    rc = collections.Counter()
    dom = collections.Counter()
    for nm in sorted(os.listdir(pd)):
        if nm.startswith("_bak"):
            continue
        c = os.path.join(pd, nm, "contract.json")
        if not os.path.isfile(c):
            continue
        d = json.load(open(c, encoding="utf-8"))
        its = d.get("items") or []
        items += len(its)
        pages += len((d.get("metrics") or {}).get("per_page") or [1])
        q = d.get("review_queue") or []
        a = d.get("aux_queue")
        if a is None:
            # 旧产物（重跑前的契约）没有 aux_queue：按域就地拆，口径与新结构一致
            ANNOT = {"dimension", "form_tol", "tolerance", "datum", "range"}
            a = [x for x in q if (x.get("domain") or "") not in ANNOT]
            q = [x for x in q if (x.get("domain") or "") in ANNOT]
        ann += len(q)
        aux += len(a)
        rv_all += len(q) + len(a)
        for x in q:
            rc[(x.get("l4") or {}).get("reason_code") or "(无码)"] += 1
            dom[x.get("domain")] += 1
    return {"items": items, "ann": ann, "aux": aux, "review_all": rv_all,
            "pages": pages, "rc": rc, "dom": dom}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demand", default=None)
    a = ap.parse_args()

    dems = ([a.demand] if a.demand else
            sorted(d for d in os.listdir(BASE)
                   if os.path.isdir(os.path.join(BASE, d, "解析"))))
    T = collections.Counter()
    RC = collections.Counter()
    rows = []
    for dem in dems:
        r = load(dem)
        if not r or not r["items"]:
            continue
        rows.append((dem, r))
        for k in ("items", "ann", "aux", "review_all", "pages"):
            T[k] += r[k]
        RC += r["rc"]

    print("=" * 78)
    print("全批次指标总表（只读 contract.json，%s）" % os.path.basename(BASE))
    print("=" * 78)
    print("%-13s %6s %5s %8s %8s %9s %9s" %
          ("需求", "条目", "页", "标注待人工", "文字待核", "标注无人值守", "旧口径率"))
    print("-" * 78)
    for dem, r in sorted(rows, key=lambda x: -x[1]["ann"] / max(1, x[1]["items"])):
        print("%-13s %6d %5d %8d %8d %8.1f%% %8.1f%%" % (
            dem, r["items"], r["pages"], r["ann"], r["aux"],
            100 * (r["items"] - r["ann"]) / max(1, r["items"]),
            100 * r["review_all"] / max(1, r["items"])))
    print("-" * 78)
    print("%-13s %6d %5d %8d %8d %8.1f%% %8.1f%%" % (
        "合计", T["items"], T["pages"], T["ann"], T["aux"],
        100 * (T["items"] - T["ann"]) / max(1, T["items"]),
        100 * T["review_all"] / max(1, T["items"])))
    print()
    print("【能力指标】标注待人工 %d 条 = 机器拿不准的标注（尺寸/形位/公差/基准）"
          % T["ann"])
    print("            文字待核对 %d 条 = 技术要求/表头/噪声（不占标注队列）" % T["aux"])
    print()
    print("【原因码分布 · 仅标注待人工】")
    for k, v in RC.most_common():
        print("  %-32s %4d" % (k, v))

    # golden（如存在）
    gp = os.path.join(ROOT, "golden", "%s.json" % (a.demand or ""))
    if a.demand and os.path.exists(gp):
        print()
        print("【验收口径】golden 真值 %s" % os.path.basename(gp))
        print("  → 跑 `python scripts/golden_check.py --run <解析目录> --golden \"%s\"`" % gp)
    print()
    print("提醒：标注待人工 ≠ 验收结论；验收要按 golden 逐条对客户图跑 RECALL/VALUE/SHAPE。")


if __name__ == "__main__":
    main()