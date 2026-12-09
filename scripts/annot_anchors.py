# -*- coding: utf-8 -*-
"""annot_anchors.py — 标注锚点检测（给"标注正确率"指标提供分母）。

为什么需要它：现有七项指标的 text_recall 用 PDF 文本层当分母，而 M50 这类图
图形区的尺寸标注是**曲线化**的（文本层 101 个 token 全是零件表/公差表/发行章），
于是"100% 召回"测的是标题栏，测不到交付标注（实测真账只有 26%）。

工程图的每个尺寸标注都带 `▽`（关键尺寸/焊接符号），形位公差带 `⊕/⌖` 框。
所以**标注实例数 = 这些符号的实例数**，可以在图像上数出来，不需要真值。

本模块只做"数"，不判断数值对错。
"""
import json
import math
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))


# ---------------------------------------------------------------- 图像通道

def _load_gray(png):
    # 不能用 cv2.imread：Windows 下中文路径直接返回 None（项目里已踩过）
    buf = np.fromfile(png, dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise IOError("读不到图: %s" % png)
    return img


def _binarize(gray):
    return cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]


def find_triangles(bw, min_side=16, max_side=110):
    """找 ▽ 三角（实心/空心都算）。

    判据（都被实测逼出来）：
    - 3 个顶点（`approxPolyDP` 容差 6%），允许 4 点（抗锯齿把一角切圆）
    - bbox 边长 16~110px（300dpi 下 ▽ 实测 30~45px；小于 16 是引线端点）
    - 面积/bbox面积 0.25~0.95（实心≈0.9、空心带字≈0.3~0.6、细长线头≈0.05）
    - 不是细长（min(w,h)/max(w,h) ≥ 0.45）——三角不会太扁
    """
    cnts, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        if not (min_side <= w <= max_side and min_side <= h <= max_side):
            continue
        if min(w, h) / float(max(w, h)) < 0.45:
            continue
        peri = cv2.arcLength(c, True)
        if peri < 50:
            continue
        ap = cv2.approxPolyDP(c, 0.06 * peri, True)
        if not (3 <= len(ap) <= 4):
            continue
        area = cv2.contourArea(c)
        if area <= 0:
            continue
        if not (0.25 <= area / float(w * h) <= 0.97):
            continue
        cx, cy = x + w / 2.0, y + h / 2.0
        out.append({"bbox": [x, y, x + w, y + h], "center": [round(cx, 1), round(cy, 1)],
                    "side": int(max(w, h)), "fill": round(area / float(w * h), 2),
                    "k": int(len(ap))})
    # 去重：同一位置被内外轮廓各报一次
    out.sort(key=lambda t: t["side"])
    keep = []
    for t in out:
        if any(abs(t["center"][0] - k["center"][0]) < t["side"] * 0.6 and
               abs(t["center"][1] - k["center"][1]) < t["side"] * 0.6 for k in keep):
            continue
        keep.append(t)
    return keep


def find_form_boxes(bw, min_w=60, max_w=420, min_h=18, max_h=70):
    """找形位公差框（矩形格，长宽比 2.5~12，内部有符号）。

    形位框是**细长矩形**：高度 = 字高（18~40px），宽度随基准个数 60~400px。
    """
    cnts, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        if not (min_w <= w <= max_w and min_h <= h <= max_h):
            continue
        ar = w / float(h)
        if not (2.2 <= ar <= 14):
            continue
        peri = cv2.arcLength(c, True)
        ap = cv2.approxPolyDP(c, 0.03 * peri, True)
        if len(ap) != 4:
            continue
        area = cv2.contourArea(c)
        if area / float(w * h) < 0.75:
            continue
        # 框线本身占面积很小 → 用"框内墨迹"判断是否真有内容
        inner = np.zeros_like(bw)
        cv2.rectangle(inner, (x + 4, y + 4), (x + w - 4, y + h - 4), 255, -1)
        ink = int(cv2.bitwise_and(bw, inner).sum() / 255)
        if ink < 40:
            continue
        out.append({"bbox": [x, y, x + w, y + h],
                    "center": [round(x + w / 2.0, 1), round(y + h / 2.0, 1)],
                    "ar": round(ar, 1), "ink": ink})
    out.sort(key=lambda t: -t["ink"])
    keep = []
    for t in out:
        if any(abs(t["center"][0] - k["center"][0]) < 20 and
               abs(t["center"][1] - k["center"][1]) < 20 for k in keep):
            continue
        keep.append(t)
    return keep


