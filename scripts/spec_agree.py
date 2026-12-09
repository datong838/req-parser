# -*- coding: utf-8 -*-
"""spec_agree — L3 第三通道：PDF 文本层 ↔ DXF 的「规格级」互证。

为什么是这个形态（实测结论，不是设计假设）
------------------------------------------
留出集 g02 是"打印件"形态的 PDF：图纸几何全部转成曲线（6944 条 line、无圆弧、
无尺寸数值），文字只有 98 个 word。**CAD 数值全在 DXF 侧，PDF 侧没有**。
所以"PDF 数值 ↔ DXF measurement"对照的 12.2% 匹配率全是巧合数字（0.1、1.2 这种）。

真正能对照的是**规格级内容**——两侧都有、且独立成文：

| 字段 | PDF 侧 | DXF 侧 |
|---|---|---|
| 材料牌号 | 料号表 "AL6063-T6 本色" | TEXT "AL6063-T6" |
| 一般公差表 | "±0.3 / ±0.8 / ..."（18 个） | "%%P0.3 / %%P0.5 ..."（12 个，%%P 是 ± 的编码） |
| 技术要求 | NOTE 9 条 | （本图 DXF 无，只有公差表标题） |

这层互证的价值：**需求版与内部版改没改规格**——这正是客户审图要抓的事。
数值对照抓"改了数"，规格对照抓"换了料/变了公差带"。

用法：
    python scripts/spec_agree.py <pdf> <dxf>...
"""

import argparse
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import evidence as ev  # noqa: E402

RE_TOL_PDF = re.compile(r"±\s*([0-9]+(?:\.[0-9]+)?)")
RE_TOL_DXF = re.compile(r"%%[Pp]\s*([0-9]+(?:\.[0-9]+)?)")
# 材料牌号：字母+数字+热处理态（AL6063-T6 / SUS304 / Q235B / 45 / HT150...）
# 材料正则**从 lexicon 编译点 import**，不在这里写第二份。
# 第一版在这里写死 [A-Z]{2,3} 前缀，词表改成白名单后这里还是旧的——
# 组9 的 ST279（色板编号）仍被当材料抓（改了配置不生效，等于没改）。
# 前缀白名单与编译点见 config/lexicon.json 的 material_prefixes 与 src/lexicon.py。
from lexicon import RE_MAT  # noqa: E402


def pdf_spec(pdf_path):
    import pymupdf
    doc = pymupdf.open(pdf_path)
    text = "\n".join(p.get_text("text") for p in doc)
    doc.close()
    return {"tols": [float(x) for x in RE_TOL_PDF.findall(text)],
            "mats": sorted(set(RE_MAT.findall(text))),
            "n_chars": len(text)}


def dxf_spec(dxf_path):
    import ezdxf
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    tols, mats = [], []
    for e in msp:
        t = e.dxftype()
        if t not in ("TEXT", "MTEXT"):
            continue
        s = e.plain_text() if t == "MTEXT" else (e.dxf.get("text") or "")
        # %%P 是 DXF 对 ± 的编码（%%p/%%P 同义）
        tols += [float(x) for x in RE_TOL_DXF.findall(s or "")]
        # 材料从明文拿；MTEXT 里可能是 unicode ±
        tols += [float(x) for x in RE_TOL_PDF.findall(s or "")]
        mats += RE_MAT.findall(s or "")
    return {"tols": sorted(set(tols)), "mats": sorted(set(mats))}


