# -*- coding: utf-8 -*-
"""dim_join 单测（轮次 37）：数量前缀残片 `8-` 与右侧尺寸拼回 `8-30`。

## 问题

Blanc 的文本层把 `8-30`、`10-5±0.1` 这类「数量前缀 + 尺寸」拆成**两个文本对象**，
契约里就成了两条 dimension：`8-`（`nominal=None`，无意义）+ `30`（真的尺寸，但丢了"8 处"）。

探针（`tmp/probe_r36_join.py` / `probe_r37_join.py`）实测：
10 条残片里 **9 条**右侧紧邻一个可解析尺寸（gap≈11.8px、同基线、垂直重合 100%）。

## 为什么不动 `parse_dimension`

`parse_dimension` 里有 **P2-A6 分支**（2026-12-09）：`10-3.5` 这种「整数-小数」判**范围**，
并打 `p2_a6_desc` 供人工注意，注释写"图纸不会写 3.5 处"。
那是针对**单个 OCR token**（当时无从知道上下文）的决定。
我们这里有两个文本对象的几何证据，语义是清楚的 —— 但**不去改那条既有决定**，
而是拼回时**直接构造 count**：`dimension = parse(size)` + `count=N`。
好处是 `parse_dimension` 零改动、零回归风险。

## 判据（拼最近的那一个，不拼"阈值内最像的"）

| 条件 | 值 |
|---|---|
| 残片形态 | `^\\d{1,2}-$`，且 `domain == dimension` |
| 同基线 | 两个 bbox 垂直中心差 ≤ 0.35×残片高（实测通过样本 ≈0，失败样本 0.37） |
| 在右侧 | gap ∈ [-2px, 2.0×残片高] |
| **拼最近的一个** | 取最近的；中间不可能隔着别的标注 —— 比固定阈值稳 |
| 右侧要能解析出名义值 | `parse_dimension(size).nominal` 非空 |

`2-` 是唯一不拼的：它的右邻 `2.6` 垂直重合只有 63%（其余全是 100%），大概率不同行。
"""

import copy
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CY_TOL = 0.35      # 同基线：垂直中心差 / 残片高
GAP_MAX = 2.0      # 最远 gap / 残片高
R_FRAG = re.compile(r"^(\d{1,2})-$")


def _cy(b):
    return (float(b[1]) + float(b[3])) / 2.0


def _h(b):
    return float(b[3]) - float(b[1])


def find_partner(frag, items):
    """给一条 `N-` 残片找右侧最近的、同基线的、可解析尺寸的条目。返回 (item, gap) 或 (None, None)。"""
    import output_contract as oc

    b = [float(v) for v in frag.get("bbox") or [0, 0, 0, 0]]
    h = _h(b)
    if h <= 1:
        return None, None
    best = None
    for o in items:
        if o is frag:
            continue
        ob = o.get("bbox") or [0, 0, 0, 0]
        try:
            ob = [float(v) for v in ob]
        except Exception:
            continue
        if abs(_cy(ob) - _cy(b)) > CY_TOL * h:
            continue
        gap = ob[0] - b[2]
        if gap < -2.0 or gap > GAP_MAX * h:
            continue
        if (oc.parse_dimension(o.get("token") or "") or {}).get("nominal") is None:
            continue
        if best is None or gap < best[1]:
            best = (o, gap)
    return best if best else (None, None)


def join_items(items, log=None):
    """就地拼回，返回拼回条数。幂等（拼完的 token 不再匹配 `^\\d{1,2}-$`）。"""
    import output_contract as oc

    n = 0
    drop = set()
    for frag in list(items):
        if (frag.get("domain") or "") != "dimension":
            continue
        m = R_FRAG.match((frag.get("token") or "").strip())
        if not m:
            continue
        partner, gap = find_partner(frag, items)
        if partner is None:
            continue
        size_tok = (partner.get("token") or "").strip()
        joined = "%s-%s" % (m.group(1), size_tok)
        dm = copy.deepcopy(oc.parse_dimension(size_tok))
        dm["count"] = int(m.group(1))
        dm["raw"] = joined

        # 拼到 partner 上（保留它的 sources/votes/review 状态），残片整体退场
        partner["token"] = joined
        partner["dimension"] = dm
        partner["superseded_token"] = size_tok
        srcs = list(partner.get("sources") or [])
        for s in (frag.get("sources") or []):
            if s not in srcs:
                srcs.append(s)
        partner["sources"] = srcs
        ex = dict(partner.get("extra") or {})
        ex["joined_from"] = {
            "fragment": frag.get("token"), "fragment_votes": frag.get("votes") or {},
            "fragment_bbox": frag.get("bbox"), "gap_px": round(gap, 1),
            "size": size_tok, "why": "count_prefix+adjacent_size",
        }
        partner["extra"] = ex
        _n = (partner.get("note") or "").strip()
        partner["note"] = ("%s | 拼回数量前缀 %s + %s（gap %.0fpx）"
                           % (_n, frag.get("token"), size_tok, gap)).strip(" |")
        # 残片要人看 → 拼回后仍要人看（保守，不借拼回放松）
        if frag.get("review_required"):
            partner["review_required"] = True

        drop.add(id(frag))
        n += 1
        if log:
            log("      · 拼回 %r + %r → %r（count=%d）" % (
                frag.get("token"), size_tok, joined, dm["count"]))
    if drop:
        items[:] = [x for x in items if id(x) not in drop]
    return n


def apply(doc, log=None):
    """就地拼回 + 重建队列 + 重算 counts。返回拼回条数。"""
    import blank_scan as bs
    import dim_split as ds

    items = doc.setdefault("items", [])
    n = join_items(items, log=log)
    if n:
        bs.rebuild_queues(doc)
    ds.refresh_counts(doc)
    return n


__all__ = ["find_partner", "join_items", "apply", "CY_TOL", "GAP_MAX", "R_FRAG"]
