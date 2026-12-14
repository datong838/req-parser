# -*- coding: utf-8 -*-
"""77 组 × 4 变体实验：看清（多次重读）+ 看懂（国标语义）合起来能否稳定。

## 用户的要求（2026-12-14）

「看清 + 看懂 结合起来就是看准确。你先用着 77 组做好探针实验，每组都要做几次实验，
重新执行一遍。」

## 实验设计

每组（77 组，含合并组）跑 **4 个裁剪变体**，同一引擎、同一 prompt：

  E1  pad40  zoom2     基线（上一轮用的）
  E2  pad60  zoom3     更大更清
  E3  pad25  zoom3     更紧（看是否丢掉上下文）
  E4  pad90  zoom1.5   更宽（看是否引入噪声）

每个变体的输出再过一遍 `src/semantics.py`（看懂层），得到 kind + explain。

## 产出三个指标

  看清的稳定度：4 次读数归一后是否一致（一致 = 引擎自己也不犹豫）
  看懂的稳定度：4 次的 kind 是否一致（一致 = 语义判定不随裁剪漂移）
  两者都稳的组：这批可以直接收口

**只统计，不改契约、不下"合格"结论。**

用法：python scripts/exp_semantic_77.py            # 全部
      python scripts/exp_semantic_77.py --limit 8  # 先看 8 组
"""
import argparse
import csv
import glob
import json
import os
import re
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import semantics as SEM            # 看懂层
import make_review_pack as V1      # render / neighbors / union

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT = os.path.join(ROOT, "out", "exp_semantic_77")
PROMPT = "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。"

VARIANTS = [
    ("E1", 40, 2.0),
    ("E2", 60, 3.0),
    ("E3", 25, 3.0),
    ("E4", 90, 1.5),
]

NOPAT = re.compile(r"没有文字|无文字|图中没有|无任何|没有内容")


def norm(s):
    t = (s or "").strip()
    t = re.sub(r"[\s,，。、；;:：]", "", t)
    for a in ("φ", "Φ", "∅", "⌀"):
        t = t.replace(a, "Ø")
    return t.lower()


