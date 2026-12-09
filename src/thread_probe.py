# -*- coding: utf-8 -*-
"""螺纹画法 / 整圆↔3/4 弧转换（M14 · 图形表达语义）。

## 背景与实测（2026-11-26，`CAD图纸集_T01-T05.dxf`）

T02 端盖两版在主孔处只差一处形态：

| 版本 | 同一位置（圆心 193.8,119.6，r=23.3，2细线层） |
|---|---|
| 正确版（框架2） | **整圆** CIRCLE |
| 待审版（框架3） | **3/4 圆弧** ARC 277.3°→186.9°，扫掠 269.6° |

按 GB/T 4459.1，螺纹牙底线正是"约 3/4 圈细实线"，
所以这一处是"把普通孔/过渡圆弧画成了螺纹画法"——对应真值 **T02-6**。

## 为什么只做跨版、不做单版判定（重要负面结论）

一开始想加"3/4 弧 + 无螺纹标注 → 报警"，普查 9 个图框后**否掉了**：

| 图框 | 3/4 弧 | 螺纹标注 | 说明 |
|---|---|---|---|
| 框架1/5（T01 两版） | 251.5° r=24 细线 | 无 | **正确版也有**，规则会误伤 |
| 框架3（T02 待审） | 269.6° r=23.3 细线 | 无 | 真值 T02-6 |
| 框架4（T03） | 270° r=2/3 共 11 处 | `4*M6 EQS`、`4*M4` | 正常螺纹孔 |
| 框架6/7（T04） | 252.5° r=30 粗线 | `M20-6H` | 正常螺纹 |

→ "3/4 弧"本身**不是**错误特征（正确图上普遍存在），
  单版判定缺少"这里本该怎么画"的参照，属能力边界。
  真正确定的是**同一特征在两版之间从整圆变成了 3/4 弧**。

## 判据

同一图框坐标系下：
- A 有整圆（CIRCLE），B 在同圆心（≤ THREAD_CENTER_TOL）、同半径（≤ THREAD_RADIUS_TOL）
  处只有一段扫掠 ≈270°（THREAD_SWEEP_MIN~MAX）的 ARC；
- 两侧有效线宽相同（BYLAYER 按图层解析）——同一特征、只是画法变了。

命中则报"整圆 → 3/4 圆弧（螺纹牙底线画法）"，并**吃掉** dxf_diff 原本会分别报出的
"仅A有 CIRCLE / 仅B有 ARC"两行（盲区 32：同一次改动不许拆成多条）。
"""

import constants as C

_BYLAYER = -1


def sweep_deg(arc):
    """ARC 的扫掠角（0~360）。start=350,end=20 → 30。"""
    try:
        a0 = float(arc.dxf.start_angle)
        a1 = float(arc.dxf.end_angle)
    except Exception:
        return None
    return round((a1 - a0) % 360.0, 3)


def eff_lineweight(e, doc):
    """有效线宽：BYLAYER(-1) 时按图层解析。

    实测本图全部实体 BYLAYER，图层线宽 50（0.5mm 粗）/25（0.25mm 细）；
    只看实体自身字段会得到一片 -1，无法比较（盲区 18：别让"默认值"掩盖事实）。
    """
    lw = e.dxf.get("lineweight", _BYLAYER)
    if lw in (_BYLAYER, None):
        try:
            lw = doc.layers.get(e.dxf.layer).dxf.lineweight
        except Exception:
            return None
    return lw


def _rel(pt, origin):
    return (round(pt[0] - origin[0], 3), round(pt[1] - origin[1], 3))


def _near(a, b, tol):
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _circles(entities, doc, origin):
    out = []
    for e in entities:
        if e.dxftype() != "CIRCLE":
            continue
        c = e.dxf.center
        out.append({
            "handle": str(e.dxf.get("handle", "")),
            "type": "CIRCLE", "layer": e.dxf.layer,
            "center": _rel((c.x, c.y), origin),
            "radius": round(float(e.dxf.radius), 3),
            "lw": eff_lineweight(e, doc),
            "raw": e,
        })
    return out


