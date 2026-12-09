# -*- coding: utf-8 -*-
"""视图切分（src/view_split.py）单元测试。

它只做呈现，不参与判定——但"不判定"不代表"不用测"：
分错了视图数会误导读者，且未来若用它做投影推理，切分正确是前提。

实测锚点（2026-11-26）：9 个图框在 gap=8mm 下稳定分成 3~5 个视图。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402

import view_split as vs  # noqa: E402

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
    for name in ("图框层", "0"):
        if name not in doc.layers:
            doc.layers.add(name)
    return doc, doc.modelspace()


def blob(msp, x0, y0, n=4, size=20.0):
    """在 (x0,y0) 画一组互不相离的线，形成一个视图。"""
    for k in range(n):
        msp.add_line((x0, y0 + k * 2), (x0 + size, y0 + k * 2))


# ============ 1. 基本聚类 ============
doc, msp = make_doc()
blob(msp, 0, 0)         # 视图 A
blob(msp, 200, 0)       # 视图 B（相距 180mm）
r = vs.split_views(msp)
check("聚类: 两块分开的图形 → 2 个视图", len(r["views"]) == 2, str(r["views"]))
check("聚类: 每块 4 个图元", [v["n"] for v in r["views"]] == [4, 4], str(r["views"]))
check("聚类: 大视图在前且顺序稳定", r["views"][0]["box"][0] == 0.0, str(r["views"]))

# 距离小于间隙 → 并成一个
doc2, msp2 = make_doc()
blob(msp2, 0, 0)
blob(msp2, 45, 0)       # 间隙 25mm > gap 8 → 仍是两个
r2 = vs.split_views(msp2)
check("聚类: 间隔 25mm → 仍是 2 个视图", len(r2["views"]) == 2, str(r2["views"]))

doc3, msp3 = make_doc()
blob(msp3, 0, 0)
blob(msp3, 26, 0)       # 间隙 6mm < gap 8 → 合并
r3 = vs.split_views(msp3)
check("聚类: 间隔 6mm → 合并成 1 个视图", len(r3["views"]) == 1, str(r3["views"]))

# ============ 2. 图框层必须排除 ============
doc4, msp4 = make_doc()
blob(msp4, 0, 0)
blob(msp4, 200, 0)
# 一个覆盖全幅的图框矩形（若参与聚类会把两块并成一个）
msp4.add_lwpolyline([(0, 0), (400, 0), (400, 300), (0, 300)],
                    close=True, dxfattribs={"layer": "图框层"})
r4 = vs.split_views(msp4)
check("排除: 图框层不参与聚类（否则全图会被连成一块）",
      len(r4["views"]) == 2, str(r4["views"]))
check("排除: 图框层不计入参与图元数", r4["n_entities"] == 8, str(r4["n_entities"]))

# INSERT 也要排除（图框块的整体包围盒同样会连通一切）
doc5, msp5 = make_doc()
blob(msp5, 0, 0)
blob(msp5, 300, 0)
blk = doc5.blocks.new(name="FRAME")
blk.add_line((0, 0), (400, 0))
msp5.add_blockref("FRAME", (0, 0), dxfattribs={"layer": "图框层"})
msp5.add_blockref("FRAME", (0, 0))
r5 = vs.split_views(msp5)
check("排除: INSERT 块不参与聚类", len(r5["views"]) == 2, str(r5["views"]))

# ============ 3. 碎片不静默丢弃 ============
doc6, msp6 = make_doc()
blob(msp6, 0, 0, n=5)
msp6.add_line((500, 500), (505, 500))     # 孤立单线 → 碎片
r6 = vs.split_views(msp6)
check("碎片: 单线不算视图（min=3）", len(r6["views"]) == 1, str(r6["views"]))
check("碎片: 但计数上报，不静默丢", r6["n_small"] == 1, str(r6["n_small"]))
check("碎片: 参与图元数含碎片", r6["n_entities"] == 6, str(r6["n_entities"]))

# ============ 4. 确定性 ============
doc7, msp7 = make_doc()
blob(msp7, 0, 0)
blob(msp7, 200, 0)
blob(msp7, 400, 0)
a = vs.split_views(msp7)
b = vs.split_views(list(reversed(list(msp7))))
check("确定性: 结果与实体顺序无关", a["views"] == b["views"],
      "%s vs %s" % (a["views"], b["views"]))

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
    skip("真实图纸回归（9 图框视图数）", "样本文件不存在")
else:
    import dxf_diff as xd  # noqa: E402

    doc_r = ezdxf.readfile(path)
    F = xd.split_by_frames(doc_r.modelspace())
    counts = [len(vs.split_views(f["entities"])["views"]) for f in F]
    check("真实: 每个图框都分出 ≥2 个视图（不会把整图当一块）",
          all(c >= 2 for c in counts), str(counts))
    check("真实: T03 至少 4 个视图（主视/剖视/局部放大）", counts[3] >= 4, str(counts[3]))
    check("真实: 视图数与实测锚点一致", counts == [3, 3, 3, 4, 4, 3, 3, 2, 2], str(counts))

print("-" * 44)
print("VIEW TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                             "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
