# -*- coding: utf-8 -*-
"""stp_measure.py — 从 STEP/STP 三维数模量出**可裁决的几何事实**。

为什么需要它
------------
需求目录里除了图纸，常带一份 `.stp`。它是**同一需求的几何表达**（用户定调：
"STP 可解析 = 权威数据"），不是旁证附件。图纸给规格约束，数模给几何形状。

它对本链路的独特价值：**不经过任何 OCR/VLM**，所以不受"L1 错读 + 坐标错位"
那套失效模式影响。2026-12-07 本需求实测：图纸真值 792.2，L1 读成 704.2，
正是 STP 三实体长度 792.2/792.3/793.2 把真值钉住的。

边界（写死）
------------
1. 只出**几何事实**（长度、直径、包围盒、体积），不猜图号、材质、公差。
   STEP 里没有 PMI/文字时，这些给不出，也不许编。
2. 单位：AP203 惯例 mm；能解析到 SI_UNIT/CONVERSION_BASED_UNIT 就如实带出，
   解析不到就标 `unit_confidence="assumed_mm"`，下游要能看到这是假设。
3. 失败不阻断主链路：读不出就返回 `ok=False` + 原因，L4 不接几何、流程照走。

依赖：OCP（OpenCASCADE Python 绑定）可用时走真实 B-rep；不可用时退化为
正则读点云/圆柱面（只能给包围盒与直径，仍比"没有"强）。
"""
import os
import re

_CACHE = {}

# 常见 STEP 单位 → mm 换算
_UNIT_MM = {"MILLI": 1.0, "CENTI": 10.0, "DECI": 100.0, "KILO": 1000.0,
            "MICRO": 0.001, "NANO": 1e-6}


def _unit_of(text):
    """从 STEP 头部/实例里找长度单位。返回 (factor_to_mm, confidence)。"""
    m = re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'([^']*)'\s*,\s*#\d+\s*\)", text)
    if m and "INCH" in m.group(1).upper():
        return 25.4, "declared"
    if re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'INCH'", text, re.I):
        return 25.4, "declared"
    m = re.search(r"SI_UNIT\s*\(\s*\.?(MILLI|CENTI|DECI|KILO|MICRO|NANO)?\.?\s*,\s*\.METRE\.", text)
    if m:
        return _UNIT_MM.get((m.group(1) or "").upper(), 1.0), "declared"
    return 1.0, "assumed_mm"


def _diameters_by_regex(text):
    """从 CYLINDRICAL_SURFACE 的半径反算直径（去重、按值排序）。"""
    rs = []
    for m in re.finditer(r"CYLINDRICAL_SURFACE\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*,\s*"
                         r"([0-9.eE+-]+)\s*\)", text):
        try:
            rs.append(float(m.group(2)))
        except ValueError:
            continue
    out = {}
    for r in rs:
        d = round(r * 2.0, 3)
        out[d] = out.get(d, 0) + 1
    return [{"value": d, "count": out[d]} for d in sorted(out)]


def _points_bbox(text):
    xs, ys, zs = [], [], []
    for m in re.finditer(r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(([^)]*)\)\s*\)", text):
        try:
            v = [float(x) for x in m.group(1).split(",")]
        except ValueError:
            continue
        if len(v) == 3:
            xs.append(v[0]); ys.append(v[1]); zs.append(v[2])
    if not xs:
        return None
    return [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]


def _bnd_xyz(bb):
    """取 Bnd_Box 的 (x0,y0,z0,x1,y1,z1)。

    兼容两代 OCP：旧版 `bb.Get()` 返回 6 元组；新版（cadquery-ocp 7.x）
    返回 `Bnd_Box::Limits` 对象，解包会抛 "Unregistered type: Bnd_Box::Limits"。
    新版用 `CornerMin()/CornerMax()` 取端点。
    """
    try:
        v = bb.Get()
        if isinstance(v, tuple) and len(v) == 6:
            return v
    except Exception:
        pass
    lo, hi = bb.CornerMin(), bb.CornerMax()
    return (lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z())


