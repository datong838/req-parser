# -*- coding: utf-8 -*-
"""xengine_confirm.py — 对契约里的 C001 单源做跨引擎重读确认（轮次 21）。

## 为什么是独立脚本，不嵌进 run_batch2

重读要跑 qwen（每条一次推理，约 15s）。本批候选 29 条 → 单份契约 ~7 分钟，
10 份契约 **+75 分钟**，会把 86 分钟的批次翻倍。而收益是 -8 条。

所以做成**按需跑**：
  · 普通跑批不变（86 分钟）
  · 交付前或定期跑一次本脚本（~10 分钟），确认一批就少一批

若以后候选数下降或推理提速，再考虑并进批次（那时改 run_batch2 一行即可）。

## 用法

    python scripts/xengine_confirm.py --dry                 # 只看候选数与分布
    python scripts/xengine_confirm.py --only "2 M50"        # 单需求
    python scripts/xengine_confirm.py                       # 全批

## 出口

签名全等 → 加一票 `qwen_l2b#reread` + status=ACCEPT + review_required=False
+ reason `C029_XENGINE_CONFIRM`，并**重建双队列**（否则 queue_ok=False）。
原票不删、token 不改（零丢弃）。
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import blank_scan as BS          # noqa: E402  （复用 rebuild_queues）
import xengine_refill as XR      # noqa: E402

# 两家票争议：C009 单侧公差 + C004 一般冲突（轮次 23 探针实测 C004 可裁决 7/21）
OFFSET_REASONS = ("C009_OFFSET_AMBIGUOUS", "C004_CONTRADICT")

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def find_pdf(dem_dir, contract_path):
    stem = os.path.basename(os.path.dirname(contract_path))
    for p in sorted(glob.glob(os.path.join(dem_dir, "*.pdf"))):
        if os.path.splitext(os.path.basename(p))[0] == stem:
            return p
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只统计候选，不调 GPU")
    ap.add_argument("--only", default=None, help="只跑某个需求，如 '2 M50'")
    ap.add_argument("--max", type=int, default=None, help="每份契约最多试几条")
    a = ap.parse_args()

    dems = sorted(d for d in os.listdir(BASE) if os.path.isdir(os.path.join(BASE, d)))
    if a.only:
        dems = [d for d in dems if a.only in d]
    if not dems:
        print("没有匹配的需求")
        return 1

    tot_ok = tot_try = tot_cand = tot_off = tot_eq = 0
    rows = []
    for dem in dems:
        d = os.path.join(BASE, dem)
        for cp in sorted(glob.glob(os.path.join(d, "解析", "*", "contract.json"))):
            pdf = find_pdf(d, cp)
            if not pdf:
                continue
            with open(cp, encoding="utf-8") as f:
                doc = json.load(f)
            cands = [x for x in doc["items"] if XR.is_candidate(x)[0]]
            if not cands:
                continue
            tot_cand += len(cands)
            print("%-12s %-28s 候选 %d 条" % (dem[:12], os.path.basename(os.path.dirname(cp))[:26],
                                             len(cands)))
            if a.dry:
                rows.append((dem, len(cands)))
                continue

            def log(m):
                print("   " + m)

            n_ok, n_try = XR.run_confirm(doc["items"], pdf, page_no=1, log=log,
                                         max_items=a.max)
            # C009 单侧/对称公差之争：第三票多数决（轮次 22）
            n_off, n_off_try = XR.run_offset_majority(doc["items"], pdf, page_no=1, log=log,
                                          reasons=OFFSET_REASONS)
            n_eq = XR.run_equiv_merge(doc["items"], log=log)
            tot_ok += n_ok
            tot_try += n_try
            tot_off += n_off
            tot_eq += n_eq
            if n_ok or n_off or n_eq or n_try or n_off_try:
                nr, na = BS.rebuild_queues(doc)
                with open(cp, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=1)
                print("   → 确认 %d / 多数决 %d / 等价合并 %d（尝试 %d+%d）；队列：标注 %d / aux %d"
                      % (n_ok, n_off, n_eq, n_try, n_off_try, nr, na))

    print()
    if a.dry:
        print("候选合计 %d 条（dry，未调 GPU）" % tot_cand)
    else:
        print("确认 %d 条 / 多数决 %d 条 / 等价合并 %d 条 / 尝试 %d 条 / 候选 %d 条"
              % (tot_ok, tot_off, tot_eq, tot_try, tot_cand))
    return 0


if __name__ == "__main__":
    sys.exit(main())
