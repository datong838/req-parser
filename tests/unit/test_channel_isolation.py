# -*- coding: utf-8 -*-
"""test_channel_isolation.py — 干活通道文件级边界的守卫（2026-12-17 通道隔离优化）。

契约：
  1. 通道模块各自独立成文件，**通道之间不互相 import**
     （通道：dxf_channel / vector_curve / pdf_channel / ocr_l1 / vlm_parse / engines）；
  2. ② 矢量无文字层通道（C2）已从共享规则文件 `p2_hardspots.py` 拆到
     `vector_curve.py`：p2_hardspots 不再定义 C2 实现，只保留同名 lazy 转发（兼容旧调用）；
  3. ① 文本层直读的干活代码归 `pdf_channel.read_text_layer`，`chain.read_text_layer`
     只是编排层委托（编排脚本不再持有通道实现）；
  4. `l0_router` / `m1b` 仍不 import 任何通道（路由与干活分离）；
  5. 转发/坐标换算行为不变：合成 PDF 文本层读到 px 坐标（pt×dpi/72）。
"""
import ast
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import chain  # noqa: E402
import p2_hardspots  # noqa: E402
import pdf_channel  # noqa: E402
import vector_curve  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def _imports(path):
    t = ast.parse(open(path, encoding="utf-8").read())
    mods = set()
    for n in ast.walk(t):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split(".")[0])
    return mods


CHANNELS = ("dxf_channel", "vector_curve", "pdf_channel", "ocr_l1",
            "vlm_parse", "engines")
# 规则文件/共享工具（可被通道依赖，但不是通道）
for m in CHANNELS:
    im = _imports(os.path.join(SRC, m + ".py"))
    bad = im & (set(CHANNELS) - {m})
    check("通道间不互相 import: %s" % m, not bad, str(sorted(bad)))

# ② 通道已从共享规则文件拆出，且 p2_hardspots 只做懒转发
p2_src = open(os.path.join(SRC, "p2_hardspots.py"), encoding="utf-8").read()
for fn in ("probe_outlined_pages", "cluster_paths_to_boxes", "render_box",
           "bbox_pt_to_px", "recover_vector_text"):
    check("p2_hardspots 不再定义 C2 实现: %s" % fn,
          ("def %s(" % fn) not in p2_src)
    check("vector_curve 提供 %s" % fn, callable(getattr(vector_curve, fn, None)))
    check("p2_hardspots 同名字段可懒转发 %s" % fn,
          getattr(p2_hardspots, fn, None) is getattr(vector_curve, fn, None))
check("两处共用同一份 CFG（P2_C2* 环境变量口径）",
      getattr(p2_hardspots, "CFG", None) is getattr(vector_curve, "CFG", None))
vc_src = open(os.path.join(SRC, "vector_curve.py"), encoding="utf-8").read()
check("vector_curve 不包含 A9 规则实现",
      "def enhance_vertical_tokens" not in vc_src and "def a9_destructive" not in vc_src)
check("chain 的 P2-C2 直接走 vector_curve 通道",
      "import vector_curve as _p2c2" in open(os.path.join(ROOT, "scripts", "chain.py"),
                                             encoding="utf-8").read())

# ① 通道归位
check("pdf_channel.read_text_layer 存在", callable(getattr(pdf_channel, "read_text_layer", None)))
chain_src = open(os.path.join(ROOT, "scripts", "chain.py"), encoding="utf-8").read()
check("chain.read_text_layer 委托 pdf_channel",
      "pdf_channel.read_text_layer(path, page, dpi)" in chain_src)
check("chain 不再自己 extract_text_tokens 拼文本层",
      "pdf_channel.extract_text_tokens(path, pages=[page - 1])" not in chain_src)

# 路由模块不 import 通道（含新拆的 vector_curve）
for rm in ("l0_router", "m1b", "l0_textlayer", "l0_vector"):
    im = _imports(os.path.join(SRC, rm + ".py"))
    bad = im & set(CHANNELS)
    check("路由侧不依赖通道: %s" % rm, not bad, str(sorted(bad)))

# 行为不变：合成的 PDF 文本层在 px 空间（pt × 300/72），且 chain 委托结果一致
try:
    import pymupdf
    with tempfile.TemporaryDirectory() as td:
        pdf = os.path.join(td, "t.pdf")
        doc = pymupdf.open()
        pg = doc.new_page(width=842, height=595)
        pg.insert_text((72, 100), "310.2", fontsize=12)
        doc.save(pdf)
        doc.close()
        a = pdf_channel.read_text_layer(pdf, 1, 300)
        b = chain.read_text_layer(pdf, 1, 300)
        check("合成 PDF 读出文本层 1 条", len(a) == 1 and a[0]["text"] == "310.2", repr(a))
        if a:
            check("bbox 已换算到 px（x0≈300，不是 72pt）",
                  abs(a[0]["bbox"][0] - 300.0) <= 1.0, repr(a[0]["bbox"]))
            check("引擎名保持 pdf_text", a[0].get("engine") == "pdf_text")
        check("chain 委托与通道直调结果一致", a == b)
except Exception as e:                       # pragma: no cover
    check("合成 PDF 文本层冒烟", False, repr(e))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("CHANNEL ISOLATION TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
