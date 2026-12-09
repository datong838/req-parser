# -*- coding: utf-8 -*-
"""test_l3_blocks.py — A31：按表格线切区（固定比例分区会切断跨区大表）。

不加载模型：用 PIL 画合成页（图框 + 一到两张表），验证
  ① 图框被剔除（否则整页会聚成"一张 93% 的大表"）；
  ② 两张不同 y 范围的表不会被串成一簇（并查集链式传递踩过）；
  ③ 被分区切断的表会**扩张**所在分区，并在表内横线处切块（防 length）。
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PIL import Image, ImageDraw  # noqa: E402

import l3_tasks as L  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def page(path, w=1200, h=900, frame=True, tables=()):
    im = Image.new("L", (w, h), 255)
    d = ImageDraw.Draw(im)
    if frame:
        d.rectangle([4, 4, w - 5, h - 5], outline=0, width=3)
    for (x0, y0, x1, y1, rows, cols) in tables:
        d.rectangle([x0, y0, x1, y1], outline=0, width=2)
        for i in range(1, rows):
            y = y0 + (y1 - y0) * i // rows
            d.line([x0, y, x1, y], fill=0, width=2)
        for j in range(1, cols):
            x = x0 + (x1 - x0) * j // cols
            d.line([x, y0, x, y1], fill=0, width=2)
    im.save(path)
    return path


with tempfile.TemporaryDirectory() as td:
    # ① 图框必须剔除：只有边框的白页 → 0 个块
    p0 = page(os.path.join(td, "frame_only.png"))
    check("块检测: 只有图框 → 无块", L.detect_table_blocks(p0) == [],
          str(L.detect_table_blocks(p0)))

    # ② 一张表 → 1 块，bbox 贴近表本身（不含图框）
    p1 = page(os.path.join(td, "one.png"), tables=[(60, 300, 600, 800, 5, 4)])
    b1 = L.detect_table_blocks(p1)
    check("块检测: 一张表 → 1 块", len(b1) == 1, str(len(b1)))
    check("块检测: bbox 不含图框（y 不贴到 4）",
          b1 and b1[0]["bbox"][1] >= 250, str(b1 and b1[0]["bbox"]))

    # ③ 两张纵向分离的表 → 2 块（不能串成一簇）
    p2 = page(os.path.join(td, "two.png"),
              tables=[(60, 120, 600, 300, 3, 4), (60, 600, 900, 860, 4, 5)])
    b2 = L.detect_table_blocks(p2)
    check("块检测: 两张分离表 → 2 块（不串簇）", len(b2) == 2,
          str([b["bbox"] for b in b2]))

    # ④ 跨区大表 → 所在分区被扩张，且按表内横线切块
    p3 = page(os.path.join(td, "cross.png"), tables=[(50, 300, 600, 860, 8, 4)])
    plans = L.plan(p3, os.path.join(td, "l3"))
    names = [x["zone"] for x in plans]
    exp = [x for x in plans if x["expanded"]]
    check("分区: 被切断的表触发扩张", len(exp) >= 1, str([(x["zone"], x["bbox"]) for x in exp]))
    check("分区: 扩张后按表内横线切成多块", any("#" in n for n in names), str(names))
    check("分区: 切块后**扩张区**每块高度 ≤0.45H",
          all((x["bbox"][3] - x["bbox"][1]) <= 0.45 * 900
              for x in plans if x["expanded"]),
          str([(x["zone"], x["bbox"][3] - x["bbox"][1]) for x in plans if x["expanded"]]))

    # ⑤ 表头在底部（工程图技术要求表常见）也要能认出来
    import vlm_parse as vp
    # 真实形态：数据行有空格（特性符号列空着），只有底部表头行每格都有字
    g = [["17", "", "在表6条件下", "0/100或8级"],
         ["16", "", "牛油法", "耐磨测试"],
         ["序号", "试验项目", "试验标准", "判定基准"]]
    check("表头: 底部表头能认出（index=2）", vp.pick_header(g) == 2, str(vp.pick_header(g)))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("L3_BLOCKS TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
