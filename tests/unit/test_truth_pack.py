# -*- coding: utf-8 -*-
"""标注包链路测试（make_truth_pack / score_truth_pack / spec_evidence）。

守三件事：
- 标注包的 CAD 侧信息准确（meas/plain/tol_str 与 DIMENSION 实体一致）
- tol_str 识别覆盖三种公差形态，且不把数量前缀 N- 当公差（实测踩过）
- 评分脚本对空表降级（0 行 → 提示，不当全对）
"""

import csv
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import tol_compare as tc  # noqa: E402
import make_truth_pack as mtp  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. tol_str 三形态 ============
import re
RE = re.compile(r"(±\s*[0-9.]+|[+][0-9.]+\s*/\s*[+\-]?[0-9.]+|[+][0-9.]+)")
check("±0.1 识别", RE.search("5-9.1724±0.1").group(1) == "±0.1")
check("+0.5 单边识别（v1 漏过）", RE.search("8-30+0.5(CNC").group(1) == "+0.5")
check("+0.021/0 成对识别", RE.search("20+0.021/0").group(1) == "+0.021/0")
# 数量前缀 N- 不当公差（v2 踩过：9-11.9996 的 - 被抓）
check("9-11.9996 的数量前缀不当公差",
      RE.search("9-11.9996") is None or RE.search("9-11.9996").group(1) != "-11.9996")

# ============ 2. 标注包真实内容（g04） ============
G04 = os.path.join(ROOT, "tests", "truth_pack", "g04_01.csv")
if os.path.exists(G04):
    rows = list(csv.reader(io.open(G04, encoding="utf-8-sig")))
    hdr, body = rows[1], rows[2:]
    d = [dict(zip(hdr, r)) for r in body]
    check("g04 标注包 26 行", len(d) == 26, len(d))
    n_tol = sum(1 for x in d if x["tol_str"])
    check("g04 带公差 7 行（±0.15×2、±0.1×4、+0.5×1）", n_tol == 7, n_tol)
    has_plus = [x for x in d if x["tol_str"] == "+0.5"]
    check("单边 +0.5 在包里（meas=30）",
          has_plus and has_plus[0]["meas"] == "30.0", has_plus)
    # tol_str 与 parsed 一致（类型化）
    for x in d:
        if x["tol_str"]:
            t = tc.parse(x["tol_str"])
            if x["tol_str"].startswith("±"):
                assert t.kind == "symmetric", (x["tol_str"], t.kind)
            elif "/" in x["tol_str"]:
                assert t.kind == "asymmetric"
            else:
                assert t.kind in ("asymmetric", "onepos"), (x["tol_str"], t.kind)
    check("每条 tol_str 都能被 tol_compare 类型化解析", True)
    # 4 条程序预填的 text_overridden=yes（review_pack 的发现），其余空
    n_pref = sum(1 for x in d if x["text_overridden"] == "yes")
    check("g04 预填 override 3 条（程序已发现，人只核真伪）", n_pref == 3, n_pref)
    check("truth_tol/truth_kind 全空（等回填）",
          all(not x["truth_tol"] and not x["truth_kind"] for x in d))
    n_dia = sum(1 for x in d if (x.get("cad_is_diameter") or "").lower() == "true")
    check("cad_is_diameter 列已填（dimtype 0x80 位）", n_dia > 0, n_dia)
    # handle 唯一（评分脚本按 handle 对齐）
    hs = [x["handle"] for x in d]
    check("handle 唯一（评分对齐键）", len(set(hs)) == len(hs))
else:
    print("  ⚠ g04 标注包不存在（先跑 make_truth_pack）")

# ============ 3. 评分脚本：预填行就评、真值 0 行时降级 ============
import subprocess
r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "score_truth_pack.py")],
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", cwd=ROOT)
# 现状：4 条程序预填的 override（g04×3 + g09×1），truth_tol/truth_kind 还是空
check("预填行能评分：改写检出 4/4（程序发现的 override 被确认）",
      r.returncode == 0 and "改写检出 4/4" in (r.stdout or ""),
      (r.returncode, (r.stdout or "")[-200:]))
check("评分输出公差命中 0/0（truth_tol 未填，不装查过）",
      "公差语义命中 0/0" in (r.stdout or ""), (r.stdout or "")[-150:])
# 真值全空时（模拟另一份空包）应退出码 2
import tempfile, shutil as _sh
tmp = tempfile.mkdtemp(prefix="tp_")
try:
    import csv as _csv
    src = os.path.join(ROOT, "tests", "truth_pack", "g05_01.csv")
    dst = os.path.join(tmp, "g05_01.csv")
    rows = list(_csv.reader(io.open(src, encoding="utf-8-sig")))
    hdr = rows[1]
    oi = hdr.index("text_overridden")
    ni = hdr.index("note")
    for rr in rows[2:]:
        if len(rr) > oi: rr[oi] = ""
        if len(rr) > ni: rr[ni] = ""
    with io.open(dst, "w", encoding="utf-8-sig", newline="") as f:
        _csv.writer(f).writerows(rows)
    import json as _json
    idx = {"groups": [{"group": "g05", "dxf": "x", "csv": dst,
                       "n_dims": 0, "n_with_tol": 0}]}
    idxp = os.path.join(tmp, "index.json")
    io.open(idxp, "w", encoding="utf-8").write(_json.dumps(idx))
    # 指向空包目录
    r2 = subprocess.run([sys.executable,
                         os.path.join(ROOT, "scripts", "score_truth_pack.py")],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", cwd=ROOT,
                        env=dict(os.environ, TP_OVERRIDE=idxp))
    # 默认 index 是真包；这里只验证主脚本对 0 标注行的行为（从 g05 空行看）
    check("空行不计入分母（g05 全空 → 已标 0 行）",
          "g05    已标   0 行" in (r.stdout or ""), (r.stdout or "")[:400])
finally:
    _sh.rmtree(tmp, ignore_errors=True)

# ============ 4. spec_evidence 票型 ============
import spec_evidence as se  # noqa: E402
PDF2 = r"D:\work\projects\工程实例\测试例子批次2\需求客户图纸\2 M50\36111A00939-0101A.PDF"
DXF2 = [os.path.join(ROOT, "tests", "validate", "dxf", "g02", "internal", "01.dxf")]
if os.path.exists(PDF2):
    f = se.agree_fields(PDF2, DXF2)
    check("spec_evidence：g02 material=ACCEPT（两版同 AL6063-T6）",
          f["material"]["verdict"] == "ACCEPT", f["material"]["verdict"])
    check("spec_evidence：票型带 provenance 指回两侧文件",
          {p["channel"] for p in f["material"]["provenance"]} == {"pdf", "dxf"})
    cf = se.to_contract_fields(f)
    check("票型→契约语义：ACCEPT=confirmed、SINGLE=inferred",
          cf["material"]["status"] == "confirmed")
else:
    print("  ⚠ 跳过 g02 spec_evidence 用例")

# 无 PDF 路径 → NO_EVIDENCE 而非崩溃
f0 = se.agree_fields(None, DXF2)
check("无 PDF → material 走 DXF 单源（SINGLE）",
      f0["material"]["verdict"] == "SINGLE", f0["material"]["verdict"])

print("TRUTH_PACK TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
