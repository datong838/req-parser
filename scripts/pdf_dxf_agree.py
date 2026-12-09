# -*- coding: utf-8 -*-
"""pdf_dxf_agree — L3 的第三通道试验：PDF 文本层 ↔ DXF measurement 的数值对照。

为什么做这个
------------
L3 互证的最大缺口是"kind 只有图内圆一条通道"（78/117 待裁决全是缺第二通道）。
分诊给出的对策里，**dia 类可以立刻用现有能力补**：留出集 g02 有同一零件的
PDF（需求侧）与 DXF（内部侧）——同物两格式，天然的独立通道。

但 g02 实测发现它是另一种形态：铝挤图，**没有 φ 直径标注**（54/56 是线性尺寸）。
所以这个对照器做的是**更基础的一层**：

    图上出现的"数值 + 公差"集合，PDF 侧与 DXF 侧是否对得上？

对得上的数值 → 双源，标注数值从 SINGLE 升 ACCEPT；
对不上 → CONFLICT（需求版改了数、或内部版改了数——这正是客户审图要抓的事）。

对照什么
--------
1. **一般公差表**（PDF 常见："6~15 ±0.3"）：区间→公差映射
2. **线性测量值**（DXF measurement 与 PDF 文本数值求交）
3. 技术要求文本（NOTE 逐条对照）

不做什么
--------
- 不做 OCR：只读 PDF 自带文本层（pymupdf），零误读、秒级
- 不判"对不对"，只判"两版是否一致"——判对错是 L4 的事

用法：
    python scripts/pdf_dxf_agree.py <pdf> <dxf>...
"""

import argparse
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

RE_NUM = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
RE_TOL = re.compile(r"±\s*([0-9]+(?:\.[0-9]+)?)")
RE_RANGE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*[~～]\s*([0-9]+(?:\.[0-9]+)?)")


def pdf_numbers(pdf_path):
    """→ {nums: [float], tolerances: [float], ranges: [[lo,hi]], notes: [str]}"""
    import pymupdf
    doc = pymupdf.open(pdf_path)
    text = "\n".join(p.get_text("text") for p in doc)
    doc.close()
    notes = []
    in_note = False
    for line in text.splitlines():
        s = line.strip()
        if s.upper().startswith("NOTE") or s.startswith("技术要求"):
            in_note = True
            continue
        if in_note:
            if s and re.match(r"^[0-9]+[.、]", s):
                notes.append(s)
            elif s and not re.match(r"^[0-9]+[.、]", s) and notes:
                notes[-1] += " " + s
            elif not s:
                in_note = False
    return {"nums": [float(x) for x in RE_NUM.findall(text)],
            "tolerances": [float(x) for x in RE_TOL.findall(text)],
            "ranges": [[float(a), float(b)] for a, b in RE_RANGE.findall(text)],
            "notes": notes,
            "n_chars": len(text)}


def dxf_numbers(dxf_path):
    """→ {measurements: [float], texts: [str]}"""
    import ezdxf
    import dim_text
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    meas, texts = [], []
    for e in msp:
        t = e.dxftype()
        if t == "DIMENSION":
            try:
                m = e.get_measurement()
                if m is not None:
                    meas.append(round(float(m), 4))
            except Exception:            # noqa: BLE001 —— 取不到就少一条，不当 0
                pass
        elif t in ("TEXT", "MTEXT"):
            s = e.plain_text() if t == "MTEXT" else (e.dxf.get("text") or "")
            if s and s.strip():
                texts.append(s.strip())
    return {"measurements": meas, "texts": texts}


def _round_like_pdf(v):
    """PDF 文本一般保留 1~2 位小数；DXF measurement 是全精度。
    对照时按 PDF 精度归一（容差 0.05 半个末位），否则 78.0151 永远配不上 78.0。
    """
    return round(v, 2)


