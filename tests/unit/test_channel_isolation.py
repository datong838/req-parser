# -*- coding: utf-8 -*-
"""test_channel_isolation.py — 干活通道文件级边界的守卫（2026-12-17 通道隔离优化）。

分层契约（四类需求各走各的通道文件，改一个通道不牵动别的通道）：
  路由层（只管分，不 import 通道）: l0_router / l0_textlayer / l0_vector / m1b
  通道层（干活的，各自独立成文件，互不 import）:
      ① 文本层直读        pdf_channel        （read_text_layer / read_text_direct）
      ② 矢量无文字层补源  vector_curve       （C2，从 p2_hardspots 拆出）
      ③④ 渲染读数         render_channel     （L1 / L2-a / L3 / A9，从 chain.py 拆出）
      矢量直读            dxf_channel
  引擎原语（通道可调用的读数能力，自身不 import 通道、互不 import）:
      ocr_l1 / vlm_parse / engines
  编排层（只分派与串流程，不持有读数实现）: scripts/chain.py
      run() → run_text_direct(①) / run_render(②③④)

本测试守：
  1. 通道之间不互相 import；引擎原语不依赖通道；路由层不依赖通道；
  2. chain.py 不再持有 ①②③④ 的读数实现（AST 查无 def read_*，只有薄入口与兼容别名）；
  3. render_channel.read_page 不接收 PDF 路径、不 import pdf_channel（渲染与文本层归 ①）；
  4. 行为不变：合成 PDF 文本层读出 px 坐标且 chain 委托一致；read_page 的读数/留痕行为不变。
"""
import ast
import inspect
import json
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
import render_channel  # noqa: E402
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


CHANNELS = ("dxf_channel", "vector_curve", "pdf_channel", "render_channel")
ENGINES = ("ocr_l1", "vlm_parse", "engines")

# ---- 1) 通道之间不互相 import（改一个通道不会牵动另一个）----
for m in CHANNELS:
    im = _imports(os.path.join(SRC, m + ".py"))
    bad = im & (set(CHANNELS) - {m})
    check("通道间不互相 import: %s" % m, not bad, str(sorted(bad)))

# ---- 2) 引擎原语不依赖通道，也不互相 import ----
for m in ENGINES:
    im = _imports(os.path.join(SRC, m + ".py"))
    bad = im & set(CHANNELS)
    check("引擎原语不 import 通道: %s" % m, not bad, str(sorted(bad)))
    bad = im & (set(ENGINES) - {m})
    check("引擎原语不互相 import: %s" % m, not bad, str(sorted(bad)))

# ①② 通道（文本直读/矢量补源/矢量直读）不依赖任何引擎原语（它们零 OCR/零模型）
for m in ("dxf_channel", "vector_curve", "pdf_channel"):
    im = _imports(os.path.join(SRC, m + ".py"))
    bad = im & set(ENGINES)
    check("非渲染通道不依赖引擎原语: %s" % m, not bad, str(sorted(bad)))

# ③④ 渲染通道只调引擎原语与共享规则，不碰路由/其它通道
rc_im = _imports(os.path.join(SRC, "render_channel.py"))
check("render_channel 不 import 路由",
      not (rc_im & {"l0_router", "l0_textlayer", "l0_vector", "m1b"}), str(sorted(rc_im)))
check("render_channel 不 import 其它通道",
      not (rc_im & (set(CHANNELS) - {"render_channel"})), str(sorted(rc_im)))
check("render_channel 依赖引擎原语（L1/L2/L3 读数在这里）",
      {"ocr_l1", "vlm_parse", "engines"} <= rc_im, str(sorted(rc_im)))

# ---- 3) 路由侧不 import 任何通道（含新拆的 render_channel）----
for rm in ("l0_router", "m1b", "l0_textlayer", "l0_vector"):
    im = _imports(os.path.join(SRC, rm + ".py"))
    bad = im & set(CHANNELS)
    check("路由侧不依赖通道: %s" % rm, not bad, str(sorted(bad)))

# ---- 4) ②/① 既有隔离不回归 ----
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

