# -*- coding: utf-8 -*-
"""test_pdf_channel.py — M2 PDF 通道契约测试（T1）。

契约：
  1. 真测试件（文字转曲线）：无文本层 → token=0；渲染 300dpi 尺寸正确
  2. 合成文本层 PDF：token 有 text/bbox/page，坐标有效（非全零、在页面内）
  3. 分页渲染：多页只渲染指定页
  4. 归一契约：token 字段齐全，bbox 为 4 元素数值
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pdf_channel as pc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


PDF = r"D:\work\projects\工程实例\测试例子\需求\36111A00937-0101A.PDF"
tmp = tempfile.mkdtemp()

# ---- 1) 真测试件：无文本层（文字转曲线） ----
if os.path.exists(PDF):
    info = pc.pdf_info(PDF)
    check("真件页数=2", info["pages"] == 2, str(info["pages"]))
    check("真件近乎无文本层(<100字符)",
          sum(p["chars"] for p in info["per_page"]) < 100,
          str([p["chars"] for p in info["per_page"]]))
    tokens = pc.extract_text_tokens(PDF)
    check("真件 token 极少(<10)", len(tokens) < 10, str(len(tokens)))

    rendered = pc.render_pages(PDF, dpi=300, outdir=tmp, prefix="real")
    check("真件渲染 2 页", len(rendered) == 2, str(len(rendered)))
    r0 = rendered[0]
    # A3 横向 300dpi ≈ 4961x3508；A4 纵向 ≈ 2480x3508。只验合理区间。
    check("渲染尺寸合理(>2000px)", r0["width"] > 2000 and r0["height"] > 2000,
          "%dx%d" % (r0["width"], r0["height"]))
    check("PNG 文件真实存在", all(os.path.getsize(x["png"]) > 10000 for x in rendered),
          str([os.path.getsize(x["png"]) for x in rendered]))
    check("渲染 dpi 记录=300", r0["dpi"] == 300, str(r0["dpi"]))

# ---- 2) 合成文本层 PDF ----
import pymupdf
sp = os.path.join(tmp, "synthetic.pdf")
d = pymupdf.open()
p1 = d.new_page(width=595, height=842)  # A4 pt
p1.insert_text((72, 100), "phi48 H10 tolerance 0.05", fontsize=12)
p1.insert_text((72, 130), "material AL6063", fontsize=12)
p2 = d.new_page(width=595, height=842)
p2.insert_text((72, 100), "page two text", fontsize=12)
d.save(sp)
d.close()

info2 = pc.pdf_info(sp)
check("合成件 2 页", info2["pages"] == 2, str(info2["pages"]))
check("合成件有文本层", sum(x["chars"] for x in info2["per_page"]) > 20,
      str([x["chars"] for x in info2["per_page"]]))

tokens2 = pc.extract_text_tokens(sp)
check("合成件 token>0", len(tokens2) > 0, str(len(tokens2)))
if tokens2:
    t = tokens2[0]
    check("token 字段齐全", {"text", "bbox", "page", "source"} <= set(t.keys()), str(t.keys()))
    check("bbox 为 4 元素数值",
          isinstance(t["bbox"], list) and len(t["bbox"]) == 4
          and all(isinstance(v, (int, float)) for v in t["bbox"]), str(t["bbox"]))
    x0, y0, x1, y1 = t["bbox"]
    check("bbox 有效(x1>x0, y1>y0)", x1 > x0 and y1 > y0, str(t["bbox"]))
    check("bbox 在页面内(0-600,0-850)",
          0 <= x0 < 600 and 0 <= y0 < 850 and x1 <= 620 and y1 <= 880, str(t["bbox"]))
    check("token 含 phi48", any("phi48" in x["text"] for x in tokens2),
          str([x["text"][:20] for x in tokens2]))
    check("token 分页正确(page 1/2 都有)",
          len({x["page"] for x in tokens2}) == 2, str({x["page"] for x in tokens2}))

# ---- 3) 指定页渲染 ----
r_one = pc.render_pages(sp, dpi=150, outdir=tmp, pages=[1], prefix="onepage")
check("指定单页渲染只出 1 张", len(r_one) == 1 and r_one[0]["page"] == 1, str(r_one))

# ---- 4) 异常输入 ----
bad = os.path.join(tmp, "bad.pdf")
open(bad, "wb").write(b"not a pdf at all")
try:
    pc.pdf_info(bad)
    check("损坏PDF 抛异常(由调用方捕获)", False, "未抛")
except Exception as e:
    check("损坏PDF 抛异常(由调用方捕获)", True, type(e).__name__)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("PDF CHANNEL TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
