# -*- coding: utf-8 -*-
"""DXF → SVG 定位图（零依赖，纯文本内嵌进报告）。

## 为什么自研而不用现成渲染器

本机没有 matplotlib，`ezdxf.addons.drawing` 依赖它。而报告要"自包含、能发邮件"，
引一个大依赖不划算。我们只需要**看懂在哪**，不需要出版级效果：
线、圆、弧、折线、文字、实心块，按图层线宽/线型画出来就够。

## 关键点（都踩过）

1. **CAD 是 y 向上，SVG 是 y 向下** → 统一 `Y = (y1 - y) * scale`，否则整张图上下颠倒。
2. **块/标注/代理要展开**：`INSERT`（图框块）、`DIMENSION`（标注几何）、
   `ACAD_PROXY_ENTITY`（符号）本体都不是直接可画的线段，
   分别用 `virtual_entities()` / `ProxyGraphic(...).virtual_entities()` 展开。
   不展开的话，图上会**少掉标注和符号**——恰恰是审核结论指向的东西。
3. **线宽按图层解析**（1293 个实体全 BYLAYER）：不解析就全是最细线，粗细不分。
4. **圆弧用折线近似**（≤64 段）：`A` 命令的 sweep 标志在 y 翻转后容易画反，
   折线没有这个坑，文件也不大。
"""

import math

import constants as C

# 线型 → SVG dasharray（按 1 单位 ≈ 1mm 估算，够看出"虚线/点画线"）
_DASH = {
    "CENTER": "8 2 2 2",
    "CENTER2": "8 2 2 2",
    "DASHED": "5 3",
    "DASHED2": "5 3",
    "PHANTOM": "10 2 2 2 2 2",
    "PHANTOM4": "10 2 2 2 2 2",
    "DOT": "1 3",
    "DOT2": "1 3",
}


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _layer_props(e, doc):
    """图层的线宽/线型（BYLAYER 时解析图层定义）。"""
    lw, lt = C.SVG_DEFAULT_LW, None
    try:
        layer = doc.layers.get(e.dxf.layer)
        lw = layer.dxf.lineweight
        lt = layer.dxf.linetype
    except Exception:
        pass
    try:
        elw = e.dxf.get("lineweight", -1)
        if elw not in (-1, None):
            lw = elw
        elt = e.dxf.get("linetype", "BYLAYER")
        if elt and elt != "BYLAYER":
            lt = elt
    except Exception:
        pass
    if lw in (-1, None):
        lw = C.SVG_DEFAULT_LW
    return lw, lt