def load_groups():
    """从 v2 核查包的总览.csv 读 77 组（组内 ID 用 + 连接）。"""
    p = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14", "总览.csv")
    rows = list(csv.DictReader(open(p, encoding="utf-8-sig")))
    out = []
    # 索引契约里的 items，便于按 ID 找回
    idx = {}
    for cp in glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json")):
        try:
            d = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        ctr = os.path.dirname(cp)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr)))
        for it in d.get("items") or []:
            idx[(req, it.get("id"))] = (it, d.get("items") or [], ctr)
    for r in rows:
        req = r["需求"]
        ids = r["ID"].split("+")
        members = [idx.get((req, i)) for i in ids]
        members = [m for m in members if m]
        if not members:
            continue
        out.append({"cat": r["类别"], "req": req, "ids": ids, "members": members,
                    "token": r["契约token"]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--engine", default="qwen_l2b")
    a = ap.parse_args()

    groups = load_groups()
    if a.limit:
        groups = groups[:a.limit]
    print("组数 %d × 变体 %d = %d 次推理" % (len(groups), len(VARIANTS), len(groups) * len(VARIANTS)))

    os.makedirs(OUT, exist_ok=True)
    jobs = []
    for gi, g in enumerate(groups):
        it = g["members"][0][0]
        b = it.get("bbox") or [0, 0, 0, 0]
        if b == [0, 0, 0, 0]:
            continue
        items = g["members"][0][1]
        nb = V1.neighbors(items, b, exclude_id=it.get("id"), radius=250)[:2] if False else \
            V1.neighbors(items, b, exclude_id=it.get("id"))
        # 合并组：把组内成员的 bbox 也算进语义范围
        boxes = [b] + [m[0].get("bbox") for m in g["members"]]
        unit = V1.union_bbox(boxes) or b
        src = V1.find_source(g["req"], g["members"][0][2])
        if not src:
            continue
        g["src"] = src
        g["unit"] = unit
        for tag, pad, zoom in VARIANTS:
            p = os.path.join(OUT, "g%03d_%s.png" % (gi, tag))
            ok = V1.render(src, it.get("page") or 1, unit, p,
                           pad_px=pad, dpi=int(300 * zoom), page_size=(3507, 2480))
            if ok:
                jobs.append((gi, tag, p))

    print("生成 %d 张裁剪" % len(jobs))
    import gpu_lease
    outs = gpu_lease.run_batch(
        a.engine,
        [{"image": p, "prompt": PROMPT, "max_tokens": 160} for _g, _t, p in jobs])
    by = {}
    for (gi, tag, _p), o in zip(jobs, outs):
        by.setdefault(gi, {})[tag] = (o.get("text") or "").strip().replace("\n", " ")

    # 统计
    report = []
    n_read_stable = n_sem_stable = n_both = 0
    print("\n%-4s %-16s %-6s %-30s %-24s" % ("#", "契约token", "看清", "4 次读数（归一后去重）", "看懂(kind)"))
    print("-" * 118)
    for gi, g in enumerate(groups):
        reads = by.get(gi) or {}
        if not reads:
            continue
        normed = {t: norm(v) for t, v in reads.items()}
        uniq = set(normed.values())
        read_stable = len(uniq) == 1
        # 众数
        from collections import Counter
        mode_txt, mode_n = Counter(normed.values()).most_common(1)[0]
        # 看懂：对每个读数跑 semantics
        kinds = []
        for t, v in reads.items():
            if not v or NOPAT.search(v):
                kinds.append("读不出")
            else:
                kinds.append(SEM.explain(v)["kind"])
        sem_stable = len(set(kinds)) == 1
        both = read_stable and sem_stable
        n_read_stable += 1 if read_stable else 0
        n_sem_stable += 1 if sem_stable else 0
        n_both += 1 if both else 0
        sample = next((v for v in reads.values() if v), "")
        tag = "稳" if read_stable else "漂(%d)" % len(uniq)
        u = list(uniq)[0][:28] if uniq else ""
        ks = set(kinds)
        ktxt = ks.pop() if len(ks) == 1 else "/".join(sorted(ks))[:22]
        print("%-4d %-16s %-6s %-30s %-24s" % (
            gi, (g["token"] or "")[:14], tag, u, ktxt))
        report.append({"idx": gi, "cat": g["cat"], "req": g["req"], "ids": g["ids"],
                       "token": g["token"], "reads": reads, "n_unique": len(uniq),
                       "read_stable": read_stable, "kinds": kinds, "sem_stable": sem_stable,
                       "both_stable": both,
                       "explain": SEM.explain(sample) if sample else None})

    n = len(report)
    print("\n=== 汇总（%d 组）===" % n)
    print("  看清稳定（4 次读数一致）      : %d (%.0f%%)" % (n_read_stable, n_read_stable / n * 100))
    print("  看懂稳定（4 次 kind 一致）    : %d (%.0f%%)" % (n_sem_stable, n_sem_stable / n * 100))
    print("  两者都稳（可直接收口）        : %d (%.0f%%)" % (n_both, n_both / n * 100))

    # 按 v2 类别交叉
    from collections import defaultdict
    cross = defaultdict(lambda: [0, 0])
    for r in report:
        cross[r["cat"]][1] += 1
        if r["both_stable"]:
            cross[r["cat"]][0] += 1
    print("\n  按 v2 类别：")
    for k in sorted(cross):
        ok, tot = cross[k]
        print("    %-14s %2d/%2d 都稳" % (k, ok, tot))

    rp = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "exp_semantic_77.json")
    json.dump({"engine": a.engine, "prompt": PROMPT,
               "variants": [{"tag": t, "pad": p, "zoom": z} for t, p, z in VARIANTS],
               "n_groups": n, "read_stable": n_read_stable,
               "sem_stable": n_sem_stable, "both_stable": n_both,
               "rows": report}, open(rp, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n报告：%s" % rp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
