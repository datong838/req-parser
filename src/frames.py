# -*- coding: utf-8 -*-
"""frames.py — 图框切分与图元定位（主线地基，从 dxf_diff 抽出）。

为什么单独一层
--------------
`dxf_diff` 是"双版矢量差分"的审计模块（方案 §8.5 计划归档），但它的 666 行里
掺着主线必需的**图框切分**与**几何签名**：`feature_extract` / `build_review_pack` /
`run_validate` 都靠它把一张 DXF 拆成 N 张图纸。
这就是 R16 说的"主线偷依赖分支"——不解耦，审计侧永远删不掉。

2026-11-26 抽出：几何签名（_anchor/_geom/signature）+ 图框切分（策略 A 块 / 策略 B 锚点）。
`dxf_diff` 反向从本模块 import，旧调用点仍可用（re-export），但主线一律改用 frames。
"""

import constants as C  # noqa: E402
import dim_text  # noqa: E402  (_geom 比较标注文字时用；漏了会被 except 吞成"字段缺失")

POS_TOL = C.POS_TOL
_COORD_RND = 2


def _round(v, n=_COORD_RND):
    return round(float(v), n)


def _bbox_center(e):
    """兜底定位：实体包围盒中心。"""
    from ezdxf import bbox as _bbox
    try:
        bb = _bbox.extents([e])
        if bb.has_data:
            c = bb.center
            return (c.x, c.y)
    except Exception:
        pass
    return (0.0, 0.0)


def _anchor(e, origin):
    """实体的定位基准点（相对图框原点）。"""
    ox, oy = origin
    t = e.dxftype()
    try:
        if t in ("CIRCLE", "ARC"):
            c = e.dxf.center
            return (_round(c.x - ox), _round(c.y - oy))
        if t == "LINE":
            s, en = e.dxf.start, e.dxf.end
            return (_round((s.x + en.x) / 2.0 - ox), _round((s.y + en.y) / 2.0 - oy))
        if t == "DIMENSION":
            p = e.dxf.text_midpoint
            return (_round(p.x - ox), _round(p.y - oy))
        if t in ("TEXT", "MTEXT", "INSERT", "ATTDEF", "ATTRIB"):
            p = e.dxf.insert
            return (_round(p.x - ox), _round(p.y - oy))
        if t == "LWPOLYLINE":
            pts = list(e.get_points("xy"))
            if pts:
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                return (_round(sum(xs) / len(xs) - ox), _round(sum(ys) / len(ys) - oy))
    except Exception:
        pass
    cx, cy = _bbox_center(e)
    return (_round(cx - ox), _round(cy - oy))


def _geom(e):
    """类型相关的几何/内容参数（用于判断"同位置但被改动"）。"""
    t = e.dxftype()
    g = {}
    try:
        if t == "CIRCLE":
            g["radius"] = _round(e.dxf.radius)
        elif t == "ARC":
            g["radius"] = _round(e.dxf.radius)
            g["start_angle"] = _round(e.dxf.start_angle, 1)
            g["end_angle"] = _round(e.dxf.end_angle, 1)
        elif t == "LINE":
            s, en = e.dxf.start, e.dxf.end
            dx, dy = en.x - s.x, en.y - s.y
            length = (dx * dx + dy * dy) ** 0.5
            import math
            # 无向角度归一到 [0,180)。**边界必须折回 0**：
            # atan2 在 dy≈0 时可能返回 +π 或 -π（取决于 ±0），
            # degrees 后 %180 会落在 180.0 或 0.0 → 同一条水平线被报成"方向改变"
            # （实测 T05 报出 3 条 `180.0→0.0` 假差异，就是这里）。
            ang = math.degrees(math.atan2(dy, dx)) % 180.0
            ang = round(ang, 1)
            if ang >= 179.9:
                ang = 0.0
            g["length"] = _round(length)
            g["angle_deg"] = _round(ang, 1)
        elif t == "TEXT":
            g["text"] = " ".join((e.dxf.text or "").split())
        elif t == "MTEXT":
            g["text"] = " ".join((e.plain_text() or "").split())
        elif t == "HATCH":
            g["pattern"] = e.dxf.get("pattern_name", None)
            angs = []
            try:
                pat = e.pattern
                if pat and pat.lines:
                    angs = sorted(_round(ln.angle, 1) for ln in pat.lines)
            except Exception:
                pass
            g["pattern_angle"] = angs[0] if angs else None
            g["n_pattern_lines"] = len(angs)
        elif t == "DIMENSION":
            meas = None
            try:
                meas = _round(e.get_measurement(), 4)
            except Exception:
                pass
            # 尺寸类型取低 4 位：dxf.dimtype 高位是标志位（如 32/160），
            # 直接比较会把 flag 差异当"类型变化"（实测 T02 报出 dimtype 32）。
            try:
                dtype = int(e.dxf.get("dimtype", 0)) & 0x0F
            except Exception:
                dtype = None
            # **标注文字必须纳入比较**：T05 两版唯一差异就是 text 里少了 %%c（φ），
            # 不提取 text 就完全漏检 T05-1「缺失直径符号」。
            try:
                txt = dim_text.plain(e.dxf.get("text", None), meas)
            except Exception:
                txt = None
            g["measurement"] = meas
            g["dimtype"] = dtype
            g["text"] = txt
        elif t == "INSERT":
            g["block"] = e.dxf.get("name", None)
        elif t == "SPLINE":
            g["degree"] = e.dxf.get("degree", None)
            g["n_fit"] = len(list(e.fit_points)) if hasattr(e, "fit_points") else None
    except Exception:
        pass
    return g


