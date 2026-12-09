# -*- coding: utf-8 -*-
"""图框策略 B（锚点兜底）测试。

为什么用合成 DXF 而不是"把开发集的块炸开"
----------------------------------------
炸开块后，块内实体散到 `1轮廓实线层`/`6文字层`，**`图框层` 直接消失**，
锚点自然找不到——那模拟的不是"另一种制图规范"，而是"把图框拆了"。
真实场景（留出集组 2）是图框线本来就画在 `图框` 图层上。
所以这里手写散线图框，把变量控制住。

测的是"边界"而不是"happy path"：
- 两框间距 > gap → 分成 2 张；间距 < gap → 合并（已知限制，显式断言）
- 没有锚点图层 → 0 框（fail-closed，不许猜）
- 关键字配错 → 0 框
- 有块时走策略 A，不触发 B
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import ezdxf  # noqa: E402
import dxf_diff as xd  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


TPL = {
    "layer": "图框层",
    "block_keywords": ["landscape"],
    "exclude_keywords": [],
    "paper": {"A3": [420.0, 297.0], "A4": [297.0, 210.0]},
    "default_paper": "A3",
    "anchor_layer_keywords": ["图框", "bord", "frame", "title"],
    "anchor_gap": 100.0,
}


def add_frame(msp, x0, y0, w=420.0, h=297.0, tag="A-01"):
    """画一个"散线图框"：边框在 `图框` 层，标题栏文字也在同一层。"""
    msp.add_lwpolyline([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)],
                       close=True, dxfattribs={"layer": "图框"})
    msp.add_text(tag, height=6,
                 dxfattribs={"layer": "图框"}).set_placement((x0 + w * 0.65, y0 + 12))
    # 标题栏竖线（真实图纸都有，用来验证同层多条线聚类）
    msp.add_line((x0 + w * 0.6, y0), (x0 + w * 0.6, y0 + 40),
                 dxfattribs={"layer": "图框"})
    # 零件几何，放在 0 层（用来验证归属）
    msp.add_line((x0 + 20, y0 + 100), (x0 + w - 20, y0 + 100),
                 dxfattribs={"layer": "0"})
    msp.add_circle((x0 + w / 2, y0 + h / 2), 30, dxfattribs={"layer": "0"})


def new_doc():
    doc = ezdxf.new("R2018")
    return doc, doc.modelspace()


# ============ 1. 两块相距 180mm（> gap 100）→ 必须分成 2 张 ============
doc, msp = new_doc()
add_frame(msp, 0, 0, tag="P-001")
add_frame(msp, 600, 0, tag="P-002")          # 间距 600-420=180
fr = xd.split_by_frames(msp, template=TPL)
check("两框间距 180 > gap 100 → 切成 2 张", len(fr) == 2, "得到 %d" % len(fr))
check("分出的图框走的是锚点策略", all(f.get("source") == "anchor" for f in fr),
      str([f.get("source") for f in fr]))
n0 = [len(f["entities"]) for f in fr]
check("每张图纸都拿到了自己的零件几何（各 3 个实体）",
      all(n >= 3 for n in n0), str(n0))
xs = sorted(f["origin"][0] for f in fr)
check("两张图纸的 origin 分别靠近各自左边框", abs(xs[0]) < 5 and abs(xs[1] - 600) < 5,
      str([round(v, 1) for v in xs]))

# ============ 2. 单框 ============
doc, msp = new_doc()
add_frame(msp, 100, 50)
fr = xd.split_by_frames(msp, template=TPL)
check("单框 → 1 张", len(fr) == 1, "得到 %d" % len(fr))
check("单框: origin 落在框左下角附近",
      abs(fr[0]["origin"][0] - 100) < 5 and abs(fr[0]["origin"][1] - 50) < 5,
      str(fr[0]["origin"]) if fr else "—")

# ============ 3. 没有锚点图层 → 0（fail-closed，不许猜） ============
doc, msp = new_doc()
msp.add_line((0, 0), (420, 0), dxfattribs={"layer": "0"})
msp.add_line((0, 297), (420, 297), dxfattribs={"layer": "0"})
check("全在 0 层、无图框标志 → 0 张（不猜）",
      len(xd.split_by_frames(msp, template=TPL)) == 0)

# ============ 4. 关键字配错 → 0 ============
doc, msp = new_doc()
add_frame(msp, 0, 0)
bad = dict(TPL, anchor_layer_keywords=["完全不存在的层"])
check("锚点关键字配错 → 0 张",
      len(xd.split_by_frames(msp, template=bad)) == 0)

# ============ 5. 有块时优先走策略 A，不触发 B ============
doc, msp = new_doc()
blk = doc.blocks.new("landscape_A3")
blk.add_lwpolyline([(0, 0), (420, 0), (420, 297), (0, 297)], close=True)
msp.add_blockref("landscape_A3", (0, 0), dxfattribs={"layer": "图框层"})
# 同时放一个"图框"层的散线，验证 A 命中时不会被 B 抢
msp.add_line((1000, 1000), (1010, 1000), dxfattribs={"layer": "图框"})
fr = xd.split_by_frames(msp, template=TPL)
check("有块 → 走策略 A（source 非 anchor）",
      len(fr) == 1 and fr[0].get("source") in (None, "block"),
      str([(f.get("source"), f["paper"]) for f in fr]))
check("有块时纸张由块名解析（A3）", fr and fr[0]["paper"] == "A3",
      str(fr[0]["paper"]) if fr else "—")

# ============ 6. 已知限制：间距 < gap 会合并（显式断言，不假装没有） ============
doc, msp = new_doc()
add_frame(msp, 0, 0, tag="P-001")
add_frame(msp, 460, 0, tag="P-002")          # 间距 460-420=40 < 100
fr = xd.split_by_frames(msp, template=TPL)
check("已知限制: 间距 40 < gap 100 → 合并成 1 张（需调小 anchor_gap）",
      len(fr) == 1, "得到 %d" % len(fr))

# ============ 7. N-006 内容种子：英文标题栏（层名种子全盲的形态） ============
# 组8需求版实测形态：实体全在 '0' 层（'图框' 层存在但空），标题栏词只在 TEXT 里。
# 两"图纸"相距 600mm，每张：边框散线 + 英文标题栏文本 + 零件几何，全部 0 层。
TPL_EN = dict(TPL, anchor_text_keywords=["drawn by", "designed by", "item code"])
TPL_NO_TEXT = dict(TPL, anchor_text_keywords=[])


def add_en_frame(msp, x0, y0, w=420.0, h=297.0):
    """英文标题栏图纸：边框/文本/几何全在 0 层（N-006 实测形态）。"""
    msp.add_lwpolyline([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)],
                       close=True, dxfattribs={"layer": "0"})
    msp.add_text("Drawn By:", height=4,
                 dxfattribs={"layer": "0"}).set_placement((x0 + 300, y0 + 12))
    msp.add_text("Designed By:", height=4,
                 dxfattribs={"layer": "0"}).set_placement((x0 + 300, y0 + 22))
    msp.add_text("Item Code:", height=4,
                 dxfattribs={"layer": "0"}).set_placement((x0 + 300, y0 + 32))
    msp.add_line((x0 + 20, y0 + 100), (x0 + w - 20, y0 + 100),
                 dxfattribs={"layer": "0"})
    msp.add_circle((x0 + w / 2, y0 + h / 2), 30, dxfattribs={"layer": "0"})


doc, msp = new_doc()
add_en_frame(msp, 0, 0)
add_en_frame(msp, 600, 0)
fr = xd.split_by_frames(msp, template=TPL_EN)
check("N-006: 全 0 层 + 英文标题栏文本 → 内容种子切出 2 张", len(fr) == 2,
      "得到 %d" % len(fr))

fr = xd.split_by_frames(msp, template=TPL_NO_TEXT)
check("N-006 反例: 关掉内容种子 → 同图 0 张（判据断了结论必须断）",
      len(fr) == 0, "得到 %d" % len(fr))

# 中文图不受影响：层名种子在，内容种子不参与（hit_layer 已命中就不读文本）
doc, msp = new_doc()
add_frame(msp, 0, 0, tag="P-ZH")
fr = xd.split_by_frames(msp, template=TPL_NO_TEXT)
check("N-006: 中文图（层名种子）关词表不受影响 → 仍 1 张", len(fr) == 1,
      "得到 %d" % len(fr))

# 混合形态：一张中文一张英文，两种种子各救各的
doc, msp = new_doc()
add_frame(msp, 0, 0, tag="P-ZH")
add_en_frame(msp, 600, 0)
fr = xd.split_by_frames(msp, template=TPL_EN)
check("N-006: 中英混合 → 层名+内容双种子合计 2 张", len(fr) == 2,
      "得到 %d" % len(fr))

print("FRAME_B TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
