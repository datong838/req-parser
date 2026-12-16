# -*- coding: utf-8 -*-
"""test_page_overview.py — 整页总览渲染契约（2026-12-16 用户要求）。"""
import hashlib
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import pymupdf  # noqa: E402
from PIL import Image  # noqa: E402
import page_overview as PO  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


with tempfile.TemporaryDirectory() as td:
    pdf = os.path.join(td, "syn.pdf")
    doc = pymupdf.open()
    pg = doc.new_page(width=300, height=200)
    pg.draw_rect(pymupdf.Rect(20, 20, 60, 60))
    doc.save(pdf)
    doc.close()

    items = [
        {"id": "I0001", "page": 1, "bbox": [30, 30, 80, 80]},     # reviewed (green)
        {"id": "I0002", "page": 1, "bbox": [120, 50, 180, 110]},  # reviewed (red)
        {"id": "I0003", "page": 1, "bbox": [200, 40, 250, 90]},   # other (gray)
        {"id": "I0004", "page": 2, "bbox": [10, 10, 50, 50]},     # 其它页不画
        {"id": "I0005", "page": 1, "bbox": [0, 0, 0, 0]},         # 无效框跳过
    ]
    reviewed = [
        {"id": "I0001", "grp": "01_已完成", "bbox": [28, 28, 82, 82], "final": "DONE_互补确认"},
        {"id": "I0002", "grp": "02_有问题", "bbox": [118, 48, 182, 112], "final": "TODO_未确认"},
    ]
    out1 = os.path.join(td, "ov1.jpg")
    ok = PO.render_overview(pdf, 1, items, reviewed, out1, page_size=(300, 200),
                            dpi=72, title="合成总览")
    check("渲染成功且文件存在", ok and os.path.exists(out1) and os.path.getsize(out1) > 1000,
          "%s %s" % (ok, os.path.getsize(out1) if os.path.exists(out1) else -1))
    im = Image.open(out1).convert("RGB")
    W, H = im.size
    check("顶部留白条加高（图例不压图面）", W == 300 and H > 200, "%dx%d" % (W, H))

    px = im.load()
    green = red = gray = 0
    for y in range(H):
        for x in range(W):
            R, G, B = px[x, y]
            if G > R + 25 and G > B + 15 and G < 235:
                green += 1
            elif R > G + 40 and R > B + 30 and R < 245:
                red += 1
            elif max(R, G, B) - min(R, G, B) < 22 and 95 < R < 185:
                gray += 1
    check("已完成条目画绿框", green >= 20, green)
    check("有问题条目画红框", red >= 20, red)
    check("同页其它解析条目画灰细框", gray >= 10, gray)

    out2 = os.path.join(td, "ov2.jpg")
    PO.render_overview(pdf, 1, items, reviewed, out2, page_size=(300, 200),
                       dpi=72, title="合成总览")
    check("同输入重渲染字节一致（可零差异重建）", md5(out1) == md5(out2))

    check("页码越界返回 False",
          PO.render_overview(pdf, 9, items, reviewed, os.path.join(td, "x.jpg"),
                             page_size=(300, 200), dpi=72) is False)
    check("源文件不存在返回 False",
          PO.render_overview(os.path.join(td, "nope.pdf"), 1, items, reviewed,
                             os.path.join(td, "y.jpg"), page_size=(300, 200), dpi=72) is False)
    check("无效 bbox 判定", PO._valid_bbox([0, 0, 0, 0]) is False
          and PO._valid_bbox([10, 10, 20, 20]) is True)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("PAGE OVERVIEW TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