def _flatten_arc(cx, cy, r, a0, a1, step_deg):
    """圆弧折线化（CAD 角度为逆时针，度）。"""
    sweep = (a1 - a0) % 360.0
    if sweep < 1e-9:
        sweep = 360.0
    n = max(2, int(math.ceil(sweep / step_deg)))
    pts = []
    for i in range(n + 1):
        a = math.radians(a0 + sweep * i / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def collect_primitives(entities, doc, max_depth=2):
    """展开成基础图元：[{"k": kind, "pts"/..., "layer", "lw", "lt"}]。"""
    out = []

    def add(kind, layer, lw, lt, **kw):
        kw.update({"k": kind, "layer": layer, "lw": lw, "lt": lt})
        out.append(kw)

    def walk(e, depth):
        t = e.dxftype()
        lw, lt = _layer_props(e, doc)
        try:
            if t == "LINE":
                s, en = e.dxf.start, e.dxf.end
                add("poly", e.dxf.layer, lw, lt, pts=[(s.x, s.y), (en.x, en.y)])
            elif t == "CIRCLE":
                c = e.dxf.center
                add("circle", e.dxf.layer, lw, lt, c=(c.x, c.y), r=e.dxf.radius)
            elif t == "ARC":
                c = e.dxf.center
                pts = _flatten_arc(c.x, c.y, e.dxf.radius,
                                   e.dxf.start_angle, e.dxf.end_angle,
                                   C.SVG_ARC_STEP_DEG)
                add("poly", e.dxf.layer, lw, lt, pts=pts)
            elif t == "LWPOLYLINE":
                pts = [(p[0], p[1]) for p in e.get_points("xy")]
                if e.closed and pts:
                    pts = pts + [pts[0]]
                add("poly", e.dxf.layer, lw, lt, pts=pts)
            elif t == "POLYLINE":
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
                if getattr(e, "is_closed", False) and pts:
                    pts = pts + [pts[0]]
                add("poly", e.dxf.layer, lw, lt, pts=pts)
            elif t == "SPLINE":
                pts = [(p.x, p.y) for p in e.flattening(C.SVG_SPLINE_TOL)]
                add("poly", e.dxf.layer, lw, lt, pts=pts)
            elif t == "SOLID":
                pts = []
                for name in ("vtx0", "vtx1", "vtx2", "vtx3"):
                    try:
                        v = getattr(e.dxf, name)
                        pts.append((v.x, v.y))
                    except Exception:
                        pass
                add("solid", e.dxf.layer, lw, lt, pts=pts)
            elif t == "TEXT":
                ins = e.dxf.insert
                add("text", e.dxf.layer, lw, lt, p=(ins.x, ins.y),
                    text=e.dxf.text, h=float(e.dxf.get("height", 2.5) or 2.5),
                    rot=float(e.dxf.get("rotation", 0.0) or 0.0))
            elif t == "MTEXT":
                ins = e.dxf.insert
                add("text", e.dxf.layer, lw, lt, p=(ins.x, ins.y),
                    text=(e.plain_text() or ""), h=float(e.dxf.get("char_height", 2.5) or 2.5),
                    rot=float(e.dxf.get("rotation", 0.0) or 0.0))
            elif t in ("INSERT", "DIMENSION") and depth < max_depth:
                for v in e.virtual_entities():
                    walk(v, depth + 1)
            elif t == "ACAD_PROXY_ENTITY" and depth < max_depth:
                from ezdxf.proxygraphic import ProxyGraphic
                data = getattr(e, "proxy_graphic", None)
                if data:
                    for v in ProxyGraphic(data, doc).virtual_entities():
                        walk(v, depth + 1)
        except Exception:
            return

    for e in entities:
        walk(e, 0)
    return out


def render_svg(prims, box, width=None, markers=None, bg="#ffffff"):
    """把基础图元渲染成 SVG 字符串。

    `box` = (x0,y0,x1,y1) 图框范围（CAD 坐标）；
    `markers` = [{"pos": (x,y), "n": 序号, "level": "high|diff|medium|info"}]
    """
    width = int(C.SVG_WIDTH_PX if width is None else width)
    x0, y0, x1, y1 = box
    w = max(1e-6, x1 - x0)
    h = max(1e-6, y1 - y0)
    s = width / w
    height = int(round(h * s))

    def X(x):
        return (x - x0) * s

    def Y(y):
        return (y1 - y) * s

    out = ["<svg xmlns='http://www.w3.org/2000/svg' width='%d' height='%d' "
           "viewBox='0 0 %d %d' font-family='sans-serif'>" % (width, height, width, height),
           "<rect x='0' y='0' width='%d' height='%d' fill='%s'/>" % (width, height, bg)]

    for p in prims:
        lw = max(float(p.get("lw") or C.SVG_DEFAULT_LW), 0) / 100.0 * s
        lw = max(0.4, min(lw, 3.0))
        dash = ""
        lt = (p.get("lt") or "").upper()
        for key, arr in _DASH.items():
            if lt.startswith(key):
                dash = " stroke-dasharray='%s'" % arr
                break
        k = p["k"]
        if k == "poly":
            pts = p.get("pts") or []
            if len(pts) < 2:
                continue
            d = " ".join("%.2f,%.2f" % (X(px), Y(py)) for px, py in pts)
            out.append("<polyline points='%s' fill='none' stroke='#1f2328' "
                       "stroke-width='%.2f'%s/>" % (d, lw, dash))
        elif k == "circle":
            cx, cy = p["c"]
            out.append("<circle cx='%.2f' cy='%.2f' r='%.2f' fill='none' stroke='#1f2328' "
                       "stroke-width='%.2f'%s/>" % (X(cx), Y(cy), p["r"] * s, lw, dash))
        elif k == "solid":
            pts = p.get("pts") or []
            if len(pts) >= 3:
                d = " ".join("%.2f,%.2f" % (X(px), Y(py)) for px, py in pts)
                out.append("<polygon points='%s' fill='#1f2328' stroke='none'/>" % d)
        elif k == "text":
            txt = " ".join(str(p.get("text") or "").split())
            if not txt:
                continue
            fs = max(4.0, min(p["h"] * s * 1.15, 60.0))
            px, py = p["p"]
            rot = float(p.get("rot") or 0.0)
            tr = " transform='rotate(%.1f %.2f %.2f)'" % (-rot, X(px), Y(py)) if rot else ""
            out.append("<text x='%.2f' y='%.2f' font-size='%.1f' fill='#30363d'%s>%s</text>"
                       % (X(px), Y(py), fs, tr, _esc(txt[:60])))

    # 结论定位标记（编号与表格行对应）
    colors = {"high": "#b93a3a", "diff": "#4a6fa5", "medium": "#b07d1f", "info": "#8a8a8a"}
    for m in markers or []:
        mx, my = m["pos"]
        col = colors.get(m.get("level"), "#8a8a8a")
        cx, cy = X(mx), Y(my)
        out.append("<circle cx='%.2f' cy='%.2f' r='9' fill='%s' fill-opacity='0.18' "
                   "stroke='%s' stroke-width='1.2'/>" % (cx, cy, col, col))
        out.append("<text x='%.2f' y='%.2f' font-size='10' fill='%s' "
                   "text-anchor='middle'>%s</text>"
                   % (cx, cy + 3.4, col, _esc(m.get("n", ""))))

    out.append("</svg>")
    return "\n".join(out)


def content_box(prims, box, margin=None, clamp=None):
    """把图框范围与实际内容求并集，避免把图框外沿/标注裁掉。

    实测：图框块的边框比"插入点 + 420×297"外扩 25mm，
    只按图框矩形做 viewBox 会把图框线和部分标注切掉。
    同时对极端值做夹取（clamp），避免一个游离图元把整张图缩得很小。
    """
    margin = C.SVG_BOX_MARGIN if margin is None else margin
    clamp = C.SVG_BOX_CLAMP if clamp is None else clamp
    x0, y0, x1, y1 = box
    xs, ys = [x0, x1], [y0, y1]
    for p in prims:
        pts = []
        if p["k"] == "poly" or p["k"] == "solid":
            pts = p.get("pts") or []
        elif p["k"] == "circle":
            cx, cy = p["c"]
            r = p["r"]
            pts = [(cx - r, cy - r), (cx + r, cy + r)]
        elif p["k"] == "text":
            pts = [p["p"]]
        for x, y in pts:
            if x0 - clamp <= x <= x1 + clamp:
                xs.append(x)
            if y0 - clamp <= y <= y1 + clamp:
                ys.append(y)
    return (min(xs) - margin, min(ys) - margin,
            max(xs) + margin, max(ys) + margin)


def render_frame(entities, doc, box, width=None, markers=None):
    prims = collect_primitives(entities, doc)
    return render_svg(prims, content_box(prims, box), width=width, markers=markers)


def crop_svg(entities, doc, center, size=160.0, width=640, markers=None):
    """以 center 为中心裁一块 size(mm) 见方的特写。

    为什么需要：A3 整框渲染后，`2-6±0.1` 这种小字只有几像素，人工核对没法看。
    特写只保留与裁剪区相交的实体，viewBox 锁定裁剪区（不用 content_box，
    否则一个小图元会把视野拉回全图）。
    """
    from ezdxf import bbox as _bbox
    cx, cy = center
    box = (cx - size / 2.0, cy - size / 2.0, cx + size / 2.0, cy + size / 2.0)
    x0, y0, x1, y1 = box
    keep = []
    for e in entities:
        try:
            bb = _bbox.extents([e])
        except Exception:
            continue
        if not bb.has_data:
            continue
        if (bb.extmax.x >= x0 and bb.extmin.x <= x1
                and bb.extmax.y >= y0 and bb.extmin.y <= y1):
            keep.append(e)
    if not keep:
        return ""
    return render_svg(collect_primitives(keep, doc), box,
                      width=width, markers=markers)
