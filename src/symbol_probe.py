# -*- coding: utf-8 -*-
"""符号几何探针（M12 · 符号方向 / 构成一致性）。

补的是「符号朝向了哪边」这一类肉眼易漏、文本差分检不出的问题：
粗糙度符号与数值次序颠倒、锥度三角形尖端反向。

## 为什么可行（2026-11-26 实测，`CAD图纸集_T01-T05.dxf`）

这些符号在 DXF 里是 `ACAD_PROXY_ENTITY`（第三方 CAD 插件的自定义对象），
看着"没有几何"。实际 `proxy_graphic` 里存了**完整的虚拟图元**：
`POLYLINE`（符号本体）+ `TEXT`（数值）。ezdxf 可解码：

    ProxyGraphic(e.proxy_graphic, doc).virtual_entities()

9 个图框共 **96 个**代理符号，其中粗糙度 53 个、锥度 2 个，全部可解码。

## 核心判据：把符号换算到「文本局部坐标系」

以数值文本的插入点为原点、按文本旋转角建局部系（u = 阅读方向，v = 文本上方），
再比较符号本体的折线点集。实测结果：

| 图框 | 粗糙度符号数 | 局部形状 | 异常 |
|---|---|---|---|
| 框架1/5（T01 两版） | 3 / 3 | 全部 `[(-9.9,-1.5),(-7.0,-6.5),(-0.6,4.5),(9.2,4.5)]` | 0 |
| 框架2（T02 正确版） | 6 | 同上 | 0 |
| **框架3（T02 待审版）** | 6 | 5 个同上，1 个为 180° 旋转 | **1**（Ra 6.3） |
| 框架4（T03 单版） | 10 | 同上 | 0 |
| 框架6（T04 正确版） | 7 | 同上 | 0 |
| **框架7（T04 待审版）** | 7 | 6 个同上，1 个为 180° 旋转 | **1**（Ra 1.6） |
| 框架8/9（T05 两版） | 4 / 4 | 同上 | 0 |

→ 与客户真值 **T02-4「粗糙度 6.3 符号与数值相反」、T04-4「粗糙度标注方向不正确」完全对上**，
且 53 个符号零误报。

## 三条设计约束

1. **只比几何，不补几何**（自检清单盲区 12）：本模块不"纠正"符号，只报"与图中多数不一致"。
2. **图内惯例优先**（单版可用）：同一图框内同类符号的局部形状应一致，由多数派确定惯例；
   样本不足（< MIN_SAMPLES）时**明示不判**，不猜。
3. **构成差异单列**：填充/额外线段属于"数据确有不同"，不是"方向错误"；
   只在双版差分里作为 `diff` 级事实报出，不与方向判定混为一谈。

## 能力边界

- 只认**代理实体里的符号**；若符号被炸开成散线（explode），无法归组，本模块不覆盖。
- 只判"与图内多数相反"，不判"是否符合 GB/T 131 的某一具体等级"（那需要标准符号库比对）。
- 锥度符号每图仅 1 个时无图内惯例可比，只能在双版差分中报"尖端方向相反"。
"""

import math
import re

import constants as C

# 文本族识别（通用正则，不绑定任何一张图的具体数值）
_FAMILY = (
    ("roughness", re.compile(r"^\s*(?:Ra|Rz|R)\s*([0-9]+(?:[.][0-9]+)?)\s*$", re.I)),
    ("taper", re.compile(r"^\s*([0-9]+(?:[.][0-9]+)?)\s*[:：]\s*([0-9]+(?:[.][0-9]+)?)\s*$")),
)


def classify_text(text):
    """按文本内容判定符号族。返回 (kind, value)；无法识别返回 (None, None)。

    kind: "roughness"（粗糙度，value=数值）| "taper"（锥度，value="a:b"）
    """
    t = (text or "").strip()
    if not t:
        return None, None
    for kind, pat in _FAMILY:
        m = pat.match(t)
        if m:
            if kind == "roughness":
                return kind, m.group(1)
            return kind, "%s:%s" % (m.group(1), m.group(2))
    return None, None


# ---------------- 取几何 ----------------

