# -*- coding: utf-8 -*-
"""dxf_channel 的块展开 + 单位读出 —— TDD 先行测试。

本文件先于实现存在：写成时 `read()` 既不展开 INSERT 也不读 $INSUNITS，
所以块相关与单位相关用例应当**红**。实现后必须全绿。

为什么块展开要测坐标：
  INSERT 带 insert / rotation / xscale，块内实体坐标是**块坐标系**。
  只把块掏空不做事变换，等于把文字搬到 (0,0) —— 这比不读更糟（错位置）。
  所以必须断言"变换后的位置"，而不是"读到了文字"。

为什么单位不许自动换算：
  下游 bbox 一律 page_px@300，改坐标语义会连锁破坏坐标契约。
  正确做法是**读出来并显式标记**，让调用方决定。$INSUNITS=0 时
  必须报 unit_unknown，不许默认 mm（否则英制图静默错 25.4 倍）。
"""
import math
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402
import dxf_channel as D  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def _newdoc(insunits=0):
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = insunits
    return doc


def _save(doc):
    fd, p = tempfile.mkstemp(suffix=".dxf")
    os.close(fd)
    doc.saveas(p)
    return p


def _tok_texts(r):
    return [t["text"] for t in r["tokens"]]


# ================================================================ A. 单位
print("[A] 单位读出（$INSUNITS）")
doc = _newdoc(insunits=4)                     # 4 = 毫米
msp = doc.modelspace()
msp.add_text("100", dxfattribs={"height": 2.5, "insert": (10, 20)})
r = D.read(_save(doc))
check("A1 INSUNITS=4 -> unit=mm", r.get("unit") == "mm", str(r.get("unit")))
check("A2 INSUNITS=4 -> unit_unknown=False", r.get("unit_unknown") is False,
      str(r.get("unit_unknown")))
check("A3 INSUNITS=4 -> 1 单位 = 1.0 mm", r.get("unit_mm") == 1.0, str(r.get("unit_mm")))

doc = _newdoc(insunits=1)                     # 1 = 英寸
doc.modelspace().add_text("1", dxfattribs={"height": 2.5, "insert": (0, 0)})
r = D.read(_save(doc))
check("A4 INSUNITS=1 -> unit=in", r.get("unit") == "in", str(r.get("unit")))
check("A5 INSUNITS=1 -> 1 单位 = 25.4 mm", r.get("unit_mm") == 25.4, str(r.get("unit_mm")))

doc = _newdoc(insunits=0)                     # 0 = 未指定（本批 557 的真实值）
doc.modelspace().add_text("100", dxfattribs={"height": 2.5, "insert": (10, 20)})
p0 = _save(doc)
r = D.read(p0)
check("A6 INSUNITS=0 -> unit_unknown=True（不许默认 mm）",
      r.get("unit_unknown") is True, str(r.get("unit_unknown")))
check("A7 INSUNITS=0 -> unit 为 None（不猜）", r.get("unit") is None, str(r.get("unit")))
check("A8 INSUNITS=0 -> unit_mm 为 None（不猜）", r.get("unit_mm") is None,
      str(r.get("unit_mm")))

print("[A9] 坐标不许被单位换算改动")
doc = _newdoc(insunits=1)                     # 英寸
doc.modelspace().add_text("X", dxfattribs={"height": 2.5, "insert": (10, 20)})
r = D.read(_save(doc))
bb = r["tokens"][0]["bbox"]
check("A9 英寸图 bbox 仍是原始 DXF 坐标（10,20 起）",
      abs(bb[0] - 10.0) < 1e-6 and abs(bb[1] - 20.0) < 1e-6, str(bb))

# ================================================================ B. 块展开
print("[B] 块展开（INSERT 递归）")
doc = _newdoc(insunits=4)
blk = doc.blocks.new(name="TITLE")
blk.add_text("HELLO_BLOCK", dxfattribs={"height": 2.5, "insert": (0, 0)})
doc.modelspace().add_blockref("TITLE", (100, 200))
r = D.read(_save(doc))
check("B1 块内 TEXT 被读出", "HELLO_BLOCK" in _tok_texts(r), str(_tok_texts(r)))

print("[B2] 块内文字必须做坐标变换（insert point 100,200）")
toks = [t for t in r["tokens"] if t["text"] == "HELLO_BLOCK"]
check("B2 块内文字位置随 INSERT 平移（x≈100, y≈200）",
      toks and abs(toks[0]["bbox"][0] - 100.0) < 1.0 and abs(toks[0]["bbox"][1] - 200.0) < 1.0,
      str(toks[0]["bbox"] if toks else None))
check("B3 块内 token 带来源标记 from_block",
      toks and toks[0].get("from_block") is True, str(toks[0] if toks else None))
