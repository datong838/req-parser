# -*- coding: utf-8 -*-
"""扫描件数值对照测试（scripts/scan_agree.py）。

守三件事：
- 匹配语义：双源一致的值可升 ACCEPT（组5 实测 443.8/855 精确匹配）
- 版本差异不许当失败：两侧独有值是"需求版 vs 内部版"的真实差异，要报客户
- 容差分档：小值绝对 0.05、大值相对 0.1%
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import scan_agree as sa  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. 容差分档 ============
check("小值：0.4 与 0.41 匹配（|Δ|=0.01 ≤ 0.05）", sa._match(0.4, 0.41))
check("小值：0.4 与 0.6 不匹配（|Δ|=0.2 > 0.05）", not sa._match(0.4, 0.6))
check("大值：855.0 与 855.5 匹配（相对 0.06% ≤ 0.1%）", sa._match(855.0, 855.5))
check("大值：855 与 900 不匹配（相对 5.3%）", not sa._match(855, 900))
check("大值：443.8 与 443.9 匹配", sa._match(443.8, 443.9))

# ============ 2. agree 语义（合成数据） ============
ocr = [{"value": 443.8, "tol": "±0.2", "score": 1.0, "box": None, "page": 1},
       {"value": 855.0, "tol": "±0.5", "score": 0.99, "box": None, "page": 1},
       {"value": 17.7, "tol": "±0.1", "score": 0.9, "box": None, "page": 1},
       {"value": 175.7, "tol": "±0.3", "score": 0.99, "box": None, "page": 1}]
dxf = [{"value": 443.8, "file": "a.dxf", "handle": "1", "text": None},
       {"value": 855.0, "file": "a.dxf", "handle": "2", "text": "<>"},
       {"value": 2.44, "file": "b.dxf", "handle": "3", "text": None}]
rep = sa.agree(ocr, dxf)
check("合成：双源一致 2（443.8、855）", rep["n_matched"] == 2, rep)
check("合成：一致值带两侧来源（dxf_file + ocr_tol）",
      all("dxf_file" in m and "ocr_tol" in m for m in rep["matched"]))
check("合成：OCR 独有 2（17.7、175.7 → 版本差异）", rep["n_ocr_only"] == 2,
      rep["ocr_only_vals"])
check("合成：DXF 独有 1（2.44）", rep["n_dxf_only"] == 1, rep["dxf_only_vals"])
check("合成：匹配率 2/4 = 0.5", abs(rep["match_rate"] - 0.5) < 1e-9, rep["match_rate"])

# ============ 3. 真实组5（用已生成的 scan_route.json） ============
SJ = os.path.join(ROOT, "out", "scan_route.json")
D1 = os.path.join(ROOT, "tests", "validate", "dxf", "g05", "internal", "01.dxf")
D2 = os.path.join(ROOT, "tests", "validate", "dxf", "g05", "internal", "02.dxf")
if os.path.exists(SJ) and os.path.exists(D1):
    ocr_dims = sa.ocr_dim_values(SJ)
    dxf_dims = sa.dxf_dim_values([D1, D2])
    rep5 = sa.agree(ocr_dims, dxf_dims)
    check("真实组5：OCR 尺寸 > 25（实测 33）", len(ocr_dims) > 25, len(ocr_dims))
    check("真实组5：大尺寸 443.8 与 855 双源精确一致（零件同一的证据）",
          any(abs(m["value"] - 443.8) < 0.01 for m in rep5["matched"])
          and any(abs(m["value"] - 855.0) < 0.01 for m in rep5["matched"]),
          [m["value"] for m in rep5["matched"]])
    check("真实组5：两侧独有值大量存在（版本差异，不是解析失败）",
          rep5["n_ocr_only"] > 10 and rep5["n_dxf_only"] > 10,
          (rep5["n_ocr_only"], rep5["n_dxf_only"]))
else:
    print("  ⚠ 跳过真实组5（先跑 scan_route）")

print("SCAN_AGREE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
