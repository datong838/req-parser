# -*- coding: utf-8 -*-
"""剖切符号的投影方向箭头（M16 · 构件级差分）。

## 实测（2026-11-26，`CAD图纸集_T01-T05.dxf`，T04 两版）

全库只有 **2 个 SOLID**（实心三角形），都在框架7（正确版）、都在 `8符号标注层`：

| 组 | 实心箭头 | 配套 | 位置（相对图框） |
|---|---|---|---|
| 1 | SOLID 5×1.7mm | 5mm 短线（与箭头底边重合）+ 10mm 端线 + 空 MTEXT | @(125.0, 254.1) |
| 2 | 同上 | 同上 | @(125.0, 163.9) |

框架6（待审版）**一组都没有** → 剖切符号没有给出投影方向。
对应真值 **T04-6「当前移除断面图的剖切符号应给出投影方向」**。

## 为什么不做单版判定

单版"有剖切字母但没箭头 = 缺投影方向"在本库会误伤 8 个图框：
T01/T02/T03/T05 的正误版都没有 SOLID（它们本来就不需要剖切箭头），
只有 T04 用到。所以只做**跨版构成差分**：一侧有箭头组、另一侧没有 → 报差异。

## 构成与去重

一个"箭头组" = SOLID + 10mm 内的 LINE/MTEXT（实测配套图元最远 9.3mm）。
报出时按组聚合，一次改动的多个图元不再各占一行（盲区 32），
并把组内图元的位置回传给调用方，用于抑制 `dxf_diff` 的重复"仅某版有"条目。
"""

import math

import constants as C


def _pos(e, origin):
    """与 dxf_diff 完全一致的锚点，保证能对上它报出的条目。"""
    from frames import _anchor
    return _anchor(e, origin)


def find_arrow_groups(entities, origin, link_tol=None):
    """找出所有"实心箭头组"。

    `link_tol` 缺省时**按箭头自身尺寸折算**（2× 箭头长度），不写死 10mm——
    图纸放大 2 倍后绝对阈值会漏配，这是 2026-11-26 去拟合时改的。

    返回 [{"center": (x,y), "members": [{"type","pos","handle"}]}]，按中心坐标排序（确定性）。
    """
    solids = []
    for e in entities:
        try:
            if e.dxftype() == "SOLID":
                solids.append(e)
        except Exception:
            continue
    if not solids:
        return []

    groups = []
    for s in solids:
        sc = _pos(s, origin)
        # 箭头尺寸（最长边）→ 联结容差，随图比例自动缩放
        tol = link_tol
        if tol is None:
            try:
                from ezdxf import bbox as _bbox
                bb = _bbox.extents([s])
                size = max(bb.size.x, bb.size.y) if bb.has_data else 0.0
            except Exception:
                size = 0.0
            tol = max(3.0, 2.0 * size) if size > 0 else C.ARROW_LINK_TOL
        members = [{"type": "SOLID", "pos": sc,
                    "handle": str(s.dxf.get("handle", ""))}]
        for e in entities:
            if e is s:
                continue
            t = e.dxftype()
            if t in ("SOLID",) or t not in ("LINE", "MTEXT", "TEXT"):
                continue
            p = _pos(e, origin)
            if math.hypot(p[0] - sc[0], p[1] - sc[1]) <= tol:
                members.append({"type": t, "pos": p,
                                "handle": str(e.dxf.get("handle", ""))})
        groups.append({"center": sc, "members": members})

    groups.sort(key=lambda g: (round(g["center"][0], 3), round(g["center"][1], 3)))
    return groups


def _pair(a_groups, b_groups, tol):
    cand = []
    for i, ga in enumerate(a_groups):
        for j, gb in enumerate(b_groups):
            d = math.hypot(ga["center"][0] - gb["center"][0],
                           ga["center"][1] - gb["center"][1])
            if d <= tol:
                cand.append((round(d, 3), i, j))
    cand.sort()
    ua, ub, pairs = set(), set(), []
    for _d, i, j in cand:
        if i in ua or j in ub:
            continue
        ua.add(i)
        ub.add(j)
        pairs.append((a_groups[i], b_groups[j]))
    only_a = [g for i, g in enumerate(a_groups) if i not in ua]
    only_b = [g for j, g in enumerate(b_groups) if j not in ub]
    return pairs, only_a, only_b


def compare(a_entities, b_entities, a_origin, b_origin, doc=None, tol=None):
    """跨版比较箭头组。返回 {"findings", "consumed_a", "consumed_b", "n_a", "n_b"}。

    `consumed_*` 是 [(type, x, y)]，供调用方抑制 dxf_diff 的重复行。
    """
    tol = C.ARROW_MATCH_TOL if tol is None else tol
    ag = find_arrow_groups(a_entities, a_origin)
    bg = find_arrow_groups(b_entities, b_origin)
    _pairs, only_a, only_b = _pair(ag, bg, tol)

    findings = []
    if only_a or only_b:
        parts = ["前一版 %d 组、后一版 %d 组" % (len(ag), len(bg))]
        if only_a:
            parts.append("后一版缺少的 %d 组在 %s"
                         % (len(only_a), "、".join("@(%.1f,%.1f)" % g["center"]
                                                  for g in only_a)))
        if only_b:
            parts.append("前一版缺少的 %d 组在 %s"
                         % (len(only_b), "、".join("@(%.1f,%.1f)" % g["center"]
                                                   for g in only_b)))
        findings.append({
            "check": "剖切符号投影方向", "level": "diff",
            "text": ("剖切符号的投影方向箭头（实心箭头+端线）不一致：%s —— "
                     "缺少投影方向属图形表达缺失" % "；".join(parts)),
            "n_a": len(ag), "n_b": len(bg),
            "pos": (only_b[0]["center"] if only_b else only_a[0]["center"]),
        })

    def _consume(groups):
        out = []
        for g in groups:
            for m in g["members"]:
                out.append((m["type"], m["pos"]))
        return out

    return {"findings": findings,
            "consumed_a": _consume(only_a), "consumed_b": _consume(only_b),
            "n_a": len(ag), "n_b": len(bg)}


def summarize(entities, origin):
    """单版事实：本帧有几组实心箭头（不下结论）。"""
    gs = find_arrow_groups(entities, origin)
    return {"n_arrows": len(gs), "centers": [g["center"] for g in gs]}