def extract_symbols(entities, doc):
    """从实体流里抽取"带文字的代理符号"。

    `doc` **必须传**（不设默认值）：proxy_graphic 里的文本按 DXF 版本决定编码
    （<R2007 为 cp1252、≥R2007 为 utf-8），传 None 会按 R2000 解码，
    含中文的符号文本会变乱码 —— 这正是"参数缺失静默降级"那一类坑（盲区 18）。

    返回 (symbols, skipped)。`skipped` 按原因计数，**不静默丢弃**（盲区 15）：
        no_proxy_graphic / decode_error / no_text / no_shape / unknown_family
    """
    from ezdxf.proxygraphic import ProxyGraphic
    from ezdxf import bbox

    syms, skipped = [], {}
    for e in entities:
        try:
            if e.dxftype() != "ACAD_PROXY_ENTITY":
                continue
        except Exception:
            continue

        def _skip(reason):
            skipped[reason] = skipped.get(reason, 0) + 1

        data = getattr(e, "proxy_graphic", None)
        if not data:
            _skip("no_proxy_graphic")
            continue
        try:
            vs = list(ProxyGraphic(data, doc).virtual_entities())
        except Exception:
            _skip("decode_error")
            continue

        texts, polys, n_hatch = [], [], 0
        for v in vs:
            t = v.dxftype()
            if t == "TEXT":
                texts.append({"text": v.dxf.text,
                              "at": (v.dxf.insert.x, v.dxf.insert.y),
                              "rot": round(float(v.dxf.get("rotation", 0.0) or 0.0), 2),
                              "h": float(v.dxf.get("height", 0.0) or 0.0)})
            elif t == "POLYLINE":
                polys.append([(float(q.x), float(q.y)) for q in v.points()])
            elif t == "HATCH":
                n_hatch += 1

        if not texts:
            _skip("no_text")
            continue
        if not polys:
            _skip("no_shape")
            continue

        # 一个代理里可能有多段文字（形位公差框有 7 段）；取**能识别成符号族**的那段，
        # 不能盲取第一段（否则公差框永远落进 unknown_family）。
        kind = value = None
        hit = None
        for t in texts:
            kind, value = classify_text(t["text"])
            if kind is not None:
                hit = t
                break
        if kind is None:
            _skip("unknown_family")
            continue

        try:
            bb = bbox.extents([e])
            center = (bb.center.x, bb.center.y) if bb.has_data else hit["at"]
        except Exception:
            center = hit["at"]

        syms.append({
            "handle": str(e.dxf.get("handle", "")),
            "layer": e.dxf.get("layer", ""),
            "kind": kind,
            "value": value,
            "text": hit["text"].strip(),
            "anchor": hit["at"],
            "rot": hit["rot"],
            "height": hit["h"],
            "center": center,
            "polys": polys,
            "n_hatch": n_hatch,
        })
    return syms, skipped


# ---------------- 局部坐标系 ----------------

def _rot(p, deg):
    a = math.radians(deg)
    return (p[0] * math.cos(a) - p[1] * math.sin(a),
            p[0] * math.sin(a) + p[1] * math.cos(a))


def local_shape(rec, poly):
    """把一条折线换算到「文本局部坐标系」并舍入。

    原点 = 文本插入点，轴向按 -rotation 旋转。这样同一符号无论在图上是
    横排还是竖排，局部形状都应完全相同；方向错了才会不同。
    """
    ax, ay = rec["anchor"]
    rnd = C.SYMBOL_SHAPE_RND
    return [(round(u, 2), round(v, 2))
            for u, v in (_rot((x - ax, y - ay), -rec["rot"]) for x, y in poly)]


def _closed(shape):
    """首尾重合 → 视为闭合三角形。"""
    if len(shape) < 3:
        return False
    (x0, y0), (x1, y1) = shape[0], shape[-1]
    return abs(x0 - x1) <= 1e-6 and abs(y0 - y1) <= 1e-6


def v_shape(rec):
    """粗糙度符号的 V 形本体（4 点、不闭合）。找不到返回 None。"""
    for poly in rec["polys"]:
        if len(poly) == 4:
            s = local_shape(rec, poly)
            if not _closed(s):
                return s
    return None


def tri_shape(rec):
    """锥度符号的三角形本体（首尾重合的 4 点折线）。找不到返回 None。"""
    for poly in rec["polys"]:
        if len(poly) == 4:
            s = local_shape(rec, poly)
            if _closed(s):
                return s
    return None


def body_shape(rec):
    """按符号族取"方向判据"形状。"""
    if rec["kind"] == "taper":
        return tri_shape(rec)
    return v_shape(rec)