# ---- 5) chain.py 不再持有读数实现：只有编排入口 + 兼容别名 ----
chain_src = open(os.path.join(ROOT, "scripts", "chain.py"), encoding="utf-8").read()
ct = ast.parse(chain_src)
defs = {n.name: n for n in ct.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
for gone in ("read_l1", "read_l2a", "read_l2a_zoned", "read_l3", "_P2L3Adapter"):
    check("chain 不再定义实现: %s" % gone, gone not in defs)
for entry in ("run_text_direct", "run_render", "run"):
    check("chain 定义编排入口: %s" % entry, entry in defs)
check("chain 的读数函数别名即 render_channel 实现（同一对象）",
      all(getattr(chain, fn) is getattr(render_channel, fn)
          for fn in ("read_l1", "read_l2a", "read_l2a_zoned", "read_l3",
                     "channel_disposition")),
      str([fn for fn in ("read_l1", "read_l2a", "read_l2a_zoned", "read_l3",
                         "channel_disposition")
           if getattr(chain, fn, None) is not getattr(render_channel, fn, None)]))
check("chain 的 P2-C2 走 vector_curve 通道",
      "import vector_curve as _p2c2" in chain_src)
check("chain.run 按 route 分派到两个通道入口",
      "run_text_direct(path, page, out_dir, t0=t_all)" in chain_src
      and "run_render(path, page, png, W, H, out_dir, l1_tokens=l1_tokens)" in chain_src)
check("chain.run 不再直接调 L1/L2/L3 读数实现",
      not any(x in chain_src for x in ('reads["paddle_l1"] = read_l1(',
                                       "read_l2a_zoned(\n",
                                       "read_l3(\n")))
check("chain.run_text_direct 委托 pdf_channel",
      "pdf_channel.read_text_direct(path, page, dpi=DPI, t0=t0)" in chain_src)
check("chain.run_render 委托 render_channel.read_page",
      "render_channel.read_page(png, page, W, H, out_dir, l1_tokens=l1_tokens," in chain_src)
check("chain 不再有 chain_state 死钩子", "chain_state" not in chain_src)

# ---- 6) ① 通道：文本直读 + 文本层补充 ----
check("pdf_channel.read_text_layer 存在", callable(getattr(pdf_channel, "read_text_layer", None)))
check("pdf_channel.read_text_direct 存在", callable(getattr(pdf_channel, "read_text_direct", None)))
check("chain.read_text_layer 委托 pdf_channel",
      "pdf_channel.read_text_layer(path, page, dpi)" in chain_src)
check("chain 不再自己 extract_text_tokens 拼文本层",
      "pdf_channel.extract_text_tokens(path, pages=[page - 1])" not in chain_src)

# ---- 7) ③④ 通道：read_page 不接 PDF 路径（不碰文本层），形状与 ① 同口径 ----
params = list(inspect.signature(render_channel.read_page).parameters)
check("read_page 不接收 PDF 路径（文本层归 ①）", "path" not in params, str(params))
check("read_page 参数含 png/out_dir/l1_tokens/reads/infos",
      {"png", "out_dir", "l1_tokens", "reads", "infos"} <= set(params), str(params))
check("render_channel 提供 ③④ 读数实现",
      all(callable(getattr(render_channel, fn, None))
          for fn in ("read_l1", "read_l2a", "read_l2a_zoned", "read_l3",
                     "channel_disposition", "P2L3Adapter")))

# 行为不变：合成的 PDF 文本层在 px 空间（pt × 300/72），chain 委托与通道直调一致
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
        d = pdf_channel.read_text_direct(pdf, 1, 300)
        check("read_text_direct 返回同口径四键",
              set(d) == {"reads", "infos", "tables", "layouts"}, str(sorted(d)))
        check("read_text_direct 的 reads.pdf_text 与 read_text_layer 一致",
              d["reads"]["pdf_text"] == b)
        check("read_text_direct 的 infos 记录条数/来源",
              d["infos"]["pdf_text"]["n"] == len(b)
              and d["infos"]["pdf_text"]["src"] == "PDF 文本层", repr(d["infos"]))
        check("read_text_direct 的 tables/layouts 为空",
              d["tables"] == [] and d["layouts"] == [])
except Exception as e:                       # pragma: no cover
    check("合成 PDF 文本层冒烟", False, repr(e))

# ---- 8) read_page 行为不变：种子读数保留、读数结果返回、reads_raw 落盘、A9 可关 ----
_orig = (render_channel.read_l2a_zoned, render_channel.read_l3, os.environ.get("P2_A9"))
try:
    _toks_l1 = [{"text": "310", "bbox": [1, 1, 9, 9], "page": 1, "engine": "paddle_l1"}]
    _seed = {"p2_vector": [{"text": "Ø6", "bbox": [2, 2, 8, 8], "page": 1, "engine": "x"}],
             "pdf_text": [{"text": "技术要求", "bbox": [3, 3, 7, 7], "page": 1,
                           "engine": "pdf_text"}]}
    _l2t = [{"text": "L2-%d" % i, "bbox": [0, 0, 5, 5], "page": 1, "engine": "hunyuan_l2"}
            for i in range(10)]                 # ≥10 条：不走整页 ocr 回落（会碰 GPU）
    render_channel.read_l2a_zoned = lambda png, page, w, h, l1_tokens=None: (
        _l2t,
        {"engine": "hunyuan_l2", "zone_text": 0, "resplit": 0, "zone_fail": [],
         "finish": "stop", "sec": 0.0})
    render_channel.read_l3 = lambda png, page, art_dir: (
        [{"text": "表", "bbox": [0, 0, 1, 1], "page": page, "engine": "teleocr_l3"}],
        {"finish": "stop", "abstain_zones": [], "tables": {"zones": 0, "usable": 0}},
        [{"zone": "notes", "rows": [], "usable": False}],
        [{"zone": "title", "label": "text"}])
    os.environ["P2_A9"] = "0"
    with tempfile.TemporaryDirectory() as td:
        res = render_channel.read_page("unused.png", 1, 3508, 2480, td,
                                       l1_tokens=_toks_l1, reads=_seed, infos={})
        check("read_page 返回四键", set(res) == {"reads", "infos", "tables", "layouts"},
              str(sorted(res)))
        check("read_page 原地填充编排层喂入的 reads（种子不丢）",
              res["reads"] is _seed and "p2_vector" in _seed and "pdf_text" in _seed)
        check("read_page 读数落齐 L1/L2/L3",
              all(k in res["reads"] for k in ("paddle_l1", "hunyuan_l2", "teleocr_l3"))
              and res["infos"]["paddle_l1"].get("batch") is True,
              str(sorted(res["reads"])))
        check("read_page tables/layouts 原样带回",
              len(res["tables"]) == 1 and len(res["layouts"]) == 1)
        check("read_page 落盘 reads_raw（含喂入的种子读数）",
              os.path.exists(os.path.join(td, "reads_raw_p1.json"))
              and "p2_vector" in json.load(open(os.path.join(td, "reads_raw_p1.json"),
                                                encoding="utf-8"))["engines"])
        check("P2_A9=0 时不写 A9 留痕",
              not os.path.exists(os.path.join(td, "reads_a9_p1.json")))
finally:
    render_channel.read_l2a_zoned, render_channel.read_l3, _a9 = _orig
    if _a9 is None:
        os.environ.pop("P2_A9", None)
    else:
        os.environ["P2_A9"] = _a9


# ---- 9) chain.run_render 编排：② 补源 / ③ 文本层补充 / ③④ 交 read_page（不碰真实模型）----
_rr_orig = (render_channel.read_page, pdf_channel.read_text_layer,
            vector_curve.probe_outlined_pages, vector_curve.recover_vector_text)
try:
    _seen = {}


    def _fake_read_page(png, page, W, H, out_dir, l1_tokens=None, reads=None, infos=None):
        _seen.update(png=png, page=page, W=W, H=H, out_dir=out_dir,
                     l1_tokens=l1_tokens, reads=dict(reads or {}), infos=dict(infos or {}))
        return {"reads": reads or {}, "infos": infos or {}, "tables": [], "layouts": []}


    def _fake_text_layer(path, page, dpi=300):
        _seen["text_layer_calls"] = _seen.get("text_layer_calls", 0) + 1
        return [{"text": "技术要求", "bbox": [1, 2, 3, 4], "page": page, "engine": "pdf_text"}]

    _p2 = [{"text": "Ø6", "bbox": [5, 5, 15, 15], "page": 1, "engine": "p2_vector"}]
    render_channel.read_page = _fake_read_page
    pdf_channel.read_text_layer = _fake_text_layer
    vector_curve.probe_outlined_pages = lambda path: {"outlined": [1]}
    vector_curve.recover_vector_text = lambda path, page, eng, log=None: (
        _p2, {"boxes": 1, "unresolved": 0, "why": ""})

    with tempfile.TemporaryDirectory() as td:
        res = chain.run_render("fake.pdf", 1, "fake.png", 3508, 2480, td)
        check("run_render：② C2 补源进 reads（p2_vector）",
              _seen["reads"].get("p2_vector") == _p2, str(list(_seen["reads"])))
        check("run_render：③ TEXT_PARTIAL 文本层补充进 reads（pdf_text）",
              _seen["reads"].get("pdf_text", [{}])[0].get("text") == "技术要求")
        check("run_render：png/尺寸/输出目录原样交渲染通道",
              (_seen["png"], _seen["W"], _seen["H"], _seen["out_dir"])
              == ("fake.png", 3508, 2480, td))
        check("run_render：返回值与 read_page 同口径",
              set(res) == {"reads", "infos", "tables", "layouts"})
        check("run_render：非批量模式才取文本层补充", _seen.get("text_layer_calls") == 1)

        _seen.clear()
        _toks = [{"text": "310", "bbox": [0, 0, 1, 1], "page": 1, "engine": "paddle_l1"}]
        chain.run_render("fake.pdf", 1, "fake.png", 3508, 2480, td, l1_tokens=_toks)
        check("run_render：批量模式原样透传 l1_tokens",
              _seen.get("l1_tokens") == _toks)
        check("run_render：批量模式不重复取文本层", "text_layer_calls" not in _seen)

        _seen.clear()
        vector_curve.probe_outlined_pages = lambda path: {"outlined": []}
        chain.run_render("fake.pdf", 1, "fake.png", 3508, 2480, td)
        check("run_render：非矢量曲线页不塞 p2_vector", "p2_vector" not in _seen["reads"])
finally:
    (render_channel.read_page, pdf_channel.read_text_layer,
     vector_curve.probe_outlined_pages, vector_curve.recover_vector_text) = _rr_orig


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("CHANNEL ISOLATION TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
