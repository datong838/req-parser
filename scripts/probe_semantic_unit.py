# -*- coding: utf-8 -*-
"""探索：86 条待人工能不能聚成「完整语义单元」，而不是拆成碎片逐条看。

## 用户指出的根本问题（2026-12-14）

> 「你在解析的时候一定要按完整上下文来看，不要拆得七零八落，否则构不成完整语义。
>  例如这张图真的是个完整语义模块，你可整体看清和语义理解。我担心你拆成非常多的符号后
>  乱了，具体到某个符号时没了上下文就不理解了。只有当看不清的时候才临时截一下识别符号，
>  整体的语义理解必须是完整上下文。」

给的图：

    8.2 ±0.1x6.2 ±0.1        ← 两个尺寸连写
    ⊞ 0.2Ⓜ CⓂ A              ← 位置度框：0.2 最大材料条件，基准 C@MMC、A
    安装孔，标记为'e'，共7处    ← 中文说明

这三行是**一个语义单元**：安装孔 e（7 处）的尺寸 8.2±0.1 × 6.2±0.1，
位置度 0.2 在最大实体要求下相对基准 C、A。拆成 `0.2`/`Ⓜ`/`C`/`A` 就散了。

## 本脚本做什么（只探索，不改契约）

按 bbox 空间聚类，把 86 条聚成若干「标注块」，输出：
  · 聚成多少单元（vs 原来 86 条）
  · 每个单元里有哪些 token、能不能拼出完整语义
  · 哪些条目孤立（真的只能单看）

聚类判据（可调）：
  垂直相邻：两框的 y 区间间距 ≤ V_GAP（标注块内行距通常 < 1 行高）
  水平相关：x 区间有重叠，或间距 ≤ H_GAP
  传递闭包：A-B 近、B-C 近 → A/B/C 同单元

用法：python scripts/probe_semantic_unit.py [--v 60] [--h 120]
"""
import argparse
import json
import os
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, os.path.join(ROOT, "src"))

CACHE = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "reread_semantic.json")
CONTRACT_GLOB = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def load_items(only_review=False):
    """取全量 items（聚类必须用全量，否则同一标注块的兄弟条目不在场）。

    用户那张图的 6 条里只有 2 条在待人工队列（其余 4 条已 ACCEPT）。
    只看待人工的 86 条去聚类，等于把完整语义的其余部分丢掉 —— 正是"拆得七零八落"。
    """
    import csv
    import glob
    rev = {}
    p = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14", "总览.csv")
    if os.path.exists(p):
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            for iid in r["ID"].split("+"):
                rev[(r["需求"], iid)] = r["类别"]

    out = []
    for cp in glob.glob(os.path.join(CONTRACT_GLOB, "*", "解析", "*", "contract.json")):
        d = json.load(open(cp, encoding="utf-8"))
        ctr = os.path.dirname(cp)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr)))
        items = d.get("items") or []
        for it in items:
            if only_review and (req, it.get("id")) not in rev:
                continue
            out.append({"req": req, "id": it.get("id"), "it": it,
                        "items": items, "ctr": ctr,
                        "cat": rev.get((req, it.get("id")))})
    return out


def overlap_1d(a0, a1, b0, b1):
    return not (a1 < b0 or b1 < a0)


def iou(a, b):
    if not a or not b or a == [0, 0, 0, 0] or b == [0, 0, 0, 0]:
        return 0.0
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def gap_1d(a0, a1, b0, b1):
    if overlap_1d(a0, a1, b0, b1):
        return 0
    return min(abs(a0 - b1), abs(b0 - a1))