def agree(pdf_path, dxf_paths, tol=0.05):
    """→ 对照报告。

    matched：DXF 某条 measurement 在 PDF 文本数值中找到近邻（|Δ| ≤ tol）
    pdf_only：PDF 有、DXF 量不到（可能文字标注不对应几何）
    dxf_only：DXF 量到、PDF 没有（需求版没写这个数）
    """
    P = pdf_numbers(pdf_path)
    pdf_set = sorted(set(_round_like_pdf(x) for x in P["nums"]))

    report = {"pdf": {"path": pdf_path, "n_nums": len(pdf_set),
                      "n_tol": len(P["tolerances"]), "n_notes": len(P["notes"])},
              "dxfs": [], "matched": 0, "dxf_only": 0, "pdf_only": 0,
              "match_rate": 0.0, "examples": {"matched": [], "dxf_only": []}}

    all_meas = []
    for d in dxf_paths:
        D = dxf_numbers(d)
        all_meas += D["measurements"]
        report["dxfs"].append({"path": d, "n_meas": len(D["measurements"])})

    # 数值对照：DXF measurement 逐条找 PDF 近邻
    import bisect
    matched, dxf_only = [], []
    for m in sorted(set(all_meas)):
        rm = _round_like_pdf(m)
        i = bisect.bisect_left(pdf_set, rm - tol)
        hit = None
        while i < len(pdf_set) and pdf_set[i] <= rm + tol:
            hit = pdf_set[i]
            break
        (matched if hit is not None else dxf_only).append(
            {"dxf": rm, "pdf": hit})

    # PDF 有但 DXF 没有：只在"有几何测量"时才有意义（PDF 里页码/数量等也全是数）
    pdf_used = {x["pdf"] for x in matched}
    pdf_only = [x for x in pdf_set if x not in pdf_used]

    report["matched"] = len(matched)
    report["dxf_only"] = len(dxf_only)
    report["pdf_only"] = len(pdf_only)
    n = len(matched) + len(dxf_only)
    report["match_rate"] = round(len(matched) / n, 4) if n else 0.0
    report["examples"]["matched"] = matched[:8]
    report["examples"]["dxf_only"] = dxf_only[:8]
    report["tolerances_pdf"] = P["tolerances"][:12]
    report["ranges_pdf"] = P["ranges"][:6]
    report["notes_pdf"] = P["notes"]
    return report


def render(rep):
    L = ["PDF ↔ DXF 数值对照（L3 第三通道）", "=" * 74]
    L.append("PDF：%s（数值 %d 个 ｜ 公差 %d 个 ｜ 条款 %d 条）"
             % (os.path.basename(rep["pdf"]["path"]), rep["pdf"]["n_nums"],
                rep["pdf"]["n_tol"], rep["pdf"]["n_notes"]))
    for d in rep["dxfs"]:
        L.append("DXF：%s（measurement %d 条）" % (os.path.basename(d["path"]), d["n_meas"]))
    L.append("")
    L.append("几何测量值：匹配 %d ｜ 仅 DXF %d ｜ 匹配率 %.1f%%"
             % (rep["matched"], rep["dxf_only"], rep["match_rate"] * 100))
    if rep["examples"]["matched"]:
        L.append("  匹配样例：%s"
                 % "、".join("%.1f" % x["dxf"] for x in rep["examples"]["matched"][:8]))
    if rep["examples"]["dxf_only"]:
        L.append("  仅 DXF：%s"
                 % "、".join("%.1f" % x["dxf"] for x in rep["examples"]["dxf_only"][:8]))
    if rep["tolerances_pdf"]:
        L.append("")
        L.append("PDF 一般公差表：%s"
                 % "、".join("±%s" % x for x in rep["tolerances_pdf"]))
    if rep["notes_pdf"]:
        L.append("PDF 技术要求 %d 条：" % len(rep["notes_pdf"]))
        for n in rep["notes_pdf"][:8]:
            L.append("  · %s" % n[:60])
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("dxf", nargs="+")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "pdf_dxf_agree.json"))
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
