# -*- coding: utf-8 -*-
"""test_l0_router.py — L0 分流闸门契约测试（T1 单元层，不依赖 CAD/模型）。

契约：
  1. 五路分流正确：DXF→VECTOR / PDF有层→TEXT / PDF无层→RENDER / STEP→STEP / 图片→IMAGE
  2. fail-closed：不存在/损坏/未知扩展 → L0_UNKNOWN，绝不抛异常
  3. 伪文本层判据：ratio < 0.72 → RENDER（Mac 实测阈值）
  4. 真实测试件落位正确（36111 PDF 必须 L0_RENDER——文字转曲线）
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, "..", "..", "src"))
sys.path.insert(0, SRC)

from l0_router import route, TEXT_LAYER_SANE_MIN  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# 1) 真实测试件（金标准样本）
PDF = r"D:\work\projects\工程实例\测试例子\需求\36111A00937-0101A.PDF"
STP = r"D:\work\projects\工程实例\测试例子\需求\外管组.stp"
if os.path.exists(PDF):
    r = route(PDF)
    check("T4测试PDF → L0_RENDER(文字转曲线)", r["route"] == "L0_RENDER", r["detail"])
    m = r["meta"]
    check("PDF meta 齐全(pages/text/drawings/ratio)",
          m.get("pages") == 2 and "text_chars" in m and "drawings" in m
          and "text_draw_ratio" in m, str(m.get("pages")))
    check("42字符 vs 6269对象(转曲线特征)", m.get("text_chars") == 42, m.get("text_chars"))
if os.path.exists(STP):
    r = route(STP)
    check("测试STP → L0_STEP", r["route"] == "L0_STEP", r["detail"])

# 2) 五路分流(合成文件)
tmp = tempfile.mkdtemp()
dxf = os.path.join(tmp, "a.dxf")
open(dxf, "w").write("0\nSECTION\n")
r = route(dxf)
check("DXF → L0_VECTOR", r["route"] == "L0_VECTOR", r["detail"])

dwg = os.path.join(tmp, "b.dwg")
open(dwg, "wb").write(b"AC1021 fake")
check("DWG → L0_DWG_CONVERT", route(dwg)["route"] == "L0_DWG_CONVERT")

png = os.path.join(tmp, "c.png")
open(png, "wb").write(b"\x89PNG fake")
check("PNG → L0_IMAGE", route(png)["route"] == "L0_IMAGE")

# 3) fail-closed
check("不存在 → L0_UNKNOWN 不抛", route(os.path.join(tmp, "nope.pdf"))["route"] == "L0_UNKNOWN")
bad = os.path.join(tmp, "bad.pdf")
open(bad, "wb").write(b"not a pdf")
r = route(bad)
check("损坏PDF → L0_UNKNOWN 不抛", r["route"] == "L0_UNKNOWN" and "异常" in r["detail"], r["detail"])
weird = os.path.join(tmp, "x.zzz")
open(weird, "w").write("x")
check("未知扩展 → L0_UNKNOWN", route(weird)["route"] == "L0_UNKNOWN")

# 4) 伪文本层阈值单调性(合成PDF:一层文字一层矢量)
try:
    import pymupdf
    thin = os.path.join(tmp, "thin.pdf")
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((72, 72), "tiny")  # 少量文字
    p.draw_line(pymupdf.Point(0, 0), pymupdf.Point(600, 800))  # 矢量
    for _ in range(200):
        p.draw_line(pymupdf.Point(0, 0), pymupdf.Point(400, 500))
    d.save(thin)
    r = route(thin)
    check("低ratio合成PDF → RENDER(<%s)" % TEXT_LAYER_SANE_MIN,
          r["route"] == "L0_RENDER", "%s ratio=%s" % (r["route"], r["meta"].get("text_draw_ratio")))

    rich = os.path.join(tmp, "rich.pdf")
    d2 = pymupdf.open()
    p2 = d2.new_page()
    # 判据看的是「右下区（标题栏惯例位置）有无足量文本」，**不是全页文本总量**。
    # 所以合成样本必须把文字放在右下区，否则测不到判据本身。
    # （2026-12-02 判据换代后修正：旧样本文字全在左上，按新判据本就该 TEXT_PARTIAL）
    for i in range(6):
        p2.insert_text((420, 560 + i * 14), "part no 12345 qty 2 material AL6063")
    d2.save(rich)
    r2 = route(rich)
    check("右下区足量文本 → TEXT_RICH/L0_TEXT", r2["route"] == "L0_TEXT",
          "%s cls=%s %s" % (r2["route"], r2["meta"].get("cls"),
                            r2["meta"].get("cls_why")))
    check("合成工程图判 TEXT_RICH", r2["meta"].get("cls") == "TEXT_RICH",
          r2["meta"].get("cls_why"))
except ImportError:
    check("pymupdf 可用(合成PDF测试)", False, "无 pymupdf")


# 5) cls → route 映射（只有 TEXT_RICH 允许纯文本直读，其余一律渲染）
try:
    import l0_textlayer as lt
    for cls, want in (("TEXT_RICH", "L0_TEXT"), ("TEXT_PARTIAL", "L0_RENDER"),
                      ("PSEUDO", "L0_RENDER"), ("RENDER_ONLY", "L0_RENDER")):
        check("映射 %s → %s" % (cls, want), lt.ROUTE_OF[cls] == want)
except ImportError:
    check("l0_textlayer 可导入", False, "缺模块")


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("L0 ROUTER TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