def core_shape(shape):
    """去掉"随数值长度变化"的尾段，只留方向判据本体。

    实测教训（2026-11-26）：粗糙度符号的最后一段是**延伸线**，其长度随数值文本宽度
    变化（`Ra 3.2` 尾端 u=9.2，`Ra 12.5` 尾端 u=10.4），若参与比较，
    同图所有 `Ra 12.5` 都会被误判为"形状不同"（首版实测 6 个假阳性）。
    延伸线与文本基线平行（尾段两端 v 近似相等），据此识别并剔除。
    闭合三角形（锥度）末点与首点重合，同样只留 3 个顶点。
    """
    if not shape or len(shape) != 4:
        return shape
    if _closed(shape):
        return shape[:-1]
    (_, v1), (_, v2) = shape[-2], shape[-1]
    if abs(v1 - v2) <= C.SYMBOL_TAIL_DV:
        return shape[:-1]
    return shape


# ---------------- 形状距离与变体判定 ----------------

def shape_dist(a, b):
    """点集 Hausdorff 距离（对称、max-of-min）。

    不比较点的**顺序**：只关心"形状长什么样"。
    """
    if not a or not b:
        return float("inf")

    def _one(p, q):
        return max(min(math.hypot(px - qx, py - qy) for qx, qy in q) for px, py in p)

    return max(_one(a, b), _one(b, a))


def _centroid(shape):
    n = float(len(shape))
    return (sum(p[0] for p in shape) / n, sum(p[1] for p in shape) / n)


def center_shape(shape):
    """平移到质心 —— 方向判定只看"形状本身"，不看它离数值多远。"""
    cu, cv = _centroid(shape)
    return [(u - cu, v - cv) for u, v in shape]


def body_side(shape):
    """符号本体相对数值文本的方位：+1 = 位于阅读方向之后，-1 = 之前，0 = 居中。

    粗糙度符号规范是"符号在前、数值在后"（GB/T 131），侧别是方向判据的一部分：
    若只做质心对齐，会把"符号跑到数值另一侧"误判成"形状相同"。
    """
    cu = _centroid(shape)[0]
    if abs(cu) <= C.SYMBOL_SIDE_EPS:
        return 0
    return 1 if cu > 0 else -1


def rotate180(shape):
    return [(-u, -v) for u, v in shape]


def mirror_x(shape):
    return [(-u, v) for u, v in shape]


def classify_variant(shape, ref, tol=None, use_side=True):
    """判定 shape 相对 ref 的形态。返回 (variant, dist)。

    variant: "same" | "rot180" | "mirror" | "other"
    - rot180 → 符号与数值的次序颠倒（真值 T02-4 / T04-4 的形态）

    判据 = （质心对齐后的形状, 本体相对文本的侧别）。两步都必需：
    只比形状会漏掉"同一形状但跑到数值另一侧"；只比锚点坐标会把平移误当旋转。
    """
    tol = C.SYMBOL_SHAPE_TOL if tol is None else tol
    a, r = center_shape(shape), center_shape(ref)
    # 镜像与 180° 旋转都会把本体换到数值另一侧；两者的区别只在形状上。
    cands = (("same", r, body_side(ref)), ("rot180", rotate180(r), -body_side(ref)),
             ("mirror", mirror_x(r), -body_side(ref)))
    scored = []
    for name, cand, ref_side in cands:
        d = shape_dist(a, cand)
        # 侧别不符 → 距离补一个大数，等价于"这一档不成立"，但仍保留数值供报告。
        # 仅对"符号在前、数值在后"有明确规范的族启用（粗糙度）；锥度的数值框在符号内部，
        # 侧别无意义，启用会把它误挡在 rot180 之外。
        bad_side = use_side and body_side(shape) != ref_side
        penalty = C.SYMBOL_SIDE_PENALTY if bad_side else 0.0
        scored.append((round(d, 3) + penalty, name, d))
    scored.sort(key=lambda t: (t[0], t[1]))
    total, name, raw = scored[0]
    return (name if total <= tol else "other"), raw


def _medoid(items):
    """确定性代表形状：到其他形状距离和最小者；并列按 handle 排序，不吃遍历顺序。"""
    best = None
    for rec in items:
        s = core_shape(body_shape(rec))
        total = sum(shape_dist(s, core_shape(body_shape(o))) for o in items if o is not rec)
        key = (round(total, 3), rec["handle"])
        if best is None or key < best[0]:
            best = (key, rec)
    return best[1] if best else None