def cluster(entries, v_gap=60, h_gap=120, max_w=460, max_h=260):
    """带尺寸上限的传递闭包聚类。

    为什么要有上限：纯传递闭包会一路连下去 —— 实测把 3 G68 的 140 条连成
    一个 1871×1209 px 的巨大单元，那不是「一个标注块」而是半张图。
    语义单元的物理形态是「垂直 2~3 行、水平占一位」，所以给合并后的框设上限。
    """
    n = len(entries)
    parent = list(range(n))
    # 每个集合当前的联合 bbox（集合级判断才拦得住链式扩张）
    box = {}
    for i, e in enumerate(entries):
        b = e["it"].get("bbox") or [0, 0, 0, 0]
        box[i] = list(b)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra == rb:
            return False
        ba, bb = box[ra], box[rb]
        u = [min(ba[0], bb[0]), min(ba[1], bb[1]),
             max(ba[2], bb[2]), max(ba[3], bb[3])]
        # 集合级上限：合并后仍要像「一个标注块」
        if (u[2] - u[0]) > max_w or (u[3] - u[1]) > max_h:
            return False
        parent[rb] = ra
        box[ra] = u
        return True

    for i in range(n):
        bi = entries[i]["it"].get("bbox") or [0, 0, 0, 0]
        if bi == [0, 0, 0, 0]:
            continue
        for j in range(i + 1, n):
            if entries[i]["req"] != entries[j]["req"]:
                continue          # 不同需求不能跨图聚
            bj = entries[j]["it"].get("bbox") or [0, 0, 0, 0]
            if bj == [0, 0, 0, 0]:
                continue
            # 不同页不能聚
            if (entries[i]["it"].get("page") or 1) != (entries[j]["it"].get("page") or 1):
                continue
            # ① bbox 高度重叠 → 同一个框被读成多条（8.2±0.1 / 2±0.1 / 6.2±0.1 就是这样）
            if iou(bi, bj) >= 0.5:
                union(i, j)
                continue
            vg = gap_1d(bi[1], bi[3], bj[1], bj[3])
            hg = gap_1d(bi[0], bi[2], bj[0], bj[2])
            if not (vg <= v_gap and hg <= h_gap):
                continue
            # ② union 内部会做集合级尺寸检查，超限则不合并
            union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(entries[i])
    return list(groups.values())


def union_bbox(items):
    bs = [e["it"].get("bbox") for e in items]
    bs = [b for b in bs if b and b != [0, 0, 0, 0]]
    if not bs:
        return [0, 0, 0, 0]
    return [min(b[0] for b in bs), min(b[1] for b in bs),
            max(b[2] for b in bs), max(b[3] for b in bs)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--v", type=int, default=60, help="垂直间隙阈值 px")
    ap.add_argument("--h", type=int, default=120, help="水平间隙阈值 px")
    ap.add_argument("--mw", type=int, default=460, help="单元最大宽 px")
    ap.add_argument("--mh", type=int, default=260, help="单元最大高 px")
    ap.add_argument("--detail", action="store_true")
    a = ap.parse_args()

    entries = load_items()
    n_rev = sum(1 for e in entries if e["cat"])
    print("全量条目 %d 条（其中 %d 条在待人工队列）\n" % (len(entries), n_rev))

    for v in (10, 15, 25, 40):
        gs = cluster(entries, v_gap=v, h_gap=a.h, max_w=a.mw, max_h=a.mh)
        multi = [g for g in gs if len(g) > 1]
        print("v_gap=%-3d → %2d 个单元（其中 %d 个多条目单元，覆盖 %d 条；%d 个孤立）" % (
            v, len(gs), len(multi), sum(len(g) for g in multi),
            sum(1 for g in gs if len(g) == 1)))

    print()
    gs = cluster(entries, v_gap=a.v, h_gap=a.h, max_w=a.mw, max_h=a.mh)
    multi = sorted([g for g in gs if len(g) > 1], key=lambda g: -len(g))
    print("=== v=%d h=%d：多条目单元 %d 个 ===" % (a.v, a.h, len(multi)))
    print()
    for gi, g in enumerate(multi):
        ub = union_bbox(g)
        w, h = ub[2] - ub[0], ub[3] - ub[1]
        print("[%d] %s · %d 条 · 联合框 %.0f×%.0f px（%.1f×%.1f mm）" % (
            gi + 1, g[0]["req"], len(g), w, h, w * 25.4 / 300, h * 25.4 / 300))
        for e in g:
            print("      %-8s %-16r %s" % (
                e["id"], (e["it"].get("token") or "")[:16],
                json.dumps(e["it"].get("dimension") or {}, ensure_ascii=False)[:70]))
        print()

    print("=== 孤立条目（真的只能单看）===")
    singles = [g[0] for g in gs if len(g) == 1]
    print("共 %d 条，前 15：" % len(singles))
    for e in singles[:15]:
        print("   %-6s %-10s %-16r bbox=%s" % (
            e["req"][:6], e["id"], (e["it"].get("token") or "")[:16],
            e["it"].get("bbox")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