def vote_materials(pdf_mats, dxf_mats):
    """材料互证 → 票型。

    有交集 → ACCEPT（两版提到同一种料）；
    两侧都有但无交集 → CONFLICT（换料了——最重要的发现之一）；
    某侧为空 → NO_EVIDENCE（对照无从谈起，不装查过）。
    """
    votes = []
    if pdf_mats:
        votes.append(("pdf_text", pdf_mats, "pdf:料号表"))
    if dxf_mats:
        votes.append(("dxf_text", dxf_mats, "dxf:text"))
    if not votes:
        return {"verdict": "NO_EVIDENCE", "value": None,
                "why": "两侧都没读到材料牌号", "votes": []}
    if len(votes) == 1:
        return {"verdict": "SINGLE", "value": votes[0][1],
                "why": "只有 %s 一侧（单源）" % votes[0][0], "votes": votes}
    inter = set(pdf_mats) & set(dxf_mats)
    if inter:
        return {"verdict": "ACCEPT", "value": sorted(inter),
                "why": "两版共同出现：%s" % "、".join(sorted(inter)), "votes": votes}
    return {"verdict": "CONFLICT", "value": None,
            "why": "材料不一致：PDF=%s ｜ DXF=%s" % (pdf_mats, dxf_mats),
            "votes": votes}


def vote_tolerances(pdf_tols, dxf_tols):
    """公差表互证 → 票型。

    注意口径：PDF 18 个 vs DXF 12 个**不必然是冲突**（两版公差表行数可以不同），
    判"交集非空 → ACCEPT"；交集空但两侧非空才 CONFLICT。
    逐值比对放 detail，让看报告的人能数出差集。
    """
    ps, ds = set(pdf_tols), set(dxf_tols)
    if not ps and not ds:
        return {"verdict": "NO_EVIDENCE", "value": None, "why": "两侧都没有公差表"}
    if not ps or not ds:
        return {"verdict": "SINGLE", "value": sorted(ps or ds),
                "why": "只有 %s 侧有公差表" % ("PDF" if ps else "DXF")}
    inter = ps & ds
    detail = {"common": sorted(inter),
              "pdf_only": sorted(ps - ds), "dxf_only": sorted(ds - ps)}
    if inter:
        return {"verdict": "ACCEPT", "value": sorted(inter),
                "why": "共同公差值 %d 个（PDF %d ｜ DXF %d）"
                       % (len(inter), len(ps), len(ds)),
                "detail": detail}
    return {"verdict": "CONFLICT", "value": None,
            "why": "公差表无共同值（PDF=%s ｜ DXF=%s）" % (sorted(ps), sorted(ds)),
            "detail": detail}


def agree(pdf_path, dxf_paths):
    P = pdf_spec(pdf_path)
    rep = {"pdf": {"path": pdf_path, "n_tols": len(P["tols"]),
                   "mats": P["mats"], "n_chars": P["n_chars"]},
           "dxfs": [], "fields": {}}

    all_tols, all_mats = [], []
    for d in dxf_paths:
        D = dxf_spec(d)
        all_tols += D["tols"]
        all_mats += D["mats"]
        rep["dxfs"].append({"path": d, "tols": D["tols"], "mats": D["mats"]})

    rep["fields"]["material"] = vote_materials(P["mats"], sorted(set(all_mats)))
    rep["fields"]["general_tol"] = vote_tolerances(P["tols"], sorted(set(all_tols)))
    return rep


def render(rep):
    L = ["规格级互证（PDF 文本层 ↔ DXF）", "=" * 74]
    L.append("PDF：%s（公差 %d 个 ｜ 材料 %s ｜ 字符 %d）"
             % (os.path.basename(rep["pdf"]["path"]), rep["pdf"]["n_tols"],
                rep["pdf"]["mats"] or "—", rep["pdf"]["n_chars"]))
    for d in rep["dxfs"]:
        L.append("DXF：%s（公差 %d 个 ｜ 材料 %s）"
                 % (os.path.basename(d["path"]), len(d["tols"]), d["mats"] or "—"))
    L.append("")
    for k, v in rep["fields"].items():
        L.append("[%s] %-12s %s" % (v["verdict"], k, v["why"]))
        det = v.get("detail")
        if det:
            if det.get("pdf_only") or det.get("dxf_only"):
                L.append("    PDF 独有：%s" % (det["pdf_only"] or "—"))
                L.append("    DXF 独有：%s" % (det["dxf_only"] or "—"))
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("dxf", nargs="+")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "spec_agree.json"))
    args = ap.parse_args()

    rep = agree(args.pdf, args.dxf)
    print(render(rep))
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("\n报告：%s" % os.path.relpath(args.json, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
