# -*- coding: utf-8 -*-
"""扫描件链路测试（scripts/scan_route.py）。

守三件事：
- token 分型正确（dim_with_tol 抽出数值与公差，走 tol_compare）
- 低置信标 needs_review（OCR 有误读，实测 0.83 的也存在）
- rec_boxes 是 numpy ndarray（第一版按 list 处理 → 0 token 假绿，smoke 却 166 条）
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import scan_route as sr  # noqa: E402
import tol_compare as tc  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. token 分型（纯函数，不需要 OCR） ============
toks = sr.classify_tokens([
    {"text": "413.6 ±0.3", "score": 0.96},
    {"text": "371", "score": 1.0},
    {"text": "昆山誉球模塑有限公司", "score": 0.96},
    {"text": "2025-11-14", "score": 0.925},
    {"text": "FM-RD-049", "score": 0.976},
    {"text": "零件图", "score": 1.0},
    {"text": "16.2 ±0.1", "score": 0.85},
])
d = {t["text"]: t for t in toks}
t1 = d["413.6 ±0.3"]
check("『413.6 ±0.3』→ dim_with_tol，value=413.6",
      t1["type"] == "dim_with_tol" and t1["value"] == 413.6, t1)
check("公差走 tol_compare：±0.3 解析为 symmetric",
      t1["tol_str"] == "±0.3" and "±0.3" in str(t1["tol"]), t1.get("tol"))
check("『371』→ dim（纯数值）", d["371"]["type"] == "dim")
check("公司名 → company", d["昆山誉球模塑有限公司"]["type"] == "company")
check("日期 → date", d["2025-11-14"]["type"] == "date")
check("图号 → drawing_no", d["FM-RD-049"]["type"] == "drawing_no")
check("普通文本 → text", d["零件图"]["type"] == "text")
check("score=0.85 < 0.90 → needs_review", d["16.2 ±0.1"]["needs_review"] is True)
check("score=0.96 ≥ 0.90 → 不复核", d["413.6 ±0.3"]["needs_review"] is False)

# tol_compare 语义对齐（±0.3 与 ±0.3 判等）
check("tol 语义：±0.3 与 ±0.3 通过 tol_eq 判等",
      tc.tol_eq(tc.parse("±0.3"), tc.parse("±0.3")))

# ============ 2. 真实扫描件（组5 H67A，跑一次约 1-2 分钟） ============
import glob  # noqa: E402
g5 = os.path.join("D:", os.sep, "work", "projects", "工程实例",
                  "测试例子批次2", "需求客户图纸", "5 H67A")
pdfs = glob.glob(os.path.join(g5, "*.pdf"))
if pdfs and os.environ.get("SCAN_ROUTE_E2E") == "1":
    rep = sr.route(pdfs[0])
    check("真实组5：token 总数 > 100（smoke 实测 166）",
          rep["n_tokens"] > 100, rep["n_tokens"])
    check("真实组5：带公差尺寸 ≥ 20（实测 25）",
          rep["n_dims_with_tol"] >= 20, rep["n_dims_with_tol"])
    check("真实组5：低置信 token 被标 needs_review（实测 19）",
          rep["n_needs_review"] > 0, rep["n_needs_review"])
    check("真实组5：OCR token 全带 box（扫描件有位置才能进 L3 投票）",
          all(t.get("box") for p in rep["pages_detail"]
              for t in p.get("tokens", []) if t.get("type") == "dim_with_tol"))
else:
    print("  ⚠ 跳过真实扫描 E2E（设 SCAN_ROUTE_E2E=1 跑，约 2 分钟）")

print("SCAN_ROUTE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
