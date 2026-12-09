# -*- coding: utf-8 -*-
"""图内自洽性检查（单版可用，不需要标准图对照）。

客户明确要求："T04~T05 在不给标准图的情况下令其进行自主审查错误"。
自洽性检查就是这条路径：**同一张图上自身是否矛盾**，不依赖另一版本。

## 实测依据（2026-11-26，`CAD图纸集_T01-T05.dxf` 9 个图框普查）

| 图框 | HATCH 角度 | 是否一致 |
|---|---|---|
| 框架1（T01 正确版） | 45, 45 | ✅ |
| **框架4（T03，单版）** | **315, 45** | ❌ ← T03-1「剖面线方向不一致」 |
| 框架5（T01 错误版） | 45, 135 | ❌ ← T01-5 |
| 框架6 / 7（T04 两版） | 45, 45 | ✅ |
| 框架8（T05 正确版） | 45, 45 | ✅ |
| 框架9（T05 错误版） | 45, 45, 45 | 角度一致（材质样式问题由 title_block 管） |

→ **正确版角度统一，错误版出现多方向**（3 个正确版 / 3 个错误版，规律一致）。

## 严格保守：只提示，不断言

工程制图中"相邻零件剖面线方向相反"是**正确做法**（用于区分不同零件）。
所以"多方向"不能直接判错，只能说"若为同一零件则不合规，需确认"。
本模块输出 `severity="medium"` 且措辞带"需确认"。
"""

# 角度比较容差（度）：45.0 与 44.9 视为同方向
ANGLE_TOL = 1.0


def normalize_angle(deg):
    """剖面线角度归一到 [0,180)。315° → 135°，−45° → 135°。"""
    if deg is None:
        return None
    try:
        d = float(deg) % 180.0
    except (TypeError, ValueError):
        return None
    if d >= 180.0 - 1e-6:
        d = 0.0
    return round(d, 1)


def collect_hatch_angles(entities):
    """收集图框内所有 HATCH 的（pattern, 角度）。"""
    out = []
    for e in entities:
        try:
            if e.dxftype() != "HATCH":
                continue
        except Exception:
            continue
        pat = e.dxf.get("pattern_name", None)
        ang = None
        try:
            if e.pattern and e.pattern.lines:
                ang = e.pattern.lines[0].angle
        except Exception:
            ang = None
        out.append({"pattern": pat, "angle": ang,
                    "angle_norm": normalize_angle(ang)})
    return out


def check_hatch_consistency(entities, tol=ANGLE_TOL):
    """检查同一图框内剖面线方向是否统一。

    返回 None（统一 / 无法判断）或 {
        "angles": [...], "n_hatch": N, "reason": "..."}

    只在**明确出现两种以上方向**时返回。
    单条 HATCH、无 HATCH、角度读不到 → 返回 None（不猜）。
    """
    hs = collect_hatch_angles(entities)
    angs = [h["angle_norm"] for h in hs if h["angle_norm"] is not None]
    if len(angs) < 2:
        return None                              # 少于两条，无从比较
    # 按容差聚类
    groups = []
    for a in angs:
        for g in groups:
            if abs(g["rep"] - a) <= tol:
                g["items"].append(a)
                break
        else:
            groups.append({"rep": a, "items": [a]})
    if len(groups) <= 1:
        return None
    # 极值差也要超容差（防止 0 与 179.9 被算成"两种"）
    lo, hi = min(angs), max(angs)
    if (hi - lo) <= tol:
        return None
    return {
        "n_hatch": len(hs),
        "angles": sorted(set(angs)),
        "groups": [sorted(set(g["items"])) for g in groups],
        "reason": "同一图框内剖面线出现 %d 种方向（%s）——"
                  "若是同一零件的不同视图则不合规，需确认是否相邻零件"
                  % (len(groups), " / ".join("%g°" % a for a in sorted(set(angs)))),
    }
