# -*- coding: utf-8 -*-
"""vector_table + drawing_tables_86.json 回归（2026-12-16 表格转文字表格）。

覆盖：
  - DXF 公差表矢量解析：锚点定位、同行 `>` 拼回区间、%%P→±、按 x 排 A/B 列；
  - 多份副本不一致 / 缺允差 → 拒绝用它（返回 None，不猜）；
  - 知识表 JSON 结构自洽（6 张表，列/行宽度一致，来源合法）。
"""
import json
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402
from vector_table import tolerance_limit_table  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def _mk(rows, copies=1, broken=False):
    """造一张矢量公差表 DXF（TEXT 实体；rows=[(range, '>', tolA, tolB)]）。"""
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    for c in range(copies):
        ox = 1000.0 * c
        y0 = 300.0
        msp.add_text("STANDARD TOLERANCE LIMITS").set_placement((ox + 10, y0))
        msp.add_text("UNLESS OTHER SPECIFIED.").set_placement((ox + 10, y0 - 10))
        msp.add_text("TOLERANCE(mm)").set_placement((ox + 80, y0 - 20))
        msp.add_text("RANGE").set_placement((ox + 5, y0 - 28))
        msp.add_text("A").set_placement((ox + 100, y0 - 28))
        msp.add_text("B").set_placement((ox + 150, y0 - 28))
        for i, (rng, prefix, ta, tb) in enumerate(rows):
            y = y0 - 45 - 15 * i
            msp.add_text(rng).set_placement((ox + 12, y))
            if prefix:
                msp.add_text(prefix).set_placement((ox + 2, y + 0.3))
            msp.add_text(ta).set_placement((ox + 75, y))
            if not (broken and i == 0):
                msp.add_text(tb).set_placement((ox + 126, y))
    fd, p = tempfile.mkstemp(suffix=".dxf")
    os.close(fd)
    doc.saveas(p)
    return p


ROWS = [("0~6", ">", "%%P0.08", "%%P0.14"),
        ("6~30", ">", "%%P0.1", "%%P0.2"),
        ("600~", ">", "%%P0.5", "%%P0.6")]

# A1 正常解析
p = _mk(ROWS)
r = tolerance_limit_table(p)
os.remove(p)
check("A1 识别到表", bool(r), str(r))
check("A2 列头 RANGE + A/B 允差列",
      r and r["columns"] == ["RANGE", "TOLERANCE (mm) A", "TOLERANCE (mm) B"], str(r and r["columns"]))
check("A3 `>` 拼回区间 + %P→± + 三行",
      r and r["rows"] == [[">0~6", "±0.08", "±0.14"], [">6~30", "±0.1", "±0.2"],
                          [">600~", "±0.5", "±0.6"]], str(r and r["rows"]))
check("A4 原文 `600~` 不擅自补 1200（保真，由调用方按图补全）",
      r and r["rows"][-1][0] == ">600~", str(r and r["rows"][-1]))

# A5 两份副本一致 → 通过
p = _mk(ROWS, copies=2)
r = tolerance_limit_table(p)
os.remove(p)
check("A5 两份副本一致则通过并报告 copies=2", r and r.get("copies") == 2, str(r and r.get("copies")))

# A6 缺允差 → 不猜，返回 None
p = _mk(ROWS, broken=True)
r = tolerance_limit_table(p)
os.remove(p)
check("A6 行缺允差 → 返回 None（绝不猜）", r is None, str(r))

# A7 无锚点 → None
doc = ezdxf.new("R2018")
doc.modelspace().add_text("HELLO").set_placement((0, 0))
fd, p = tempfile.mkstemp(suffix=".dxf")
os.close(fd)
doc.saveas(p)
r = tolerance_limit_table(p)
os.remove(p)
check("A7 无锚点文本 → 返回 None", r is None, str(r))

# B 表格知识 JSON 自洽
fp = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "drawing_tables_86.json")
doc = json.load(open(fp, encoding="utf-8"))
tabs = doc.get("tables") or []
keys = {(t["req"], t["id"]) for t in tabs}
want = {("5 H67A", "I0188"), ("6 H66A二排", "I0236"), ("7 H66A三排", "I0070"),
        ("3 G68", "I0159"), ("2 M50", "I0284"), ("9 761外管", "I0430")}
check("B1 6 张表齐全", keys == want, str(keys ^ want))
check("B2 每张表列/行宽一致且来源合法",
      all(t.get("columns") and t.get("rows")
          and all(len(r) == len(t["columns"]) for r in t["rows"])
          and t.get("source") in ("vector_dxf", "vlm_read")
          and t.get("note") for t in tabs),
      str([t.get("id") for t in tabs if not all(len(r) == len(t["columns"]) for r in t["rows"])]))
check("B3 I0070 基准表四列四行",
      next(t for t in tabs if t["id"] == "I0070")["columns"] == ["基准", "页码", "描述", "方向"]
      and len(next(t for t in tabs if t["id"] == "I0070")["rows"]) == 4)
check("B4 I0236 未注公差表 6 档 + 末档 >600~1200",
      next(t for t in tabs if t["id"] == "I0236")["rows"][-1]
      == [">600~1200", "±0.5", "±0.6"])

bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("FAIL %s  %s" % (name, detail))
print("VECTOR_TABLE TEST %d/%d" % (len(results) - len(bad), len(results)))
sys.exit(1 if bad else 0)