# ---------------- 图内一致性（单版可用） ----------------

def check_consistency(symbols, tol=None, min_samples=None):
    """检查同一图框内同类符号的局部形状是否一致。

    返回 {"judged": bool, "n": 可判符号数, "by_kind": {...}, "findings": [...],
          "reason": 不判时的说明}

    `judged=False` 时 findings 必为空，并给出原因（样本不足 / 无可解码形状），
    **不把"没判"说成"没问题"**（盲区 5）。
    """
    # 容差与图比例无关：按符号文本高度折算（h=3.5 时 0.3h≈1.05mm，与旧绝对值等价）
    given_tol = tol
    min_n = C.SYMBOL_MIN_SAMPLES if min_samples is None else int(min_samples)

    usable = [r for r in symbols if core_shape(body_shape(r)) is not None]
    # 抽到了符号但本体不是"4 点折线"（例如被炸开成多段）→ 不参与判定，
    # 但必须计数上报，不能被 by_kind 悄悄吞掉（盲区 15）。
    excluded = len(symbols) - len(usable)
    kinds = sorted({r["kind"] for r in usable})
    if not kinds:
        return {"judged": False, "n": 0, "by_kind": {}, "findings": [],
                "n_excluded": excluded,
                "reason": "无可解码的符号本体（代理实体缺失或格式不支持）"}

    findings, by_kind = [], {}
    judged_any = False
    for kind in kinds:
        group = [r for r in usable if r["kind"] == kind]
        by_kind[kind] = len(group)
        if len(group) < min_n:
            by_kind[kind + "_status"] = "样本不足(%d<%d)，不做一致性判定" % (len(group), min_n)
            continue
        judged_any = True
        ref_rec = _medoid(group)
        ref = core_shape(body_shape(ref_rec))
        for rec in group:
            if rec is ref_rec:
                continue
            _tol = given_tol if given_tol is not None else C.rel_shape_tol(rec.get("height"))
            variant, dist = classify_variant(core_shape(body_shape(rec)), ref, _tol,
                                             use_side=(kind == "roughness"))
            if variant == "same":
                continue
            findings.append(_finding(rec, variant, dist, len(group), kind))

    reason = "" if judged_any else "每个符号族的样本数都不足 %d，不做判定" % min_n
    return {"judged": judged_any, "n": len(usable), "by_kind": by_kind,
            "findings": findings, "reason": reason, "n_excluded": excluded}


_VARIANT_CN = {
    "rot180": "旋转 180°（数值与符号的次序颠倒）",
    "mirror": "镜像",
    "other": "形状与图中多数同类符号不同",
}


def _finding(rec, variant, dist, n_group, kind):
    what = "粗糙度" if kind == "roughness" else ("锥度" if kind == "taper" else kind)
    x, y = rec["center"]
    return {
        "check": "符号方向自洽",
        "level": "medium",
        "kind": kind,
        "variant": variant,
        "symbol": rec["text"],
        "handle": rec["handle"],
        "pos": (round(x, 1), round(y, 1)),
        "dist": round(dist, 2),
        "text": ("%s符号 %s @(%.1f,%.1f) 的朝向与图中其他 %d 处同类符号不一致：%s，"
                 "需确认是否标错" % (what, rec["text"], x, y, n_group - 1,
                                   _VARIANT_CN.get(variant, variant))),
    }


# ---------------- 双版差分（需要两版） ----------------

def _angle_diff(a, b):
    """圆周差：359.99° 与 0° 是同一方向，不能直接相减（实测 -1.4e-14 被算成 360）。

    自检清单盲区 24 同族问题：周期量必须先折回再比较。
    """
    d = abs(float(a) - float(b)) % 360.0
    return min(d, 360.0 - d)


def _norm_center(rec, origin):
    return (rec["center"][0] - origin[0], rec["center"][1] - origin[1])