def signature(e, origin):
    """把实体压成可比对签名。（相对坐标 + 属性 + 几何）"""
    x, y = _anchor(e, origin)
    return {
        "type": e.dxftype(),
        "x": x,
        "y": y,
        "layer": e.dxf.get("layer", None),
        "linetype": e.dxf.get("linetype", None),          # BYLAYER 也算一个值，保守比
        "lineweight": e.dxf.get("lineweight", None),
        "geom": _geom(e),
    }


# ---------------- 按图框切分（供 CLI 使用） ----------------

# ================= 图框识别：策略 A（块） → 策略 B（锚点） =================
# 2026-11-26 留出集逼出来的：开发集图框是块引用，公司另外 9 组是**散线**，
# 只认 INSERT 会 0/18。策略 B 不猜图框矩形，而是用"图框标志图层"（标题栏）
# 聚类出每张图纸的锚点，再按最近锚点分桶——换企业模板只改关键字，不改逻辑。
def _ent_box(e):
    try:
        from ezdxf import bbox as _bb       # 局部导入：不依赖模块级别名（曾因别名不存在被 except 吞成 0）
        bb = _bb.extents([e])
        return (bb.extmin.x, bb.extmin.y, bb.extmax.x, bb.extmax.y) if bb.has_data else None
    except Exception:
        return None


def _cluster_boxes(boxes, gap):
    """按包围盒间隔聚类（并查集）。gap 是"两张图纸之间至少空多宽"。"""
    n = len(boxes)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n):
        xi0, yi0, xi1, yi1 = boxes[i]
        for j in range(i + 1, n):
            xj0, yj0, xj1, yj1 = boxes[j]
            if (xi0 - gap <= xj1 and xj0 <= xi1 + gap
                    and yi0 - gap <= yj1 and yj0 <= yi1 + gap):
                ra, rb = find(i), find(j)
                if ra != rb:
                    parent[rb] = ra
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(boxes[i])
    return list(groups.values())


def _guess_paper(w, h, papers):
    """按宽高（容差 3%）反推纸张；认不出就标 custom（不硬套 A3）。"""
    for name, size in papers.items():
        pw, ph = float(size[0]), float(size[1])
        for a, b in ((w, h), (h, w)):
            if abs(a - pw) <= pw * 0.03 and abs(b - ph) <= ph * 0.03:
                return name
    return "custom"


