# -*- coding: utf-8 -*-
"""螺纹画法 / 整圆↔3/4 弧（src/thread_probe.py）单元测试。

实测依据（2026-11-26）：
- T02 两版主孔处：正确版整圆 r=23.3（2细线层），待审版 3/4 弧扫掠 269.6° → 真值 T02-6
- 但**框架1（T01 正确版）也有 251.5° 细线弧且无螺纹标注** → 单版"3/4 弧=螺纹"会误伤
  → 因此只做跨版配对，单版只报事实不做判定。这个负面结论必须有测试守住。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402

import thread_probe as tp  # noqa: E402

_n = [0]
_n_skip = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def skip(name, why):
    _n_skip[0] += 1
    print("SKIP -- %s（%s）" % (name, why))


def make_doc():
    doc = ezdxf.new("R2010", setup=True)
    for name, lw in (("1轮廓实线层", 50), ("2细线层", 25), ("3中心线层", 25)):
        if name not in doc.layers:
            doc.layers.add(name, lineweight=lw)
    return doc, doc.modelspace()


def add_circle(msp, center, r, layer="2细线层"):
    return msp.add_circle(center, r, dxfattribs={"layer": layer})


def add_arc(msp, center, r, a0, a1, layer="2细线层"):
    return msp.add_arc(center, r, a0, a1, dxfattribs={"layer": layer})


# ============ 1. 扫掠角 ============
doc, msp = make_doc()
a = add_arc(msp, (0, 0), 5, 350, 20)
check("扫掠: 350→20 跨零 = 30°", tp.sweep_deg(a) == 30.0, str(tp.sweep_deg(a)))
b = add_arc(msp, (0, 0), 5, 277.3, 186.9)
check("扫掠: 277.3→186.9 = 269.6°（实测值）", tp.sweep_deg(b) == 269.6, str(tp.sweep_deg(b)))
c = add_arc(msp, (0, 0), 5, 0, 270)
check("扫掠: 0→270 = 270°", tp.sweep_deg(c) == 270.0)

# ============ 2. 有效线宽（BYLAYER 必须解析） ============
circ_thin = add_circle(msp, (100, 100), 23.3)
circ_thick = add_circle(msp, (200, 200), 26.0, layer="1轮廓实线层")
check("线宽: BYLAYER 细线层 → 25", tp.eff_lineweight(circ_thin, doc) == 25,
      str(tp.eff_lineweight(circ_thin, doc)))
check("线宽: BYLAYER 轮廓层 → 50", tp.eff_lineweight(circ_thick, doc) == 50)
circ_explicit = msp.add_circle((0, 0), 1, dxfattribs={"layer": "2细线层", "lineweight": 70})
check("线宽: 实体显式值优先于图层", tp.eff_lineweight(circ_explicit, doc) == 70)

# ============ 3. 整圆 → 3/4 弧（拦截侧） ============
def conv(a_ents, b_ents):
    return tp.find_conversions(a_ents, b_ents, (0, 0), (0, 0), doc)


d1, m1 = make_doc()
A1 = [add_circle(m1, (100, 100), 23.3)]
B1 = [add_arc(m1, (100, 100), 23.3, 277.3, 186.9)]
r1 = conv(A1, B1)
check("转换: 整圆→3/4 弧 报 1 条", len(r1["findings"]) == 1, str(r1["findings"]))
check("转换: 报出扫掠角 269.6", r1["findings"] and r1["findings"][0]["sweep"] == 269.6,
      str(r1["findings"][:1]))
check("转换: 消耗 CIRCLE 与 ARC（供抑制重复行）",
      [x[0] for x in r1["consumed_a"]] == ["CIRCLE"]
      and [x[0] for x in r1["consumed_b"]] == ["ARC"])

# 反向：3/4 弧 → 整圆
r1r = conv(B1, A1)
check("转换: 反向（弧→整圆）也报，且标记 reverse",
      len(r1r["findings"]) == 1 and r1r["findings"][0]["reverse"] is True,
      str(r1r["findings"][:1]))

# 不是 3/4 的弧（90°）→ 不算螺纹画法，保持为独立增删
B2 = [add_arc(m1, (100, 100), 23.3, 0, 90)]
check("转换: 90° 弧不误判成螺纹画法", conv(A1, B2)["findings"] == [])

# 半径差超容差 → 不是同一特征
B3 = [add_arc(m1, (100, 100), 30.0, 277.3, 186.9)]
check("转换: 半径差 6.7mm → 不配对", conv(A1, B3)["findings"] == [])

# 圆心差超容差 → 不是同一特征
B4 = [add_arc(m1, (103, 100), 23.3, 277.3, 186.9)]
check("转换: 圆心偏 3mm → 不配对", conv(A1, B4)["findings"] == [])

# 线宽不同（粗线 3/4 弧）→ 不同特征，不硬配
B5 = [add_arc(m1, (100, 100), 23.3, 277.3, 186.9, layer="1轮廓实线层")]
check("转换: 线宽不同（25 vs 50）→ 不配对", conv(A1, B5)["findings"] == [])

# 多候选：同圆心两个整圆，弧只与半径相同者配对
d6, m6 = make_doc()
A6 = [add_circle(m6, (0, 0), 23.3), add_circle(m6, (0, 0), 26.0)]
B6 = [add_arc(m6, (0, 0), 26.0, 277.3, 186.9)]
r6 = conv(A6, B6)
check("转换: 多候选按半径配对（23.3 不抢 26）",
      len(r6["findings"]) == 1 and "r=26.00" in r6["findings"][0]["text"],
      str(r6["findings"][:1]))

# 无圆无弧 → 不报
check("转换: 空输入 → 0 发现", conv([], [])["findings"] == [])

# ============ 4. 单版只报事实，不做判定 ============
d7, m7 = make_doc()
m7.add_arc((0, 0), 24.0, 251.5, 143.0, dxfattribs={"layer": "2细线层"})
sv = tp.check_single_version(m7, doc)
check("单版: 只统计 3/4 弧数量", sv["n_three_quarter"] == 1, str(sv))
check("单版: 输出不含任何'判定'字段（无 level/结论）",
      set(sv.keys()) == {"n_three_quarter", "arcs"}, str(set(sv.keys())))

# ============ 5. 真实数据回归 ============
def _real_dxf():
    try:
        import settings
        root = settings.get("samples_root")
    except Exception:
        root = ""
    if not root:
        return None
    p = os.path.join(root, "工程图审核", "CAD图纸集_T01-T05.dxf")
    return p if os.path.exists(p) else None


path = _real_dxf()
if path is None:
    skip("真实图纸回归（T02 整圆→3/4 弧）", "样本文件不存在")
else:
    import dxf_diff as xd  # noqa: E402

    doc_r = ezdxf.readfile(path)
    F = xd.split_by_frames(doc_r.modelspace())

    def conv_pair(i, j):
        return tp.find_conversions(F[i - 1]["entities"], F[j - 1]["entities"],
                                   F[i - 1]["origin"], F[j - 1]["origin"], doc_r)

    t02 = conv_pair(2, 3)
    check("真实 T02: 恰 1 处整圆→3/4 弧（真值 T02-6）", len(t02["findings"]) == 1,
          str([f["text"] for f in t02["findings"]]))
    check("真实 T02: 扫掠≈269.6° 且半径 23.3",
          bool(t02["findings"]) and abs(t02["findings"][0]["sweep"] - 269.6) < 0.05
          and "r=23.30" in t02["findings"][0]["text"],
          str(t02["findings"][:1]))

    for pair in ((1, 5), (6, 7), (8, 9)):
        got = conv_pair(*pair)
        check("真实 T%s: 无整圆↔3/4 弧转换（不误报）" % pair[0],
              got["findings"] == [], str([f["text"] for f in got["findings"]]))

    sv1 = tp.check_single_version(F[0]["entities"], doc_r)
    check("真实: T01 正确版自身也有 3/4 弧 → 证明单版不可判", sv1["n_three_quarter"] >= 1,
          str(sv1["n_three_quarter"]))

print("-" * 44)
print("THREAD TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                               "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