check("B4 块内 token 记 block_name",
      toks and toks[0].get("block_name") == "TITLE", str(toks[0].get("block_name") if toks else None))

print("[B5] 缩放变换（xscale=2）")
doc = _newdoc(insunits=4)
b = doc.blocks.new(name="S2")
b.add_text("S", dxfattribs={"height": 2.5, "insert": (0, 0)})
doc.modelspace().add_blockref("S2", (0, 0), dxfattribs={"xscale": 2.0, "yscale": 2.0})
r = D.read(_save(doc))
t = [x for x in r["tokens"] if x["text"] == "S"]
check("B5 缩放后宽度翻倍（height 2.5 -> 5 供 bbox 计算）",
      t and abs((t[0]["bbox"][3] - t[0]["bbox"][1]) - 5.0) < 1.5,
      str(t[0]["bbox"] if t else None))

print("[B6] 嵌套块（A 内 INSERT B，B 内有文字）")
doc = _newdoc(insunits=4)
inner = doc.blocks.new(name="INNER")
inner.add_text("NESTED", dxfattribs={"height": 2.5, "insert": (0, 0)})
outer = doc.blocks.new(name="OUTER")
outer.add_blockref("INNER", (5, 5))
doc.modelspace().add_blockref("OUTER", (50, 60))
r = D.read(_save(doc))
nt = [x for x in r["tokens"] if x["text"] == "NESTED"]
check("B6 嵌套块文字被读出", bool(nt), str(_tok_texts(r)))
check("B7 嵌套块位置叠加两层平移（x≈55, y≈65）",
      nt and abs(nt[0]["bbox"][0] - 55.0) < 1.0 and abs(nt[0]["bbox"][1] - 65.0) < 1.0,
      str(nt[0]["bbox"] if nt else None))
check("B8 嵌套块记 depth=2", nt and nt[0].get("depth") == 2, str(nt[0].get("depth") if nt else None))

print("[B9] 自引用块不许死循环")
doc = _newdoc(insunits=4)
rec = doc.blocks.new(name="REC")
rec.add_text("R", dxfattribs={"height": 2.5, "insert": (0, 0)})
rec.add_blockref("REC", (1, 1))
doc.modelspace().add_blockref("REC", (0, 0))
try:
    r = D.read(_save(doc))
    check("B9 自引用块不抛异常且能返回", True)
    check("B10 自引用被深度上限挡住并记 errors",
          any("深度" in e or "递归" in e or "循环" in e for e in (r.get("errors") or [])),
          str(r.get("errors")))
except RecursionError:
    check("B9 自引用块不抛异常且能返回", False, "RecursionError")
    check("B10 自引用被深度上限挡住并记 errors", False, "未实现")

print("[B11] 块属性 ATTRIB 也要读")
doc = _newdoc(insunits=4)
blk = doc.blocks.new(name="TB2")
blk.add_attdef("PARTNO", dxfattribs={"height": 2.5, "insert": (0, 0)})
ref = doc.modelspace().add_blockref("TB2", (30, 40))
ref.add_attrib("PARTNO", "DP36111A00935", dxfattribs={"height": 2.5, "insert": (0, 0)})
r = D.read(_save(doc))
check("B11 块属性值被读出",
      any("DP36111A00935" in t for t in _tok_texts(r)), str(_tok_texts(r)))

print("[B12] 块内无文字时 token 数不受影响（557 的 *X0 匿名块场景）")
doc = _newdoc(insunits=0)
gb = doc.blocks.new(name="GEOM")
for i in range(6):
    gb.add_line((i, 0), (i, 5))
doc.modelspace().add_blockref("GEOM", (0, 0))
doc.modelspace().add_text("TOP", dxfattribs={"height": 2.5, "insert": (0, 0)})
r = D.read(_save(doc))
check("B12 纯几何块不产生 token，顶层文字正常",
      _tok_texts(r) == ["TOP"], str(_tok_texts(r)))
check("B13 块统计里有 INSERT 计数", r["stats"].get("INSERT", 0) >= 1, str(r["stats"]))

print("[B14] 顶层实体行为不回归")
doc = _newdoc(insunits=4)
m = doc.modelspace()
m.add_text("T1", dxfattribs={"height": 2.5, "insert": (1, 1)})
m.add_mtext("M1", dxfattribs={"char_height": 2.5, "insert": (2, 2)})
r = D.read(_save(doc))
check("B14 顶层 TEXT/MTEXT 照旧读出", set(_tok_texts(r)) == {"T1", "M1"}, str(_tok_texts(r)))
check("B15 顶层 token 不带 from_block 标记",
      all(not t.get("from_block") for t in r["tokens"]), str(r["tokens"][0]))

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("FAIL %s  %s" % (name, detail))
print("DXF_CHANNEL TEST %d/%d" % (len(results) - len(bad), len(results)))
sys.exit(1 if bad else 0)
