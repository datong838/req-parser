# -*- coding: utf-8 -*-
"""规格级互证测试（scripts/spec_agree.py + lexicon 材料正则）。

守三件事：
- 票型语义：材料/公差表的 ACCEPT、CONFLICT、SINGLE、NO_EVIDENCE 都叫得出
- 材料正则不抓噪声（M50/M20 是图号与螺纹，不是材料）
- settings.lexicon 的合并不丢新键（第一版就丢了 material_prefixes）
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import spec_agree as sa  # noqa: E402
from lexicon import RE_MAT  # noqa: E402
import settings  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. 材料正则不抓噪声 ============
for t, want in [("AL6063-T6", ["AL6063-T6"]), ("SUS304", ["SUS304"]),
                ("Q235B", ["Q235B"]), ("HT150", ["HT150"]), ("45", ["45"])]:
    check("材料正则：%s 抓到" % t, RE_MAT.findall(t) == want, RE_MAT.findall(t))
for t in ["M50", "M20", "DP36111A00939", "RANGE", "NOTE", "No", "1", "12",
          "ST279", "F-KRD8341", "KRD8341",
          "45-60", "30-45", "0.45", "45.5"]:  # 区间两端的45/小数45都不是材料
    check("材料正则：%s 不抓（图号/螺纹/色板号/区间/小数不是材料）" % t,
          RE_MAT.findall(t) == [], RE_MAT.findall(t))
check("材料正则：AL 6063 带空格也抓（g04 实测形态：DXF 侧写 'AL 6063'）",
      RE_MAT.findall("AL 6063") == ["AL 6063"], RE_MAT.findall("AL 6063"))
check("材料正则：M50外管 不抓", RE_MAT.findall("M50外管") == [])

# ============ 2. settings 合并不丢新键 ============
lex = settings.lexicon()
check("lexicon：material_prefixes 键存在（合并不许只挑默认键）",
      isinstance(lex.get("material_prefixes"), list)
      and "AL" in lex["material_prefixes"], lex.get("material_prefixes"))

# ============ 3. 票型 ============
r = sa.vote_materials(["AL6063-T6"], ["AL6063-T6", "SUS304"])
check("材料两版有交集 → ACCEPT", r["verdict"] == "ACCEPT" and
      r["value"] == ["AL6063-T6"], r)
r = sa.vote_materials(["AL6063-T6"], ["Q235B"])
check("材料两版无交集 → CONFLICT（换料了，最重要的发现之一）",
      r["verdict"] == "CONFLICT", r)
r = sa.vote_materials(["AL6063-T6"], [])
check("材料 DXF 侧没读到 → SINGLE（不装查过）", r["verdict"] == "SINGLE", r)
r = sa.vote_materials([], [])
check("材料两侧都没读到 → NO_EVIDENCE", r["verdict"] == "NO_EVIDENCE", r)

r = sa.vote_tolerances([0.3, 0.5, 0.8], [0.3, 0.5, 0.6])
check("公差表有共同值 → ACCEPT，detail 给差集（PDF 独有 0.8 / DXF 独有 0.6）",
      r["verdict"] == "ACCEPT" and r["detail"]["pdf_only"] == [0.8]
      and r["detail"]["dxf_only"] == [0.6], r.get("detail"))
r = sa.vote_tolerances([0.3, 0.5], [0.1, 0.2])
check("公差表无共同值 → CONFLICT", r["verdict"] == "CONFLICT", r)
r = sa.vote_tolerances([], [0.3])
check("公差表只有一侧 → SINGLE", r["verdict"] == "SINGLE", r)
r = sa.vote_tolerances([0.3, 0.5], [0.3, 0.5])
check("公差表完全一致 → ACCEPT（差集为空）",
      r["verdict"] == "ACCEPT" and not r["detail"]["pdf_only"]
      and not r["detail"]["dxf_only"], r.get("detail"))

# ============ 4. 真实留出集（g02 M50） ============
PDF = r"D:\work\projects\工程实例\测试例子批次2\需求客户图纸\2 M50\36111A00939-0101A.PDF"
D1 = os.path.join(ROOT, "tests", "validate", "dxf", "g02", "internal", "01.dxf")
D2 = os.path.join(ROOT, "tests", "validate", "dxf", "g02", "internal", "02.dxf")
if os.path.exists(PDF) and os.path.exists(D1):
    rep = sa.agree(PDF, [D1, D2])
    check("真实 g02：material = ACCEPT（两版同为 AL6063-T6）",
          rep["fields"]["material"]["verdict"] == "ACCEPT",
          rep["fields"]["material"])
    check("真实 g02：general_tol = ACCEPT（共同公差 ≥5 个）",
          rep["fields"]["general_tol"]["verdict"] == "ACCEPT",
          rep["fields"]["general_tol"]["why"])
    check("真实 g02：材料抓取无噪声（不含 M50）",
          "M50" not in str(rep["fields"]["material"].get("value")), rep["fields"]["material"])
    PDF9 = r"D://work//projects//工程实例//测试例子批次2//需求客户图纸//9 761外管//26111A00262-0101.pdf"
    D9 = os.path.join(ROOT, "tests", "validate", "dxf", "g09", "internal", "01.dxf")
    if os.path.exists(PDF9) and os.path.exists(D9):
        rep9 = sa.agree(PDF9, [D9])
        # ST279 是色板编号：材料在 PDF 侧没有声明 → SINGLE（不假造 CONFLICT）
        check("真实 g09：ST279 不当材料 → material=SINGLE（PDF 侧无材料声明）",
              rep9["fields"]["material"]["verdict"] == "SINGLE",
              rep9["fields"]["material"])
        check("真实 g09：general_tol = ACCEPT",
              rep9["fields"]["general_tol"]["verdict"] == "ACCEPT",
              rep9["fields"]["general_tol"]["why"])
    # 组4：真 CONFLICT（PDF=AL6063-T5 带 T5 态，DXF 只写 AL6063 无态）——
    # 这是规格互证在留出集上抓到的第一例真实材料差异
    PDF4 = r"D://work//projects//工程实例//测试例子批次2//需求客户图纸//4 Blanc//13201-0176-A_页_1.pdf"
    D4a = os.path.join(ROOT, "tests", "validate", "dxf", "g04", "internal", "01.dxf")
    D4b = os.path.join(ROOT, "tests", "validate", "dxf", "g04", "internal", "02.dxf")
    if os.path.exists(PDF4):
        rep4 = sa.agree(PDF4, [D4a, D4b])
        check("真实 g04：material = CONFLICT（PDF T5 态 ｜ DXF 无态——真差异）",
              rep4["fields"]["material"]["verdict"] == "CONFLICT",
              rep4["fields"]["material"]["why"])
else:
    print("  ⚠ 跳过真实 g02 用例（文件不在本机）")

print("SPEC_AGREE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
