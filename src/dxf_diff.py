# -*- coding: utf-8 -*-
"""DXF 矢量差分（M10 · 图形类差异检出）。

用途：同一零件的两个 DXF 版本（正确版 / 待审版）做**矢量属性级**对比。
补的是 OCR 文本差分做不到的那 2/3（线型、线宽、图层、图元缺失、剖面线方向）。

## 为什么这条线值得做（实测依据 2026-11-26）

`CAD图纸集_T01-T05.dxf` 里，图框 `ZwmFrameMain_4_A3` 与 `ZwmFrameMain_A3`：
- 实体总数**完全相同**（各 188）
- 但 `CIRCLE` 3 vs 6、`ACAD_PROXY_ENTITY` 11 vs 8 → 同一零件的正误两版

且这些属性都可直接读、零噪声：
- 线型：`CENTER2` / `DASHED2` / `PHANTOM4`（显式字符串）
- 线宽：`lineweight` 50 / 25（整数）
- 剖面线方向：`HATCH.pattern.lines[0].angle`（实测 45.0）
→ 比让 VLM 看图判断"这条线是不是细实线"可靠得多。

## 两条硬约束

1. **用图框原点归一化坐标**。两版图框在模型空间的位置不同
   （实测一字不差的两份图，图框原点差 328mm），绝对坐标不可比。
2. **不做模糊容差匹配**。矢量坐标是精确的，容差只用于吸收重画的舍入误差（1mm）。
   容差放大会把"相邻的两个圆"误配成"同一个圆移了位"。

## 输出

    changed  同位置同类型、但属性不同（图层/线型/线宽/几何参数/文字）
    missing  正确版有、待审版没有（图元被删，如"Ø20 圆缺失"）
    extra    待审版多出来的
"""

import ezdxf  # noqa: F401  (调用方可能只传实体)
import dim_text  # noqa: E402

# ---------- 定位基准与比较容差 ----------
# 阈值统一来自 constants（其值来自 config/thresholds.json）
import constants as C  # noqa: E402

POS_TOL = C.POS_TOL    # mm，吸收重画的舍入误差，不做模糊匹配
_COORD_RND = 2         # 坐标舍入位数（写进结果，避免浮点脏数据）

# 需要比较的属性字段
ATTR_FIELDS = ("layer", "linetype", "lineweight")

