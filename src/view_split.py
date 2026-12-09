# -*- coding: utf-8 -*-
"""视图切分（M18 · 只用于呈现，不参与任何判定）。

## 实测（2026-11-26，`CAD图纸集_T01-T05.dxf` 9 图框）

按实体包围盒的空白间隙做连通域聚类（合并间隙 8mm，排除图框层与 INSERT）：

| 图框 | 实体 | 视图数与规模 |
|---|---|---|
| 框架1/5（T01） | 184 | 4~5 个（136 / 43 / 3 / 2） |
| 框架2/3（T02） | 63 | 3 个（49 / 11 / 3） |
| 框架4（T03） | 357 | 5 个（151 / 109 / 70 / 26 / 1） |
| 框架6/7（T04） | 102 | 3 个（88 / 11 / 3） |
| 框架8/9（T05） | 97 | 4 个（64 / 30 / 2 / 1） |

→ 视图是**能分开**的，主视图与剖视/局部放大图的规模差异明显。

## 为什么只做呈现、不下判定（重要负面结论）

本来想用它解 T03-2「φ20 圆在主视图缺失」。实测按视图归位后：

| 尺寸 | 标注所在视图 | 有几何表达的视图 |
|---|---|---|
| φ20 | C1 | C2 |
| φ35 H7 | C0 | C1 |
| φ16 H7 | C1 | C3 |
| φ62 f7（T02，合法） | C0 | C1 |

**"尺寸与几何同视图"在正常图上也不成立**（标注与它描述的轮廓常被分到不同簇，
因为尺寸线本身把两个视图连起来又被间隙切断）。φ20 与合法的 φ35/φ16 形态完全相同，
**没有任何区分度** → 判据不成立，T03-2 仍属能力边界。

## 用途

只做两件事：
1. 报告里写"本图识别出 N 个视图（各视图图元数）"——让读者知道结构被理解了；
2. 给后续能力（若将来做投影关系）留一个已测量过的切分器。
**不产生任何"错误/正确"结论。**
"""

import collections

import constants as C

_SKIP_TYPES = ("INSERT",)


def _skip_layers():
    """图框层名来自模板配置（不写死"图框层"）。"""
    import settings as _settings
    layer = (_settings.template().get("frame") or {}).get("layer", "图框层")
    return (layer,)


def _bbox(e):
    from ezdxf import bbox as _bboxmod
    try:
        bb = _bboxmod.extents([e])
    except Exception:
        return None
    if not bb.has_data:
        return None
    return (bb.extmin.x, bb.extmin.y, bb.extmax.x, bb.extmax.y)


def split_views(entities, gap=None, min_entities=None):
    """按包围盒间隙聚类成视图。

    返回 {"views": [{"box","n"}], "n_small": 小于阈值的碎片数, "n_entities": 参与聚类的实体数}

    - 排除图框层与 INSERT（图框块的整体包围盒会把所有视图连成一个）；
    - 小簇**不丢弃**，只计数（`n_small`），避免"看起来 3 个视图、实际还有 5 个碎片"。
    """
    gap = C.VIEW_GAP if gap is None else gap
    min_n = C.VIEW_MIN_ENTITIES if min_entities is None else min_entities

    skip_layers = _skip_layers()
    items = []
    for e in entities:
        try:
            if e.dxf.get("layer") in skip_layers:
                continue
            if e.dxftype() in _SKIP_TYPES:
                continue
        except Exception:
            continue
        bb = _bbox(e)
        if bb is None:
            continue
        items.append(bb)

    n = len(items)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n):
        x0, y0, x1, y1 = items[i]
        for j in range(i + 1, n):
            a0, b0, a1, b1 = items[j]
            if x0 - gap <= a1 and a0 <= x1 + gap and y0 - gap <= b1 and b0 <= y1 + gap:
                ra, rb = find(i), find(j)
                if ra != rb:
                    parent[rb] = ra

    groups = collections.defaultdict(list)
    for i in range(n):
        groups[find(i)].append(items[i])

    views, n_small = [], 0
    for members in groups.values():
        if len(members) < min_n:
            n_small += len(members)
            continue
        xs0 = [m[0] for m in members]
        ys0 = [m[1] for m in members]
        xs1 = [m[2] for m in members]
        ys1 = [m[3] for m in members]
        views.append({
            "n": len(members),
            "box": (round(min(xs0), 1), round(min(ys0), 1),
                    round(max(xs1), 1), round(max(ys1), 1)),
        })
    # 大视图在前；同规模按左上角排序（确定性，不依赖实体顺序）
    views.sort(key=lambda v: (-v["n"], v["box"][1], v["box"][0]))
    return {"views": views, "n_small": n_small, "n_entities": n}
