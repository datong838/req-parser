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

# 7) 展示框选择（2026-12-16 H66A二排 I0209 用户指出：条目 bbox 是小孔轮廓，01 只截到孔、
#    没截到同单元读到的尺寸语义 6.8±0.1*4.8±0.1）→ 按「自身 token 是否文字标注 + 单元有无文字」
check("文字标注 token：数字带公差算标注", V1.token_is_annotation("650.6±0.4"))
check("文字标注 token：文字算标注", V1.token_is_annotation("安装孔，标记为'd'，共6处"))
check("文字标注 token：孤立数字 0 不算标注", not V1.token_is_annotation("0"))
check("文字标注 token：序号 24 不算标注", not V1.token_is_annotation("24"))
it_hole = {"id": "I0209", "token": "0", "bbox": [1800, 1948, 1834, 1980]}
members = [it_hole, {"id": "I0213", "token": "6.8±0.1"}, {"id": "I0212", "token": "轮廓度"}]
bd, why = V1.display_bbox(it_hole, [1800, 1948, 2253, 2108], members)
check("I0209：轮廓条目 + 单元内有标注 → 展示框用单元框", why == "unit" and bd == [1800, 1948, 2253, 2108], (bd, why))
it_dim = {"id": "I0213", "token": "6.8±0.1", "bbox": [1853, 1988, 2166, 2018]}
bd2, why2 = V1.display_bbox(it_dim, [1853, 1988, 2200, 2073], members)
check("自身是文字标注 → 保留自身框", why2 == "own" and bd2 == it_dim["bbox"], (bd2, why2))
it_contour = {"id": "I0034", "token": "0", "bbox": [1072, 903, 1192, 944]}
bd3, why3 = V1.display_bbox(it_contour, [1072, 903, 1192, 944], [it_contour])
check("单条真轮廓（单元里无标注）→ 保留自身框", why3 == "own" and bd3 == it_contour["bbox"], (bd3, why3))

# 8) 非标注条目的「同单元清晰标注」（2026-12-16 H66A二排 I0209 用户指出：VLM 两通道把单元里
#    6.8±0.1*4.8±0.1 / ⊕0.2Ⓜ A CⓂ / 安装孔…共6处 读清了，KB describe 却写「不做描述」）
_rd_0209 = [("copy_read", "6.8 ±0.1*4.8 ±0.1\n0.2 M A C M\n安装孔，标记为'd'，共6处\n详图B\n缩放： 1:2"),
            ("hunyuan_read", "6.8±0.1*4.8±0.1\n⊕  0.2Ⓜ  A   CⓂ\n安装孔，标记为'd'，共6处\n详图 B\n缩放： 1:2")]
_mem_0209 = [{"id": "I0212", "token": "0.6M外管挤出截面轮廓度(2)6.8±0.1*4.8±0.1"},
             {"id": "I0213", "token": "6.8±0.1"}, {"id": "I0213s2", "token": "4.8±0.1"},
             {"id": "I0220", "token": "0.2"}, {"id": "I0224", "token": "A"},
             {"id": "I0228", "token": "安装孔，标记为'd'，共6处"}, {"id": "I0291", "token": "⊕0.2 A C"}]
_r0209 = dict((t, s) for t, s in V1.unit_annotation_refs(_mem_0209, _rd_0209))
check("I0209：6.8±0.1 被两通道覆盖", _r0209.get("6.8±0.1") == ["copy_read", "hunyuan_read"], _r0209)
check("I0209：4.8±0.1 被两通道覆盖", _r0209.get("4.8±0.1") == ["copy_read", "hunyuan_read"], _r0209)
check("I0209：⊕0.2 A C（Ⓜ 修饰）匹配 hunyuan", _r0209.get("⊕0.2 A C") == ["hunyuan_read"], _r0209)
check("I0209：文字说明 安装孔…共6处 两通道一致",
      _r0209.get("安装孔，标记为'd'，共6处") == ["copy_read", "hunyuan_read"], _r0209)
check("I0209：粘连长 token 不重复出", not any("0.6M" in t for t in _r0209), _r0209)
check("I0209：6.8±0.1 只出一次", [t for t in _r0209].count("6.8±0.1") == 1 and len(_r0209) >= 4, _r0209)

# 单通道幻觉（空白框照抄 100.000 ±0.005 mm）不得进 describe
check("单通道抽出的公差尺寸被拒",
      V1.unit_annotation_refs([], [("copy_read", "100.000 ±0.005 mm")]) == [])
# 数值边界：796.2±0.5 不能配 17 96.2±0.5（读数里是 96.2）
_rd_0032 = [("copy_read", "16 192.5±0.3 C 17 96.2±0.5 B 18 15.7±0.3"),
            ("hunyuan_read", "16 192.5±0.3\nC\n17 96.2±0.5\nB\n18 15.7±0.3")]
_r0032 = dict(V1.unit_annotation_refs([{"id": "I0028", "token": "796.2±0.5"}], _rd_0032))
check("796.2±0.5 不误配 96.2±0.5", "796.2±0.5" not in _r0032, _r0032)
check("I0032：读数抽出 192.5±0.3 / 96.2±0.5 / 15.7±0.3",
      all(t in _r0032 for t in ("192.5±0.3", "96.2±0.5", "15.7±0.3")), _r0032)
# 公差形态：± 与 单边 + 不能混配；但读数一致的单边 +0.2 可抽出
_rd_82 = [("copy_read", "8.2+0.2"), ("hunyuan_read", "8.2 + 0.2")]
_r82 = dict(V1.unit_annotation_refs([{"id": "I0058", "token": "8.2±0.2"}], _rd_82))
check("8.2±0.2 不配 8.2+0.2", "8.2±0.2" not in _r82, _r82)
check("8.2+0.2 两通道一致可抽出", "8.2+0.2" in _r82, _r82)
# 直径符号/换行归一：Φ31+0.1/-0.25
_r31 = dict(V1.unit_annotation_refs([], [("copy_read", "Φ31+0.1-0.25"),
                                        ("hunyuan_read", "Φ 31 +0.1\n-0.25")]))
check("Φ31 +0.1 -0.25 归一为 ∅31+0.1-0.25", "∅31+0.1-0.25" in _r31, _r31)

print("SNAP_CROP TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