# ---------------------------------------------------------------- 契约通道

def contract_units(items, gap=70):
    """把契约条目聚成"标注单元"：同一处标注会被拆成 名义/±/前缀/基准 多条。

    用 bbox 中心距离聚类（单链，阈值 gap）。单位是页面像素。
    """
    pts = []
    for it in items:
        if (it.get("domain") or "") not in ("dimension", "tolerance"):
            continue
        b = it.get("bbox") or [0, 0, 0, 0]
        if not b or len(b) < 4 or b[2] <= b[0]:
            continue
        pts.append({"bbox": b, "cx": (b[0] + b[2]) / 2.0, "cy": (b[1] + b[3]) / 2.0,
                    "token": it.get("token"), "id": it.get("id")})
    units = []
    for p in pts:
        hit = None
        for u in units:
            if any(math.hypot(p["cx"] - q["cx"], p["cy"] - q["cy"]) <= gap for q in u["pts"]):
                hit = u
                break
        if hit is None:
            units.append({"pts": [p]})
        else:
            hit["pts"].append(p)
    for u in units:
        xs = [p["bbox"][0] for p in u["pts"]] + [p["bbox"][2] for p in u["pts"]]
        ys = [p["bbox"][1] for p in u["pts"]] + [p["bbox"][3] for p in u["pts"]]
        u["bbox"] = [min(xs), min(ys), max(xs), max(ys)]
        u["cx"] = sum(p["cx"] for p in u["pts"]) / len(u["pts"])
        u["cy"] = sum(p["cy"] for p in u["pts"]) / len(u["pts"])
        u["tokens"] = [p["token"] for p in u["pts"]]
        del u["pts"]
    return units


def match(anchors, units, radius=190):
    """锚点 → 契约单元 的最近匹配（一对一）。

    radius 的实测依据：引线长度决定标注数字与 ▽ 的距离，M50 实测 40~150px；
    取 190 是为了容纳"数字在引线末端"的形态，同时不让两个相邻标注互相抢占。
    """
    used = set()
    hit, miss = [], []
    for a in sorted(anchors, key=lambda t: t["center"][0]):
        best, best_d = None, None
        for i, u in enumerate(units):
            if i in used:
                continue
            d = math.hypot(a["center"][0] - u["cx"], a["center"][1] - u["cy"])
            if d <= radius and (best_d is None or d < best_d):
                best, best_d = i, d
        if best is None:
            miss.append(a)
        else:
            used.add(best)
            hit.append((a, units[best], round(best_d)))
    orphan = [u for i, u in enumerate(units) if i not in used]
    return hit, miss, orphan


def audit(png, contract_path, radius=190):
    gray = _load_gray(png)
    bw = _binarize(gray)
    tri = find_triangles(bw)
    box = find_form_boxes(bw)
    d = json.load(open(contract_path, encoding="utf-8"))
    units = contract_units(d.get("items") or [])
    hit_t, miss_t, orph = match(tri, units, radius)
    hit_b, miss_b, _ = match(box, units, radius)
    return {
        "png": png, "anchors_tri": len(tri), "anchors_box": len(box),
        "contract_units": len(units),
        "tri_hit": len(hit_t), "tri_miss": len(miss_t),
        "box_hit": len(hit_b), "box_miss": len(box),
        "orphan_units": len(orph),
        "miss_detail": [a["center"] for a in miss_t],
        "orphan_tokens": [u["tokens"][:3] for u in orph[:10]],
    }


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", required=True)
    ap.add_argument("--contract", required=True)
    ap.add_argument("--radius", type=int, default=190)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = audit(a.png, a.contract, a.radius)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return
    print("▽ 锚点 %d（命中 %d / 未命中 %d） | 形位框 %d（命中 %d / 未命中 %d）"
          % (r["anchors_tri"], r["tri_hit"], r["tri_miss"],
             r["anchors_box"], r["box_hit"], r["box_miss"]))
    print("契约标注单元 %d | 未对上任何锚点 %d" % (r["contract_units"], r["orphan_units"]))
    if r["miss_detail"]:
        print("未命中的锚点中心: %s" % r["miss_detail"][:12])
    if r["orphan_tokens"]:
        print("没锚点对应的契约单元: %s" % r["orphan_tokens"])


if __name__ == "__main__":
    main()
