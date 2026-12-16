# -*- coding: utf-8 -*-
"""test_routing_isolation.py — 分流职责隔离（2026-12-16 收敛契约）。

契约：
  1. `l0_router` 是唯一路由源：纯分流模块，顶层只依赖两个纯探针
     （`l0_textlayer` / `l0_vector`），不 import 任何读数/渲染/VLM/互证/仲裁模块，
     调用 route 也不懒加载它们、不写产物；
  2. 入口拦截 `m1b.admit` 不再自己判扩展名→route / 直接调文本层探针，
     而是消费 `l0_router.route()` 的结论（DXF 文字转曲线 A013 在入口也生效）；
  3. 干活模块（OCR/VLM/矢量直读/渲染/互证/L4）不 import `l0_router`，不决定路由；
  4. `run_per_demand` / `build_semantic_units` 的 DWG/DXF 路径同样走 l0_router。
"""
import ast
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

import l0_router  # noqa: E402
import m1b        # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ---- 1) 路由模块只依赖纯探针，不加载干活模块 ----
WORKERS = ("ocr_l1", "dxf_channel", "pdf_channel", "vlm_parse", "crosscheck",
           "l4_arbitrate", "engines", "gpu_lease")
check("导入路由/入口不加载任何干活模块",
      all(m not in sys.modules for m in WORKERS),
      str([m for m in WORKERS if m in sys.modules]))

tree = ast.parse(open(os.path.join(SRC, "l0_router.py"), encoding="utf-8").read())
top_imports = set()
for n in ast.walk(tree):
    if isinstance(n, ast.Import):
        top_imports.update(a.name.split(".")[0] for a in n.names)
    elif isinstance(n, ast.ImportFrom) and n.module:
        top_imports.add(n.module.split(".")[0])
bad = top_imports & set(WORKERS)
check("l0_router 不 import 干活模块", not bad, str(sorted(bad)))
check("l0_router 只依赖纯探针/标准库",
      top_imports <= {"os", "sys", "l0_textlayer", "l0_vector"}, str(sorted(top_imports)))

# 调用 route 仍不加载干活模块
tmp = tempfile.mkdtemp()
dxf = os.path.join(tmp, "a.dxf")
open(dxf, "w").write("0\nSECTION\n")
r = l0_router.route(dxf)
check("route(DXF) 正常返回且不加载干活模块",
      r["route"] == "L0_VECTOR" and all(m not in sys.modules for m in WORKERS),
      "%s %s" % (r["route"], [m for m in WORKERS if m in sys.modules]))

png = os.path.join(tmp, "c.png")
open(png, "wb").write(b"\x89PNG fake")
check("route(PNG) → L0_IMAGE", l0_router.route(png)["route"] == "L0_IMAGE")

# ---- 2) m1b 消费 l0_router 结论（单一源），不再自带映射 ----
orig_route = l0_router.route
try:
    l0_router.route = lambda *a, **k: {
        "route": "L0_RENDER",
        "meta": {"cls": "RENDER_ONLY", "cls_why": "矢量通道无文字：600 实体 / 0 文字",
                 "vector": {"outlined": True, "entities": 600, "texts": 0}},
        "primary": "A013_VECTOR_TEXT_OUTLINED",
        "detail": "outlined → L0_RENDER"}
    it = m1b.admit(dxf)
finally:
    l0_router.route = orig_route
check("m1b 对 DXF 也吃 l0_router 结论（A013 → L0_RENDER）",
      it["route"] == "L0_RENDER" and it["cls"] == "RENDER_ONLY", str(it["route"]))

# 真路由下：普通 DXF 仍 L0_VECTOR；损坏 PDF 仍 REJECT + L0_UNKNOWN
real = m1b.admit(dxf)
check("m1b 真路由：普通 DXF → L0_VECTOR / cls None",
      real["route"] == "L0_VECTOR" and real["cls"] is None,
      "%s/%s" % (real["route"], real["cls"]))
badp = os.path.join(tmp, "bad.pdf")
open(badp, "wb").write(b"%PDF-1.4\n not really a pdf")
br = m1b.admit(badp)
check("m1b 真路由：损坏 PDF → L0_UNKNOWN + REJECT",
      br["route"] == "L0_UNKNOWN" and br["admission"] == m1b.ADMIT_REJECT,
      "%s/%s" % (br["route"], br["admission"]))

def _imported_mods(path):
    """AST 取真实 import 的模块名（注释/文档里提到模块名不算依赖）。"""
    t = ast.parse(open(path, encoding="utf-8").read())
    mods = set()
    for n in ast.walk(t):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split(".")[0])
    return mods


# m1b 源码不得再有扩展名→route 映射 / 直调文本层探针
msrc = open(os.path.join(SRC, "m1b.py"), encoding="utf-8").read()
_mm = _imported_mods(os.path.join(SRC, "m1b.py"))
check("m1b 不再 import l0_textlayer", "l0_textlayer" not in _mm, str(sorted(_mm)))
check("m1b import l0_router", "l0_router" in _mm, str(sorted(_mm)))
check("m1b 不再自带扩展名→route 映射表",
      '"dxf": "L0_VECTOR"' not in msrc and '"L0_DWG_CONVERT"' not in msrc)
check("m1b 调 l0_router.route", "l0_router.route(path)" in msrc)

# ---- 3) 干活模块不 import 路由/文本层判据 ----
for fn in ("ocr_l1.py", "dxf_channel.py", "pdf_channel.py", "vlm_parse.py",
           "crosscheck.py", "l4_arbitrate.py", "engines.py", "gpu_lease.py",
           "tolerance_probe.py", "semantic_rules.py"):
    p = os.path.join(SRC, fn)
    if not os.path.exists(p):
        continue
    _wm = _imported_mods(p)
    check("干活模块不决定路由: %s" % fn,
          "l0_router" not in _wm and "l0_textlayer" not in _wm, str(sorted(_wm)))

# ---- 4) 其它入口也走唯一路由源 ----
for fn, needle, badneedle in (
        ("run_per_demand.py", "l0_router.route(dxf)", "outlined = len(toks) == 0"),
        ("build_semantic_units.py", "l0_router.route(c[\"src\"])", "else:/n            route, cls = \"L0_VECTOR\"")):
    s = open(os.path.join(ROOT, "scripts", fn), encoding="utf-8").read()
    check("%s 走 l0_router" % fn, needle in s and badneedle not in s,
          "needle=%s bad=%s" % (needle in s, badneedle in s))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("ROUTING ISO TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