def _solids_by_ocp(path):
    """真实 B-rep：每个实体的包围盒 + 体积（OCP 不可用返回 None）。"""
    try:
        from OCP.STEPControl import STEPControl_Reader
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
    except Exception:
        return None
    r = STEPControl_Reader()
    if r.ReadFile(path) != 1:          # IFSelect_RetDone
        return None
    r.TransferRoots()
    shp = r.OneShape()
    ex = TopExp_Explorer(shp, TopAbs_SOLID)
    out, i = [], 0
    while ex.More():
        s = ex.Current()
        bb = Bnd_Box()
        BRepBndLib.Add_s(s, bb)
        x0, y0, z0, x1, y1, z1 = _bnd_xyz(bb)
        g = GProp_GProps()
        BRepGProp.VolumeProperties_s(s, g)
        i += 1
        out.append({"i": i, "bbox": [x0, y0, z0, x1, y1, z1],
                    "size": [x1 - x0, y1 - y0, z1 - z0],
                    "volume": abs(g.Mass())})
        ex.Next()
    if not out:
        # 没有 SOLID：退到整形状包围盒（线框/曲面数模也能量外形）
        bb = Bnd_Box()
        BRepBndLib.Add_s(shp, bb)
        x0, y0, z0, x1, y1, z1 = _bnd_xyz(bb)
        out.append({"i": 1, "bbox": [x0, y0, z0, x1, y1, z1],
                    "size": [x1 - x0, y1 - y0, z1 - z0], "volume": None})
    return out


def measure(path, use_ocp=True):
    """量一个 STEP 文件 → {"ok", "file", "unit", "solids", "measures", "engine", "note"}。

    measures 是**可裁决的**几何事实列表：
      {"kind":"length",   "value":792.2, "src":"stp:<file>#solid2.length"}
      {"kind":"diameter", "value":25.6,  "src":"stp:<file>#cyl25.6"}
    """
    if not os.path.exists(path):
        return {"ok": False, "file": path, "note": "文件不存在", "measures": []}
    key = (os.path.abspath(path), os.path.getmtime(path))
    if key in _CACHE:
        return _CACHE[key]

    try:
        with open(path, "r", encoding="latin-1", errors="replace") as f:
            text = f.read()
    except Exception as e:
        return {"ok": False, "file": path, "note": "读取失败：%s" % e, "measures": []}

    unit_k, unit_conf = _unit_of(text)
    name = os.path.basename(path)
    measures, solids, engine = [], [], "regex"

    got = _solids_by_ocp(path) if use_ocp else None
    if got:
        engine = "OCP"
        solids = got
        for s in got:
            dims = [d * unit_k for d in s["size"]]
            # 轴向长度 = 最长边（管类件近似成立；不做主轴分解，避免过度解释）
            longest = max(dims) if dims else 0.0
            if longest > 0:
                measures.append({"kind": "length", "value": round(longest, 2),
                                 "src": "stp:%s#solid%d.length" % (name, s["i"]),
                                 "detail": {"size": [round(d, 2) for d in dims]}})
    else:
        bb = _points_bbox(text)
        if bb:
            dims = [(bb[3] - bb[0]) * unit_k, (bb[4] - bb[1]) * unit_k, (bb[5] - bb[2]) * unit_k]
            longest = max(dims)
            if longest > 0:
                measures.append({"kind": "length", "value": round(longest, 2),
                                 "src": "stp:%s#bbox.length" % name,
                                 "detail": {"size": [round(d, 2) for d in dims]}})

    for d in _diameters_by_regex(text):
        measures.append({"kind": "diameter", "value": round(d["value"] * unit_k, 3),
                         "src": "stp:%s#cyl%.3f" % (name, d["value"]),
                         "detail": {"count": d["count"]}})

    # 同一数值多种来源只留一个（长度和直径撞值时分别保留，kind 不同）
    seen, uniq = set(), []
    for m in measures:
        k = (m["kind"], round(m["value"], 2))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(m)

    out = {"ok": bool(uniq), "file": path, "name": name,
           "unit": "mm", "unit_factor": unit_k, "unit_confidence": unit_conf,
           "engine": engine, "solids": solids, "measures": uniq,
           "n_solids": len(solids) if solids else (1 if uniq else 0),
           "note": "" if uniq else "未能量出任何几何值（可能非实体数模/解析失败）"}
    _CACHE[key] = out
    return out


def find_sibling(path):
    """在图纸同目录找同名/任一 STP/STEP（需求包常见组织方式）。"""
    d = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(d):
        return []
    out = []
    for fn in sorted(os.listdir(d)):
        if fn.lower().endswith((".stp", ".step")):
            out.append(os.path.join(d, fn))
    return out
