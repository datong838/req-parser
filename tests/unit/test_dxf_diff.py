# -*- coding: utf-8 -*-
"""DXF 矢量差分（src/dxf_diff.py）单元测试。

背景（2026-11-26 实测）：
- `CAD图纸集_T01-T05.dxf` 内有 9 个图框，其中图框 `ZwmFrameMain_4_A3` 与
  `ZwmFrameMain_A3` 实体数完全相同（各 188），但 CIRCLE 3 vs 6、
  ACAD_PROXY_ENTITY 11 vs 8 → 同一零件的正误两版。
- 线型（CENTER2/DASHED2/PHANTOM4）、线宽（50/25）、图层都是**显式属性**，
  剖面线 HATCH 的 pattern angle 可直接读（实测 45.0）。
  → 这些是零噪声的确定性信号，比 OCR 可靠。

设计约束：
1. 用**相对图框原点**的坐标配对（两版图框位置不同，绝对坐标不可比）
2. 只做"属性等价"判定，不做容差模糊匹配（矢量坐标是精确的）
3. 缺失/多出必须逐条列出，不许只报数量
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402

import dxf_diff as xd  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def make_doc():
    doc = ezdxf.new("R2010", setup=True)
    for lay, lt, lw in (("轮廓", "Continuous", 50), ("中心线", "CENTER2", 25),
                        ("剖面线", "Continuous", 25), ("细线", "Continuous", 25)):
        if lay not in doc.layers:
            doc.layers.add(lay, linetype=lt, lineweight=lw)
    return doc, doc.modelspace()


# ============ 1. 完全相同的两份 → 无差异 ============
d1, m1 = make_doc()
d2, m2 = make_doc()
for m in (m1, m2):
    m.add_circle((100, 100), radius=20, dxfattribs={"layer": "轮廓"})
    m.add_line((0, 0), (200, 0), dxfattribs={"layer": "中心线"})
r = xd.diff_entities(list(m1), list(m2), (0, 0), (0, 0))
check("相同: 无任何差异",
      not r["changed"] and not r["missing"] and not r["extra"],
      str({k: len(v) for k, v in r.items() if isinstance(v, list)}))
check("相同: 统计 matched=2", r["stats"]["matched"] == 2, str(r["stats"]))

# ============ 2. 图层/线型/线宽变化 ============
d3, m3 = make_doc()
m3.add_circle((100, 100), radius=20, dxfattribs={"layer": "轮廓"})
d4, m4 = make_doc()
m4.add_circle((100, 100), radius=20, dxfattribs={"layer": "细线"})   # 换了图层
r2 = xd.diff_entities(list(m3), list(m4), (0, 0), (0, 0))
check("图层变化: 检出 changed", len(r2["changed"]) == 1, str(r2["changed"]))
check("图层变化: 差异字段含 layer",
      "layer" in r2["changed"][0]["fields"], str(r2["changed"][0].get("fields")))

d5, m5 = make_doc()
m5.add_line((0, 0), (100, 0), dxfattribs={"layer": "轮廓", "linetype": "CENTER2"})
d6, m6 = make_doc()
m6.add_line((0, 0), (100, 0), dxfattribs={"layer": "轮廓", "linetype": "DASHED2"})
r3 = xd.diff_entities(list(m5), list(m6), (0, 0), (0, 0))
check("线型变化: 检出 changed 且字段含 linetype",
      len(r3["changed"]) == 1 and "linetype" in r3["changed"][0]["fields"],
      str(r3["changed"]))

d7, m7 = make_doc()
m7.add_line((0, 0), (100, 0), dxfattribs={"layer": "轮廓", "lineweight": 50})
d8, m8 = make_doc()
m8.add_line((0, 0), (100, 0), dxfattribs={"layer": "轮廓", "lineweight": 25})
r4 = xd.diff_entities(list(m7), list(m8), (0, 0), (0, 0))
check("线宽变化: 检出 changed 且字段含 lineweight",
      len(r4["changed"]) == 1 and "lineweight" in r4["changed"][0]["fields"],
      str(r4["changed"]))

# ============ 3. 图元缺失 / 多出 ============
d9, m9 = make_doc()
m9.add_circle((100, 100), radius=20)
m9.add_circle((300, 300), radius=10)
d10, m10 = make_doc()
m10.add_circle((100, 100), radius=20)
r5 = xd.diff_entities(list(m9), list(m10), (0, 0), (0, 0))
check("缺失: 少一个圆 → missing=1", len(r5["missing"]) == 1, str(r5["missing"]))
check("缺失: 记录位置与半径",
      r5["missing"][0].get("x") is not None and "radius" in r5["missing"][0]["geom"],
      str(r5["missing"][0]))

d11, m11 = make_doc()
m11.add_circle((100, 100), radius=20)
d12, m12 = make_doc()
m12.add_circle((100, 100), radius=20)
m12.add_line((0, 0), (50, 50))
r6 = xd.diff_entities(list(m11), list(m12), (0, 0), (0, 0))
check("多出: extra=1", len(r6["extra"]) == 1, str(r6["extra"]))

# ============ 4. 图框原点不同 → 相对坐标应能配对 ============
# ok 图框原点 (0,0)，图元在 (100,100) → 相对 (100,100)
# ng 图框原点 (0,-328)，同一图元绝对坐标应为 (100,-228) → 相对 (100,100)
d13, m13 = make_doc()
m13.add_circle((100, 100), radius=20)
d14, m14 = make_doc()
m14.add_circle((100, -228), radius=20)
r7 = xd.diff_entities(list(m13), list(m14), (0, 0), (0, -328))
check("图框偏移: 相对坐标配对成功（无 missing/extra）",
      not r7["missing"] and not r7["extra"] and r7["stats"]["matched"] == 1,
      str(r7["stats"]))

# 绝对坐标差 328（ok 在 100，ng 在 428），各自原点也差 328 → 仍是同一图元
d15, m15 = make_doc()
m15.add_circle((100, 428), radius=20)
r8 = xd.diff_entities(list(m13), list(m15), (0, 0), (0, 328))
check("图框偏移: 绝对坐标差 328 仍判为同一图元",
      not r8["missing"] and not r8["extra"], str(r8["stats"]))

# ============ 4b. 线段方向：±180° 边界不能误报 ============
# 实测 T05 报出 3 条 `angle 180.0→0.0` 假差异：atan2 在 dy≈0 时返回 ±π，
# %180 后落在 180 或 0，同一条水平线被判"方向改变"。
d_l1, m_l1 = make_doc()
m_l1.add_line((0, 0), (100, 0), dxfattribs={"layer": "轮廓"})          # dx=+100, dy=0
d_l2, m_l2 = make_doc()
m_l2.add_line((100, 0), (0, 0), dxfattribs={"layer": "轮廓"})          # 反向同一线段
r_l = xd.diff_entities(list(m_l1), list(m_l2), (0, 0), (0, 0))
check("线段方向: 水平线正反画法不报差异（180≡0）", not r_l["changed"], str(r_l["changed"]))

# 但 45° 与 135° 是不同方向，必须报
d_l3, m_l3 = make_doc()
m_l3.add_line((0, 0), (100, 100), dxfattribs={"layer": "轮廓"})
d_l4, m_l4 = make_doc()
m_l4.add_line((100, 0), (0, 100), dxfattribs={"layer": "轮廓"})
r_l2 = xd.diff_entities(list(m_l3), list(m_l4), (0, 0), (0, 0))
check("线段方向: 45° vs 135° 仍报差异",
      r_l2["changed"] or r_l2["missing"], str(r_l2["stats"]))

# ============ 4c. 同心圆：位置不能作为唯一配对依据（T02 真实踩坑）============
# T02 端盖主视图是一组同心圆（圆心全同），纯位置配对会把 r=23.3 配给 r=26、
# 26 配给 29.5… 报出一串假的"半径变化"。
# 正确行为：几何参数相同（同半径）的优先配对，对不上的才判缺失/多出。
d_cc1, m_cc1 = make_doc()
for _rad in (10, 20, 30):
    m_cc1.add_circle((100, 100), radius=_rad, dxfattribs={"layer": "轮廓"})
d_cc2, m_cc2 = make_doc()
for _rad in (20, 30, 40):
    m_cc2.add_circle((100, 100), radius=_rad, dxfattribs={"layer": "轮廓"})
r_cc = xd.diff_entities(list(m_cc1), list(m_cc2), (0, 0), (0, 0))
check("同心圆: 同半径配对，不报假半径变化", not r_cc["changed"], str(r_cc["changed"]))
check("同心圆: r=10 判缺失", len(r_cc["missing"]) == 1
      and r_cc["missing"][0]["geom"].get("radius") == 10, str(r_cc["missing"]))
check("同心圆: r=40 判多出", len(r_cc["extra"]) == 1
      and r_cc["extra"][0]["geom"].get("radius") == 40, str(r_cc["extra"]))

# 同半径但图层变了 → 仍要报（几何相同不等于属性相同）
d_cc3, m_cc3 = make_doc()
m_cc3.add_circle((100, 100), radius=41, dxfattribs={"layer": "中心线"})
d_cc4, m_cc4 = make_doc()
m_cc4.add_circle((100, 100), radius=41, dxfattribs={"layer": "细线"})
r_cc2 = xd.diff_entities(list(m_cc3), list(m_cc4), (0, 0), (0, 0))
check("同心圆: 同半径图层变 → 报 changed 且字段含 layer",
      len(r_cc2["changed"]) == 1 and "layer" in r_cc2["changed"][0]["fields"],
      str(r_cc2["changed"]))

# 圆变弧（同半径、不同类型）：A 的圆缺失、B 的弧多出——不能报成"半径变化"
d_cc5, m_cc5 = make_doc()
m_cc5.add_circle((100, 100), radius=23.3, dxfattribs={"layer": "细线"})
d_cc6, m_cc6 = make_doc()
m_cc6.add_arc((100, 100), radius=23.3, start_angle=277.3, end_angle=90,
              dxfattribs={"layer": "细线"})
r_cc3 = xd.diff_entities(list(m_cc5), list(m_cc6), (0, 0), (0, 0))
check("圆变弧: 不报 changed（类型不同不硬配）", not r_cc3["changed"], str(r_cc3["changed"]))
check("圆变弧: A 圆缺失 + B 弧多出",
      len(r_cc3["missing"]) == 1 and len(r_cc3["extra"]) == 1, str(r_cc3["stats"]))

# ============ 5. 几何参数变化 ============
# 真实场景是"标注值小幅改动"（如 ø72→ø70，变化 2.8%）。
# 初版 fixture 用 36→10（变化 72%），语义上已不是"同一个圆改小"而是"换了图元"，
# 属于 fixture 不合理（实现在大幅变化时判 missing+extra 是对的）。
d16, m16 = make_doc()
m16.add_circle((100, 100), radius=36)
d17, m17 = make_doc()
m17.add_circle((100, 100), radius=30)
r9 = xd.diff_entities(list(m16), list(m17), (0, 0), (0, 0))
check("半径变化: 36→30（小幅）检出 changed 且字段含 radius",
      len(r9["changed"]) == 1 and "radius" in r9["changed"][0]["fields"],
      str(r9["changed"]))

# 大幅变化（36→10，>50%）视为不同图元 → missing + extra（不硬配）
d16b, m16b = make_doc()
m16b.add_circle((100, 100), radius=10)
r9b = xd.diff_entities(list(m16), list(m16b), (0, 0), (0, 0))
check("半径变化: 36→10（>50%）判为不同图元",
      not r9b["changed"] and len(r9b["missing"]) == 1 and len(r9b["extra"]) == 1,
      str(r9b["stats"]))

# ============ 6. 剖面线方向（T01-5 真值）============
d18, m18 = make_doc()
h = m18.add_hatch(color=2, dxfattribs={"layer": "剖面线"})
h.set_pattern_fill("ANSI31", scale=1.0, angle=45.0)
h.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)])
d19, m19 = make_doc()
h2 = m19.add_hatch(color=2, dxfattribs={"layer": "剖面线"})
h2.set_pattern_fill("ANSI31", scale=1.0, angle=135.0)
h2.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)])
r10 = xd.diff_entities(list(m18), list(m19), (0, 0), (0, 0))
check("剖面线方向: 45° vs 135° 检出 changed",
      len(r10["changed"]) == 1, str(r10["changed"]))
check("剖面线方向: 字段含 pattern_angle",
      "pattern_angle" in r10["changed"][0]["fields"],
      str(r10["changed"][0].get("fields")) if r10["changed"] else "")

# 同角度不报
r11 = xd.diff_entities(list(m18), list(m18), (0, 0), (0, 0))
check("剖面线方向: 同角度不报差异", not r11["changed"], str(r11["changed"]))

# ============ 6b. 尺寸标注文字（T05-1 缺失直径符号的真实场景）============
# 两版 DIMENSION 的 measurement 相同（80），但 text 一个带 %%c（φ）、一个不带。
# 若 _geom 不提取 text，这条差异会被完全漏掉（实测漏检）。
def add_dim(m, meas, text):
    m.add_linear_dim(base=(0, 10), p1=(0, 0), p2=(meas, 0),
                     text=text, dxfattribs={"layer": "轮廓"}).render()


d_dt1, m_dt1 = make_doc()
add_dim(m_dt1, 80, "{%%c<>}")
d_dt2, m_dt2 = make_doc()
add_dim(m_dt2, 80, "{<>}")
r_dt = xd.diff_entities(list(m_dt1), list(m_dt2), (0, 0), (0, 0))
check("尺寸文字: 缺直径符号要检出", len(r_dt["changed"]) == 1, str(r_dt["stats"]))
check("尺寸文字: 差异字段含 text",
      r_dt["changed"] and "text" in r_dt["changed"][0]["fields"],
      str(r_dt["changed"][0]["fields"]) if r_dt["changed"] else "")
check("尺寸文字: 清洗后为 φ80 与 80",
      r_dt["changed"] and r_dt["changed"][0]["detail"][0]["ok"] == "φ80"
      and r_dt["changed"][0]["detail"][0]["ng"] == "80",
      str(r_dt["changed"][0]["detail"]) if r_dt["changed"] else "")

# 仅格式码不同（视觉相同）→ 不应误报
d_dt3, m_dt3 = make_doc()
add_dim(m_dt3, 80, r"{\A1;{%%c<>}}")
r_dt2 = xd.diff_entities(list(m_dt1), list(m_dt3), (0, 0), (0, 0))
check("尺寸文字: 仅格式码差异不误报", not r_dt2["changed"], str(r_dt2["changed"]))

# ============ 7. 文字内容变化 ============
d20, m20 = make_doc()
m20.add_text("φ42 H7", dxfattribs={"insert": (10, 10), "height": 3.5})
d21, m21 = make_doc()
m21.add_text("φ42 h7", dxfattribs={"insert": (10, 10), "height": 3.5})
r12 = xd.diff_entities(list(m20), list(m21), (0, 0), (0, 0))
check("文字: H7→h7 检出 changed 且字段含 text",
      len(r12["changed"]) == 1 and "text" in r12["changed"][0]["fields"],
      str(r12["changed"]))

# ============ 8. 确定性 + 排序稳定 ============
sig = [str(xd.diff_entities(list(m9), list(m10), (0, 0), (0, 0))["stats"])
       for _ in range(3)]
check("确定性: 三次 stats 一致", len(set(sig)) == 1)

# ============ 9. 空输入 ============
r13 = xd.diff_entities([], [], (0, 0), (0, 0))
check("空: 两边都空 → 无差异", not r13["changed"] and r13["stats"]["n_ok"] == 0,
      str(r13["stats"]))
r14 = xd.diff_entities([], list(m12), (0, 0), (0, 0))
check("空: 一方空 → 全部 extra", len(r14["extra"]) == 2, str(len(r14["extra"])))

# ============ 10. 移动识别（T01 局部放大图整体偏移的真实场景）============
# 3 个图元整体平移 (4,14)：不应报 3 missing + 3 extra，应报 3 moved 且聚合为 1 组
d22, m22 = make_doc()
for i in range(3):
    m22.add_circle((100 + i * 30, 100), radius=5 + i)
d23, m23 = make_doc()
for i in range(3):
    m23.add_circle((104 + i * 30, 114), radius=5 + i)
r15 = xd.diff_entities(list(m22), list(m23), (0, 0), (0, 0))
check("移动: 整体平移不报 missing/extra",
      not r15["missing"] and not r15["extra"], str(r15["stats"]))
check("移动: 记入 moved=3", len(r15["moved"]) == 3, str(r15["stats"]))
check("移动: 偏移量正确 (4,14)",
      r15["moved"][0]["shift_x"] == 4.0 and r15["moved"][0]["shift_y"] == 14.0,
      str([(m["shift_x"], m["shift_y"]) for m in r15["moved"]]))
groups = xd.summarize_moves(r15["moved"])
check("移动: 聚合成 1 组", len(groups) == 1 and groups[0]["n"] == 3, str(groups))
check("移动: 聚合给出区域 bbox", len(groups[0]["bbox"]) == 4, str(groups[0]))

# 位移超过 move_tol 就不算移动（防止把"两个不同的图元"配成移动）
r16 = xd.diff_entities(list(m13), list(m15), (0, 0), (0, 0), move_tol=100)
check("移动: 位移超阈值不算移动（报 missing+extra）",
      len(r16["missing"]) == 1 and len(r16["extra"]) == 1, str(r16["stats"]))

# 几何不同不应判为移动（半径 5 vs 9 不是同一个圆）
d24, m24 = make_doc()
m24.add_circle((100, 100), radius=5)
d25, m25 = make_doc()
m25.add_circle((104, 114), radius=9)
r17 = xd.diff_entities(list(m24), list(m25), (0, 0), (0, 0))
check("移动: 几何不同不判移动", not r17["moved"] and len(r17["missing"]) == 1,
      str(r17["stats"]))

# ============ 10b. 位移 + 呈现不同 → 仍应判"移动"而非"缺失+多出" ============
# 实测 T01：局部放大图整体偏移 14mm，其中 DIMENSION 42 两版 measurement 相同、
# text 呈现不同；用严格几何键配不上 → 两条噪声。改用"关键尺寸"键后应判移动。
d_mv1, m_mv1 = make_doc()
m_mv1.add_circle((100, 100), radius=5)
add_dim(m_mv1, 42, "{42}")
d_mv2, m_mv2 = make_doc()
m_mv2.add_circle((114, 114), radius=5)
add_dim(m_mv2, 42, None)     # 同一尺寸，但显示方式不同
r_mv = xd.diff_entities(list(m_mv1), list(m_mv2), (0, 0), (0, 0))
check("移动: 尺寸同、呈现不同、整体位移 → 不报 missing/extra",
      not r_mv["missing"] and not r_mv["extra"], str(r_mv["stats"]))
check("移动: 记为 moved", r_mv["stats"]["moved"] >= 1, str(r_mv["stats"]))

# ============ 11. 图框层跳过（图框块不是零件内容）============
d26, m26 = make_doc()
m26.add_circle((100, 100), radius=5, dxfattribs={"layer": "轮廓"})
m26.add_text("T01", dxfattribs={"insert": (0, 0), "height": 3, "layer": "图框层"})
d27, m27 = make_doc()
m27.add_circle((100, 100), radius=5, dxfattribs={"layer": "轮廓"})
m27.add_text("T02", dxfattribs={"insert": (0, 0), "height": 3, "layer": "图框层"})
r18 = xd.diff_entities(list(m26), list(m27), (0, 0), (0, 0))
check("图框层: 默认跳过（不报标题栏块差异）",
      not r18["changed"] and not r18["missing"] and r18["stats"]["n_ok"] == 1,
      str(r18["stats"]))
check("图框层: stats 记录跳过策略",
      r18["stats"]["skipped_layers"] == ["图框层"], str(r18["stats"]))

# ============ 11b. 区域合并（缩放+平移会让位移量不一致）============
g1 = {"dx": -3.2, "dy": -14.0, "n": 20, "types": ["LINE"],
      "bbox": [286, 112, 348, 155], "items": [{}] * 20}
g2 = {"dx": 2.5, "dy": -19.7, "n": 5, "types": ["ARC"],
      "bbox": [300, 150, 340, 190], "items": [{}] * 5}
g3 = {"dx": 40.0, "dy": 60.0, "n": 4, "types": ["CIRCLE"],
      "bbox": [10, 10, 40, 40], "items": [{}] * 4}
merged = xd.merge_move_groups([g1, g2, g3], pad=25)
check("区域合并: 相邻两组并成一组（3→2）", len(merged) == 2, str([m["n"] for m in merged]))
big = max(merged, key=lambda m: m["n"])
check("区域合并: 合并后 n=25", big["n"] == 25, str(big["n"]))
check("区域合并: 位移给范围而非单值",
      big.get("is_region") is True and len(big["dx_range"]) == 2, str(big.get("dx_range")))
far = min(merged, key=lambda m: m["n"])
check("区域合并: 远处组不合并", far["n"] == 4, str(far["n"]))
check("区域合并: 单一位移不标 is_region", far.get("is_region") is False, str(far))

# ============ 12. 统计自洽 ============
st = r["stats"]
check("统计: matched+missing = n_ok",
      st["matched"] + len(r["missing"]) == st["n_ok"], str(st))
check("统计: matched+extra = n_ng",
      st["matched"] + len(r["extra"]) == st["n_ng"], str(st))
check("统计: matched+moved+missing = n_ok（含移动）",
      r15["stats"]["matched"] + r15["stats"]["moved"] + len(r15["missing"])
      == r15["stats"]["n_ok"], str(r15["stats"]))

print("-" * 56)
print("DXF_DIFF TEST %d/%d" % (_n[0] - len(_fail), _n[0]))
if _fail:
    print("FAILED:", _fail)
    sys.exit(1)