def _arcs(entities, doc, origin):
    out = []
    for e in entities:
        if e.dxftype() != "ARC":
            continue
        sw = sweep_deg(e)
        if sw is None:
            continue
        c = e.dxf.center
        out.append({
            "handle": str(e.dxf.get("handle", "")),
            "type": "ARC", "layer": e.dxf.layer,
            "center": _rel((c.x, c.y), origin),
            "radius": round(float(e.dxf.radius), 3),
            "sweep": sw,
            "lw": eff_lineweight(e, doc),
            "raw": e,
        })
    return out


def _is_three_quarter(arc):
    return C.THREAD_SWEEP_MIN <= arc["sweep"] <= C.THREAD_SWEEP_MAX


def find_conversions(a_entities, b_entities, a_origin, b_origin, doc):
    """找出"整圆 ↔ 3/4 弧"的成对变化。

    返回 {"findings": [...], "consumed_a": [...], "consumed_b": [...]}
    consumed_* 是 (type, x, y)（相对图框），供调用方抑制 dxf_diff 的重复行。
    """
    ca = _circles(a_entities, doc, a_origin)
    cb = _circles(b_entities, doc, b_origin)
    aa = [x for x in _arcs(a_entities, doc, a_origin) if _is_three_quarter(x)]
    ab = [x for x in _arcs(b_entities, doc, b_origin) if _is_three_quarter(x)]

    findings, consumed_a, consumed_b = [], [], []

    def _match(circles, arcs):
        cand = []
        for i, c in enumerate(circles):
            for j, x in enumerate(arcs):
                if c["lw"] is not None and x["lw"] is not None and c["lw"] != x["lw"]:
                    continue
                if not _near(c["center"], x["center"], C.THREAD_CENTER_TOL):
                    continue
                dr = abs(c["radius"] - x["radius"])
                if dr > C.THREAD_RADIUS_TOL:
                    continue
                cand.append((round(dr, 3), c["handle"], x["handle"], i, j))
        cand.sort()
        used_c, used_x, out = set(), set(), []
        for _dr, _hc, _hx, i, j in cand:
            if i in used_c or j in used_x:
                continue
            used_c.add(i)
            used_x.add(j)
            out.append((circles[i], arcs[j]))
        return out

    for c, x in _match(ca, ab):              # 前版整圆 → 后版 3/4 弧
        findings.append(_finding(c, x, "整圆", "3/4 圆弧"))
        consumed_a.append(("CIRCLE", c["center"]))
        consumed_b.append(("ARC", x["center"]))
    for c, x in _match(cb, aa):              # 前版 3/4 弧 → 后版整圆（反向也报）
        findings.append(_finding(c, x, "整圆", "3/4 圆弧", reverse=True))
        consumed_a.append(("ARC", x["center"]))
        consumed_b.append(("CIRCLE", c["center"]))

    return {"findings": findings, "consumed_a": consumed_a, "consumed_b": consumed_b}


def _finding(circle, arc, frm, to, reverse=False):
    x, y = arc["center"]
    txt = ("同一位置 @(%.1f,%.1f) r=%.2f：%s → %s（扫掠 %.1f°，螺纹牙底线画法）；"
           "%s（线宽 %s）→ %s（线宽 %s）"
           % (x, y, circle["radius"], frm, to, arc["sweep"],
              circle["layer"], circle["lw"], arc["layer"], arc["lw"]))
    return {
        "check": "画法语义（整圆/3/4 弧）", "level": "diff",
        "handles": (circle["handle"], arc["handle"]),
        "pos": (round(x, 1), round(y, 1)),
        "sweep": arc["sweep"], "reverse": reverse,
        "text": txt,
    }


def check_single_version(entities, doc):
    """单版能给出的事实（不做判定）。

    只回报"存在几处 3/4 弧"，**不下结论**：普查实测正确图上同样存在，
    单版无法区分"螺纹孔"与"过渡圆弧"（能力边界写进报告）。
    """
    arcs = [x for x in _arcs(entities, doc, (0.0, 0.0)) if _is_three_quarter(x)]
    return {"n_three_quarter": len(arcs),
            "arcs": [{"pos": a["center"], "radius": a["radius"],
                      "sweep": a["sweep"], "layer": a["layer"]} for a in arcs]}
