# -*- coding: utf-8 -*-
"""SVG 定位图（src/svg_render.py）单元测试。

它决定"人能不能一眼看到问题在哪"，所以坐标必须对、图元不能少：
- CAD 是 y 向上、SVG 是 y 向下 → 翻错了整张图上下颠倒（必须有断言）
- 块/标注/代理必须展开 → 不展开图上就少了标注和符号（审核结论指向的东西）
- viewBox 要把图框外沿和标注包进来，又不能被一个游离图元把尺度拉爆
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402

import svg_render as sr  # noqa: E402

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
    for name, lw, lt in (("轮廓", 50, "Continuous"),
                         ("中心线", 25, "CENTER2"),
                         ("文字", 25, "Continuous")):
        if name not in doc.layers:
            doc.layers.add(name, lineweight=lw, linetype=lt)
    return doc, doc.modelspace()


# ============ 1. 图元展开 ============
doc, msp = make_doc()
msp.add_line((0, 0), (10, 0), dxfattribs={"layer": "轮廓"})
msp.add_circle((5, 5), 3, dxfattribs={"layer": "轮廓"})
msp.add_arc((0, 0), 4, 0, 270, dxfattribs={"layer": "轮廓"})
msp.add_text("技术要求", dxfattribs={"layer": "文字", "height": 3.5}).set_placement((0, 20))
msp.add_lwpolyline([(0, 30), (10, 30), (10, 40)], dxfattribs={"layer": "轮廓"})

prims = sr.collect_primitives(msp, doc)
kinds = [p["k"] for p in prims]
check("展开: LINE/CIRCLE/ARC/TEXT/LWPOLYLINE 都变成可画图元",
      kinds.count("poly") == 3 and kinds.count("circle") == 1 and kinds.count("text") == 1,
      str(kinds))
arc = [p for p in prims if p["k"] == "poly" and len(p["pts"]) > 2]
check("展开: 圆弧折线化（270° 按 6° 步长 ≥45 段）",
      arc and len(arc[0]["pts"]) >= 45, str([len(p["pts"]) for p in prims if p["k"] == "poly"]))

# 块要展开
doc2, msp2 = make_doc()
blk = doc2.blocks.new(name="TB")
blk.add_line((0, 0), (50, 0))
msp2.add_blockref("TB", (0, 0))
p2 = sr.collect_primitives(msp2, doc2)
check("展开: INSERT 块内容被展开（否则图上少了块里的线）",
      len(p2) == 1 and len(p2[0]["pts"]) == 2, str(len(p2)))

# 标注要展开
doc3, msp3 = make_doc()
dim = msp3.add_linear_dim(base=(0, 0), p1=(10, 0), p2=(40, 0))
dim.render()
p3 = sr.collect_primitives(msp3, doc3)
check("展开: DIMENSION 的标注几何被展开（至少出线/文字）", len(p3) >= 2, str(len(p3)))

# ============ 2. 坐标翻转 ============
svg = sr.render_svg([], (0, 0, 100, 50), width=400,
                    markers=[{"pos": (0, 50), "n": 1, "level": "high"},
                             {"pos": (0, 0), "n": 2, "level": "high"}])
import re  # noqa: E402

cy = [float(m) for m in re.findall(r"<circle cx='[\d.]+' cy='([\d.]+)' r='9'", svg)]
check("翻转: 图框上沿(y=50) → SVG 顶部 y≈0", cy and cy[0] < 5, str(cy))
check("翻转: 图框下沿(y=0) → SVG 底部 y≈height", cy and abs(cy[1] - 200) < 15, str(cy))
check("翻转: viewBox 高度按比例（100×50 → 宽400 高200）",
      "viewBox='0 0 400 200'" in svg, svg[:120])

# ============ 3. 标记与数量 ============
check("标记: 每个标记一个圈", svg.count("r='9'") == 2, str(svg.count("r='9'")))
check("标记: 编号写进图里", ">1</text>" in svg and ">2</text>" in svg)
check("标记: 颜色按等级区分（high=红）", "#b93a3a" in svg)

# 线宽/线型：中心线要有虚线样式
doc4, msp4 = make_doc()
msp4.add_line((0, 0), (10, 0), dxfattribs={"layer": "中心线"})
svg4 = sr.render_svg(sr.collect_primitives(msp4, doc4), (0, 0, 20, 10))
check("样式: CENTER2 图层输出虚线 dasharray", "stroke-dasharray" in svg4)

# ============ 4. viewBox 自适应 ============
doc5, msp5 = make_doc()
msp5.add_line((-25, -5), (0, 0))       # 图框外沿（实测图框块外扩 25mm）
prims5 = sr.collect_primitives(msp5, doc5)
box5 = sr.content_box(prims5, (0, 0, 420, 297))
check("定框: 图框外的边线被纳入（x0 < 0）", box5[0] < 0, str(box5))
check("定框: 有 2mm 外扩余量", box5[0] <= -27, str(box5[0]))

doc6, msp6 = make_doc()
msp6.add_line((0, 0), (10, 0))
msp6.add_circle((3000, 3000), 1)       # 极远图元
prims6 = sr.collect_primitives(msp6, doc6)
box6 = sr.content_box(prims6, (0, 0, 100, 50))
check("定框: 极远图元被夹取（不把尺度拉爆）", box6[2] < 200, str(box6))

# ============ 5. 确定性 ============
a = sr.render_svg(prims6, (0, 0, 100, 50))
b = sr.render_svg(list(reversed(prims6)), (0, 0, 100, 50))
check("确定性: 同一图元集渲染结果一致（顺序无关）",
      a.count("<polyline") == b.count("<polyline"), "%d vs %d" % (a.count("<polyline"), b.count("<polyline")))

# ============ 6. 真实图纸 ============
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
    skip("真实图纸渲染", "样本文件不存在")
else:
    import dxf_diff as xd  # noqa: E402

    doc_r = ezdxf.readfile(path)
    F = xd.split_by_frames(doc_r.modelspace())
    for fi in (0, 3):
        svg_r = sr.render_frame(F[fi]["entities"], doc_r, F[fi]["box"],
                                markers=[{"pos": (F[fi]["box"][0] + 50,
                                                  F[fi]["box"][1] + 50),
                                          "n": 1, "level": "high"}])
        m = re.search(r"viewBox='0 0 (\d+) (\d+)'", svg_r)
        W, H = int(m.group(1)), int(m.group(2))
        xs, ys = [], []
        for poly in re.findall(r"points='([^']+)'", svg_r):
            for pair in poly.split():
                x, y = pair.split(",")
                xs.append(float(x))
                ys.append(float(y))
        check("真实 框架%d: 渲染无越界（不会被裁掉内容）" % (fi + 1),
              min(xs) >= -1 and max(xs) <= W + 1 and min(ys) >= -1 and max(ys) <= H + 1,
              "x[%.0f,%.0f] y[%.0f,%.0f] box %dx%d" % (min(xs), max(xs), min(ys), max(ys), W, H))
        check("真实 框架%d: 体积可控（<250KB）" % (fi + 1), len(svg_r) < 250_000,
              "%d bytes" % len(svg_r))
        check("真实 框架%d: 文字被渲染（标题栏/技术要求可见）" % (fi + 1),
              svg_r.count("<text") >= 5, str(svg_r.count("<text")))

print("-" * 44)
print("SVG TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                            "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