def _dist(a, b):
    return ((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2) ** 0.5


# 尺寸类几何参数：变化超过此比例视为「不是同一个图元」
# （实测动机：T02 同心圆圆心全同，r=10 与 r=40 相距 0，纯位置配对会硬配成
#  "半径 10→40"，而它们本来是"一个圆没了、另一个圆多了"）
SIZE_KEYS = ("radius", "length")
SIZE_MAX_CHANGE = C.SIZE_MAX_CHANGE


def _geom_key(sig):
    """几何参数的稳定序列化（用于"几何完全相同"判定）。"""
    import json as _json
    return _json.dumps(sig.get("geom") or {}, sort_keys=True, ensure_ascii=False)


def _move_key(sig):
    """移动配对的键：只取"关键尺寸"，不要求全部属性相同。

    实测动机（2026-11-26 T01）：局部放大图整体偏移 14mm，
    其中 `DIMENSION 42` 两版 measurement 相同、但 text 呈现不同，
    用严格几何键配不上 → 被报成"仅A有 + 仅B有"两条噪声。
    → 移动配对只需"是同一类、同一图层、同一关键尺寸"，位移由后续聚合表达。
    """
    g = sig.get("geom") or {}
    t = sig.get("type")
    if t == "DIMENSION":
        core = ("meas", g.get("measurement"))
    elif t in ("CIRCLE", "ARC"):
        core = ("radius", g.get("radius"))
    elif t == "LINE":
        core = ("length", g.get("length"))
    elif t in ("TEXT", "MTEXT"):
        core = ("text", g.get("text"))
    elif t == "HATCH":
        core = ("pattern", g.get("pattern"))
    else:
        core = ("none", None)
    return (t, sig.get("layer"), core)


def _size_ok(a, b):
    """尺寸类参数是否仍在"同一个图元"的合理范围内（变化 ≤ 50%）。"""
    ga, gb = a.get("geom") or {}, b.get("geom") or {}
    for k in SIZE_KEYS:
        va, vb = ga.get(k), gb.get(k)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            m = max(abs(va), abs(vb), 1e-9)
            if abs(va - vb) / m > SIZE_MAX_CHANGE:
                return False
    return True


def _diff_fields(ok_sig, ng_sig):
    """比较两个已配对实体的属性，返回变化字段列表 [{field, ok, ng}]。"""
    out = []
    for f in ATTR_FIELDS:
        if ok_sig.get(f) != ng_sig.get(f):
            out.append({"field": f, "ok": ok_sig.get(f), "ng": ng_sig.get(f)})
    g1, g2 = ok_sig.get("geom") or {}, ng_sig.get("geom") or {}
    for k in sorted(set(g1) | set(g2)):
        if g1.get(k) != g2.get(k):
            out.append({"field": k, "ok": g1.get(k), "ng": g2.get(k)})
    return out


def diff_entities(ok_entities, ng_entities, ok_origin=(0, 0), ng_origin=(0, 0),
                  tol=POS_TOL, skip_layers=None, move_tol=None):
    """对比两版图元（三遍匹配）。

    第一遍 严格位置匹配（tol）→ 比属性
    第二遍 **移动配对**：位置没对上、但「类型+图层+几何参数」完全相同的项，
           按最近距离配成 MOVED（实测：T01 局部放大图整体偏移 (4,14)，
           若不识别，44 个图元会变成 44 missing + 44 extra 的噪声）
    第三遍 剩余 → missing / extra

    参数：
        ok_entities / ng_entities: ezdxf 实体列表（同一图框内的）
        ok_origin / ng_origin:     各自图框左下角在图元坐标系中的位置
        tol:                        严格配对容差（mm）
        skip_layers:                跳过的图层（图框/标题栏不属于零件内容）；
                                    缺省取 config/template.json 的图框层，不写死层名
        move_tol:                   移动配对的最大位移（mm），默认取图框对角线的 40%

    返回 {"changed", "moved", "missing", "extra", "stats"}
    """
    if skip_layers is None:
        import settings as _settings
        skip_layers = ((_settings.template().get("frame") or {}).get("layer", "图框层"),)

    def _keep(e):
        return e.dxf.get("layer", None) not in set(skip_layers or ())

    ok_entities = [e for e in ok_entities if _keep(e)]
    ng_entities = [e for e in ng_entities if _keep(e)]

    ok_sigs = [signature(e, ok_origin) for e in ok_entities]
    ng_sigs = [signature(e, ng_origin) for e in ng_entities]

    if move_tol is None:
        move_tol = 200.0   # mm；A3 图框 420×297，对角 515 的 40% 约 206

    # 按类型分组后组内最近邻一对一配对（贪心，距离升序 → 确定性）
    by_type_ng = {}
    for j, s in enumerate(ng_sigs):
        by_type_ng.setdefault(s["type"], []).append(j)

    used_ng = set()
    used_ok = set()
    pairs = []

    # ---- 阶段 A：同类型 + **几何完全相同** + 位置接近 → 直接配对 ----
    # 这一步专治"同心圆"：圆心相同、只靠位置无法区分，必须先按几何锁定同一图元。
    shape_ok = {}
    for i, o in enumerate(ok_sigs):
        shape_ok.setdefault((o["type"], _geom_key(o)), []).append(i)
    for j, n in enumerate(ng_sigs):
        if j in used_ng:
            continue
        key = (n["type"], _geom_key(n))
        cand = [(_dist(ok_sigs[i], n), i) for i in shape_ok.get(key, [])
                if i not in used_ok]
        cand = [(d, i) for d, i in cand if d <= tol]
        cand.sort()
        if cand:
            d, i = cand[0]
            used_ok.add(i)
            used_ng.add(j)
            pairs.append((i, j, d))

    # ---- 阶段 B：同类型 + 位置接近 + 尺寸仍在合理范围 → 配对（几何有变化）----
    for i, o in enumerate(ok_sigs):
        if i in used_ok:
            continue
        cand = []
        for j in by_type_ng.get(o["type"], []):
            if j in used_ng:
                continue
            d = _dist(o, ng_sigs[j])
            if d <= tol and _size_ok(o, ng_sigs[j]):
                cand.append((d, j))
        cand.sort()
        for d, j in cand:
            if j in used_ng:
                continue
            used_ng.add(j)
            used_ok.add(i)
            pairs.append((i, j, d))
            break

    # ---- 第二遍：移动配对（同类型 + 同图层 + 几何参数完全相同）----
    import json as _json

    moved_pairs = []
    shape_ng = {}
    for j, s in enumerate(ng_sigs):
        if j in used_ng:
            continue
        shape_ng.setdefault(_move_key(s), []).append(j)

    for i, o in enumerate(ok_sigs):
        if i in used_ok:
            continue
        key = _move_key(o)
        cand = [( _dist(o, ng_sigs[j]), j) for j in shape_ng.get(key, [])
                if j not in used_ng]
        cand = [(d, j) for d, j in cand if d <= move_tol]
        cand.sort()
        if cand:
            d, j = cand[0]
            used_ng.add(j)
            used_ok.add(i)
            moved_pairs.append((i, j, d))

    changed, moved, missing, extra = [], [], [], []
    paired_ok = {i for i, _j, _d in pairs}

    for i, j, d in pairs:
        fields = _diff_fields(ok_sigs[i], ng_sigs[j])
        if not fields:
            continue
        o = ok_sigs[i]
        changed.append({
            "type": o["type"],
            "x": o["x"], "y": o["y"],
            "fields": [f["field"] for f in fields],
            "detail": fields,
            "dist": _round(d, 3),
            "ok": o, "ng": ng_sigs[j],
        })

    for i, j, d in moved_pairs:
        o, n = ok_sigs[i], ng_sigs[j]
        moved.append({
            "type": o["type"],
            "x": o["x"], "y": o["y"],
            "ng_x": n["x"], "ng_y": n["y"],
            "shift_x": _round(n["x"] - o["x"], 1),
            "shift_y": _round(n["y"] - o["y"], 1),
            "shift": _round(d, 1),
            "layer": o["layer"],
        })

    for i, o in enumerate(ok_sigs):
        if i in paired_ok or i in used_ok:
            continue
        missing.append({"type": o["type"], "x": o["x"], "y": o["y"],
                        "layer": o["layer"], "geom": o["geom"],
                        "note": "正确版有此图元，待审版没有（可能被删/被替换）"})

    for j, s in enumerate(ng_sigs):
        if j in used_ng:
            continue
        extra.append({"type": s["type"], "x": s["x"], "y": s["y"],
                      "layer": s["layer"], "geom": s["geom"],
                      "note": "待审版多出的图元"})

    # 稳定排序：先按位置（y 降序→图面从上到下），再 x，再类型
    def _k(it):
        return (-round(it["y"], 1), round(it["x"], 1), it["type"])

    changed.sort(key=_k)
    moved.sort(key=_k)
    missing.sort(key=_k)
    extra.sort(key=_k)

    stats = {
        "n_ok": len(ok_sigs),
        "n_ng": len(ng_sigs),
        "matched": len(pairs),
        "changed": len(changed),
        "moved": len(moved),
        "missing": len(missing),
        "extra": len(extra),
        "tol": tol,
        "move_tol": move_tol,
        "skipped_layers": list(skip_layers or ()),
    }
    return {"changed": changed, "moved": moved, "missing": missing,
            "extra": extra, "stats": stats}


def merge_move_groups(groups, pad=25.0):
    """把 bbox 相近的移动组合并（同一区域被"缩放+平移"时，不同位置位移量不同）。

    实测（2026-11-26 T01）：局部放大图整体做了缩放+平移，
    不同图元的位移量分别是 (-3.2,-14.0) / (+2.5,-19.7) / (+2.4,-8.4)，
    被拆成 3 组零碎提示。按区域合并后报告一条更贴近实质：
    「该区域整体变形/位移，共 N 个图元」。

    合并后的 dx/dy 给出**范围**（不是单一值），并标注 is_region=True。
    """
    out = []
    for g in groups:
        g = dict(g)
        g["items"] = list(g.get("items") or [])
        placed = False
        for m in out:
            b1, b2 = g["bbox"], m["bbox"]
            if not (b1[2] + pad < b2[0] or b2[2] + pad < b1[0]
                    or b1[3] + pad < b2[1] or b2[3] + pad < b1[1]):
                m["items"].extend(g["items"])
                m["n"] += g["n"]
                m["types"] = sorted(set(m["types"]) | set(g["types"]))
                m["bbox"] = [min(b1[0], b2[0]), min(b1[1], b2[1]),
                             max(b1[2], b2[2]), max(b1[3], b2[3])]
                m["dxs"].append(g.get("dx", 0.0))
                m["dys"].append(g.get("dy", 0.0))
                placed = True
                break
        if not placed:
            g["dxs"] = [g.get("dx", 0.0)]
            g["dys"] = [g.get("dy", 0.0)]
            out.append(g)
    for m in out:
        dxs, dys = m.pop("dxs"), m.pop("dys")
        m["dx_range"] = [_round(min(dxs), 1), _round(max(dxs), 1)]
        m["dy_range"] = [_round(min(dys), 1), _round(max(dys), 1)]
        m["dx"] = _round(sum(dxs) / len(dxs), 1)
        m["dy"] = _round(sum(dys) / len(dys), 1)
        m["is_region"] = len(set((round(x, 1), round(y, 1))
                                 for x, y in zip(dxs, dys))) > 1
    out.sort(key=lambda g: -g["n"])
    return out


def summarize_moves(moved, min_group=3, tol=2.0):
    """把 moved 按"一致的偏移向量"聚类，聚合为区域级结论。

    实测动机：T01 局部放大图整体偏移 (4,14)，44 个图元同向偏移。
    逐条列 44 行没有意义，聚合为「某区域整体偏移 (dx,dy)，N 个图元」才对人工有用。
    """
    groups = []
    for it in moved:
        sx, sy = it["shift_x"], it["shift_y"]
        placed = False
        for g in groups:
            if abs(g["dx"] - sx) <= tol and abs(g["dy"] - sy) <= tol:
                g["items"].append(it)
                n = len(g["items"])
                g["dx"] = (g["dx"] * (n - 1) + sx) / n
                g["dy"] = (g["dy"] * (n - 1) + sy) / n
                placed = True
                break
        if not placed:
            groups.append({"dx": sx, "dy": sy, "items": [it]})
    out = [{"dx": _round(g["dx"], 1), "dy": _round(g["dy"], 1),
            "n": len(g["items"]),
            "types": sorted({i["type"] for i in g["items"]}),
            "items": g["items"],
            "bbox": [min(i["x"] for i in g["items"]), min(i["y"] for i in g["items"]),
                     max(i["x"] for i in g["items"]), max(i["y"] for i in g["items"])]}
           for g in groups if len(g["items"]) >= min_group]
    out.sort(key=lambda g: -g["n"])
    return out


# ---------------- 兼容层（2026-11-26 解耦） ----------------
# 图框切分与几何签名已搬到 frames.py（主线地基）。这里 re-export，
# 旧调用点（section_probe / run_dxf_diff / 归档前的脚本）不至于立刻断。
# 新代码一律 `import frames`，不要再从这里取切分能力。
from frames import (  # noqa: E402,F401
    _anchor, _bbox_center, _cluster_boxes, _ent_box, _frames_by_anchor,
    _geom, _guess_paper, _round, signature, split_by_frames)
