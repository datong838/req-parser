# -*- coding: utf-8 -*-
"""语义单元裁剪框「自动外扩」单测（2026-12-16，3 G68_L2_I0032 边界残字事故）。

事故：单元 bbox 顶/右边界切到非成员标注（192.5±0.3 下半截、15.7±0.3 的 15）→ VLM 读成
92.5±0.5 / 2.5±0.3 / 15±0.5。修法：与裁剪框相交而未完全包含的非成员 bbox → 扩张包住（迭代闭包）。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import make_review_pack as V1  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ok  %s" % name)
    else:
        print("  FAIL %s :: %s" % (name, info))


def inter(a, b):
    return not (a[2] <= b[0] or b[0] >= a[2] or a[3] <= b[1] or b[1] >= a[3])


def contains(a, b):
    return a[0] <= b[0] and a[1] <= b[1] and a[2] >= b[2] and a[3] >= b[3]


# 1) 真实事故几何（3 G68 L-2 单元 I0025..I0032）
items = [
    {"id": "I0023", "bbox": [2107.0, 465.0, 2341.0, 514.0]},
    {"id": "I0024", "bbox": [2116.8, 471.3, 2143.8, 492.7]},
    {"id": "I0025", "bbox": [2504.1, 509.7, 2534.8, 660.4]},
    {"id": "I0026", "bbox": [2215.0, 523.0, 2469.6, 622.2]},
    {"id": "I0027", "bbox": [2547.6, 529.0, 2606.0, 572.0]},
    {"id": "I0028", "bbox": [2254.0, 569.0, 2476.0, 620.0]},
    {"id": "I0029", "bbox": [2276.7, 580.8, 2295.9, 601.9]},
    {"id": "I0031", "bbox": [2583.0, 613.0, 2799.6, 659.7]},
    {"id": "I0032", "bbox": [2601.7, 620.1, 2625.6, 642.8]},
]
ub = [2215.0, 509.7, 2625.6, 660.4]
mem = ["I0025", "I0026", "I0027", "I0028", "I0029", "I0032"]
crop = V1.snap_crop_to_items(ub, items, mem, pad=30)
check("I0032：外扩到包住 I0023 / I0031",
      [round(v, 1) for v in crop] == [2107.0, 465.0, 2799.6, 690.4], crop)
bad = [it["id"] for it in items if inter(crop, it["bbox"]) and not contains(crop, it["bbox"])]
check("I0032：裁剪框内没有任何邻项被半切", bad == [], bad)
check("I0032：成员全部完全包含", all(contains(crop, it["bbox"]) for it in items if it["id"] in mem))

# 2) 没有相交邻项 → 原样 bbox ± pad
crop2 = V1.snap_crop_to_items([100, 100, 200, 160], [{"id": "x", "bbox": [900, 900, 950, 950]}], (), pad=30)
check("无相交邻项：不改框", crop2 == [70, 70, 230, 190], crop2)

# 3) 大表格/文本块（边长 > item_max_side）→ 放弃外扩，退回原框
big = [{"id": "T", "bbox": [0, 0, 800, 400]}]
crop3 = V1.snap_crop_to_items([100, 100, 200, 160], big, (), pad=30)
check("大块文本相交：不外扩", crop3 == [70, 70, 230, 190], crop3)

# 4) 扩张后超过上限 → 放弃外扩
far = [{"id": "F", "bbox": [900, 100, 980, 160]}]
crop4 = V1.snap_crop_to_items([100, 100, 200, 160], far, (), pad=30, max_w=600)
check("扩张超上限：退回原框", crop4 == [70, 70, 230, 190], crop4)

# 5) 成员自己的 bbox 不触发外扩（无成员集合时同样按非成员处理）
crop5 = V1.snap_crop_to_items([100, 100, 200, 160], [{"id": "M", "bbox": [300, 100, 340, 160]}], ["M"], pad=30)
check("成员 hbox 不触发外扩", crop5 == [70, 70, 230, 190], crop5)

# 6) 零框
check("零框返回零", V1.snap_crop_to_items([0, 0, 0, 0], items, mem) == [0, 0, 0, 0])

print("SNAP_CROP TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