def _pair(a_syms, b_syms, a_origin, b_origin, tol=None):
    """按（族, 数值）+ 归一化位置贪心配对。返回 (pairs, only_a, only_b)。"""
    cand = []
    for i, a in enumerate(a_syms):
        ax, ay = _norm_center(a, a_origin)
        for j, b in enumerate(b_syms):
            if (a["kind"], a["value"]) != (b["kind"], b["value"]):
                continue
            bx, by = _norm_center(b, b_origin)
            d = math.hypot(ax - bx, ay - by)
            # 配对容差随图比例走（文本高度的 6 倍），不再写死 20mm
            limit = tol if tol is not None else max(
                C.rel_pair_tol(a.get("height")), C.rel_pair_tol(b.get("height")))
            if d <= limit:
                cand.append((round(d, 3), a["handle"], b["handle"], i, j))
    cand.sort()
    used_a, used_b, pairs = set(), set(), []
    for _d, _ha, _hb, i, j in cand:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        pairs.append((a_syms[i], b_syms[j]))
    only_a = [s for i, s in enumerate(a_syms) if i not in used_a]
    only_b = [s for j, s in enumerate(b_syms) if j not in used_b]
    return pairs, only_a, only_b


def diff_symbols(a_syms, b_syms, a_origin, b_origin, tol=None, pair_tol=None):
    """双版符号差分：方向/构成/位置。

    返回 {"pairs": n, "findings": [...], "only_a": [...], "only_b": [...]}
    只报"数据确实不同"，不判定谁对谁错；措辞用 `diff` 级。
    """
    pairs, only_a, only_b = _pair(a_syms, b_syms, a_origin, b_origin, pair_tol)

    findings = []
    for a, b in pairs:
        sa, sb = core_shape(body_shape(a)), core_shape(body_shape(b))
        diffs = []
        if sa is not None and sb is not None:
            _tol = tol if tol is not None else C.rel_shape_tol(
                max(a.get("height") or 0, b.get("height") or 0))
            variant, dist = classify_variant(sb, sa, _tol,
                                             use_side=(a["kind"] == "roughness"))
            if variant != "same":
                diffs.append("朝向%s" % _VARIANT_CN.get(variant, "不同"))
        if _angle_diff(a["rot"], b["rot"]) > C.SYMBOL_ROT_TOL:
            diffs.append("文本旋转 %.0f°→%.0f°" % (a["rot"], b["rot"]))
        if a["n_hatch"] != b["n_hatch"]:
            diffs.append("填充 %d→%d" % (a["n_hatch"], b["n_hatch"]))
        if len(a["polys"]) != len(b["polys"]):
            diffs.append("图元 %d→%d 段" % (len(a["polys"]), len(b["polys"])))
        # 纯位移不在这里报：视图/局部放大图整体挪位已由 dxf_diff 的区域聚合表达，
        # 再报一遍是重复噪声（自检清单盲区 32：同一次改动不许拆成多条）。
        if not diffs:
            continue
        ax, ay = _norm_center(a, a_origin)
        bx, by = _norm_center(b, b_origin)
        mv = math.hypot(ax - bx, ay - by)
        if mv > C.SYMBOL_MOVE_TOL:
            diffs.append("位置偏移 (%+.1f,%+.1f) mm" % (bx - ax, by - ay))
        x, y = b["center"]
        findings.append({
            "check": "双版符号差分", "level": "diff", "kind": a["kind"],
            "symbol": b["text"], "pos": (round(x, 1), round(y, 1)),
            "handles": (a["handle"], b["handle"]),
            "text": "符号 %s @(%.1f,%.1f)：%s" % (b["text"], x, y, "；".join(diffs)),
        })

    def _one_side(rec, which):
        # 不带 handles：单边增删不允许被"图内自洽"去重吃掉（那是两条不同的事实）
        x, y = rec["center"]
        return {"check": "双版符号差分", "level": "diff", "kind": rec["kind"],
                "symbol": rec["text"], "pos": (round(x, 1), round(y, 1)),
                "text": "仅%s有符号 %s @(%.1f,%.1f)" % (which, rec["text"], x, y)}

    findings += [_one_side(r, "前一版") for r in only_a]
    findings += [_one_side(r, "后一版") for r in only_b]
    return {"pairs": len(pairs), "findings": findings,
            "only_a": only_a, "only_b": only_b}


def summarize(symbols, skipped=None):
    """覆盖情况摘要（写给报告，避免"没报"被误读成"没问题"）。"""
    by_kind = {}
    for r in symbols:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    return {"n_symbols": len(symbols), "by_kind": by_kind,
            "skipped": dict(skipped or {})}