def _frames_by_anchor(msp, tpl):
    """策略 B：用图框标志图层（标题栏）聚类定锚点，再按最近锚点分桶。

    为什么不直接找矩形：企业图框尺寸非标准（实测 1107×872.8），
    写死"找 420×297 的矩形"必然失败。锚点法的前提只有一条：
    **每张图纸的标题栏都在自己的图框里**，这条对几乎所有制图规范成立。

    种子有两个来源（N-006，2026-11-27）：
      1. 图层名命中 anchor_layer_keywords（中文图：'图框'/'BORD' 层）
      2. **内容种子**：TEXT/MTEXT 内容命中 anchor_text_keywords
         （英文图：图层全在 '0' 上，标题栏词 Drawn By/Designed By 只在文本里）。
    英文标题栏图的实测：24 条标题栏文本四象限分布与 2×2 图纸网格对应——
    层名种子对它全盲（'图框' 层存在但空），内容种子是唯一锚点来源。
    词表全部走 template.json（换企业只改 JSON，不改这里）。
    """
    kw = [k.lower() for k in (tpl.get("anchor_layer_keywords")
                              or ["图框", "bord", "frame", "title"])]
    tk = [k.lower() for k in (tpl.get("anchor_text_keywords") or [])]
    # 必须 > 标题栏内部分区间隔、< 两页间距（实测组2：252 / 874 → 取 300）
    gap = float(tpl.get("anchor_gap", 300.0))     # mm，两张图纸之间的最小空白
    papers = tpl.get("paper") or {"A3": [420.0, 297.0]}

    seeds = []
    for e in msp:
        layer = (e.dxf.get("layer") or "").lower()
        hit_layer = any(k in layer for k in kw)
        hit_text = False
        if not hit_layer and tk and e.dxftype() in ("TEXT", "MTEXT"):
            try:
                txt = (e.dxf.get("text") or "")
                if e.dxftype() == "MTEXT":
                    # MTEXT 文本在 .text（含格式码），dxf.text 可能空
                    txt = txt or (e.text or "")
                low = txt.lower()
                hit_text = any(k in low for k in tk)
            except Exception:                # noqa: BLE001 —— 读文本失败不阻塞层名种子
                hit_text = False
        if not (hit_layer or hit_text):
            continue
        b = _ent_box(e)
        if b:
            seeds.append(b)
    if not seeds:
        return []

    clusters = _cluster_boxes(seeds, gap)
    anchors = []
    for c in clusters:
        x0 = min(b[0] for b in c); y0 = min(b[1] for b in c)
        x1 = max(b[2] for b in c); y1 = max(b[3] for b in c)
        anchors.append(((x0 + x1) / 2.0, (y0 + y1) / 2.0))
    anchors.sort(key=lambda p: (-p[1], p[0]))     # 确定性：上到下、左到右

    buckets = [[] for _ in anchors]
    for e in msp:
        sx = signature(e, (0, 0))
        best, bd = 0, None
        for i, (ax, ay) in enumerate(anchors):
            d = (sx["x"] - ax) ** 2 + (sx["y"] - ay) ** 2
            if bd is None or d < bd:
                best, bd = i, d
        buckets[best].append(e)

    frames = []
    for i, ents in enumerate(buckets):
        boxes = [b for b in (_ent_box(e) for e in ents) if b]
        if not boxes:
            continue
        x0 = min(b[0] for b in boxes); y0 = min(b[1] for b in boxes)
        x1 = max(b[2] for b in boxes); y1 = max(b[3] for b in boxes)
        if (x1 - x0) < 50 or (y1 - y0) < 50:
            continue                               # 太小的碎片不算一张图纸
        frames.append({"name": "anchor%02d" % (i + 1), "source": "anchor",
                       "paper": _guess_paper(x1 - x0, y1 - y0, papers),
                       "box": (x0, y0, x1, y1), "origin": (x0, y0),
                       "entities": ents})
    return frames


def split_by_frames(msp, template=None):
    """把模型空间实体按图框矩形分桶。

    返回 [{"name", "paper", "box", "origin", "entities"}]。

    图框的识别**不认字面量**，全部走 `config/template.json`：
      frame.layer            图框所在图层名
      frame.block_keywords   块名必须含其中之一（默认 "landscape"）
      frame.exclude_keywords 块名含这些则排除（标题栏/图样代号/附加栏）
      frame.paper            纸张 → 宽高（mm），按块名里的纸张代号匹配
      frame.default_paper    匹配不到时的兜底
    换一家企业的模板只改 JSON，不改这里（用户 2026-11-26 指出的过拟合问题）。
    """
    import settings as _settings
    tpl = (template or _settings.template().get("frame") or {})
    frame_layer = tpl.get("layer", "图框层")
    keywords = [k.lower() for k in (tpl.get("block_keywords") or ["landscape"])]
    excludes = [k.lower() for k in (tpl.get("exclude_keywords") or [])]
    papers = tpl.get("paper") or {"A3": [420.0, 297.0]}
    default_paper = tpl.get("default_paper") or "A3"

    frames = _frames_by_blocks(msp, tpl) if False else []
    for e in msp:
        if e.dxftype() != "INSERT":
            continue
        if e.dxf.get("layer") != frame_layer:
            continue
        name = e.dxf.get("name", "") or ""
        low = name.lower()
        if excludes and any(x in low for x in excludes):
            continue
        if keywords and not any(k in low for k in keywords):
            continue
        paper, size = default_paper, papers.get(default_paper, [420.0, 297.0])
        for key in sorted(papers, key=len, reverse=True):
            if key.lower() in low:
                paper, size = key, papers[key]
                break
        w, h = float(size[0]), float(size[1])
        x, y = e.dxf.insert.x, e.dxf.insert.y
        frames.append({"name": name, "paper": paper,
                       "box": (x, y, x + w, y + h), "origin": (x, y),
                       "entities": []})

    def _owner(x, y):
        for f in frames:
            x0, y0, x1, y1 = f["box"]
            if x0 - 5 <= x <= x1 + 5 and y0 - 5 <= y <= y1 + 5:
                return f
        return None

    if not frames:
        # 策略 B：图框不是块（散线/自定义尺寸）→ 用标题栏锚点分桶
        return _frames_by_anchor(msp, tpl)

    for e in msp:
        sx = signature(e, (0, 0))
        f = _owner(sx["x"], sx["y"])
        if f is not None:
            f["entities"].append(e)
    return frames
