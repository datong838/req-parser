# -*- coding: utf-8 -*-
"""scan_route — 扫描件 PDF → 渲染 → L1 OCR → 尺寸 token（"看清"链路的端到端验证）。

为什么单独一个脚本
------------------
留出集 10 组 PDF 里有 3 组（5/6/7 H 系）是**纯扫描件**：整页一张图片，
零字符零矢量。此前"数值第三通道""规格互证"对它们都不适用——
但 OCR 链路（L1）是通的（2026-11-26 实测：166 条识别，含带公差尺寸）。

这个脚本把链路固化：PDF → 300dpi PNG → Paddle → 带 bbox 的 token，
并对**每个 token 标注证据等级**：
- 数值+公差 token（如 "413.6 ±0.3"）：抽取数值与公差，走 tol_compare
- 标题栏类 token（公司/图号/日期）：供后续标题栏重建
- 其余：原文保留

注意边界（如实声明）：
- OCR 有误读（实测置信 0.83~0.99，低于 0.9 的要复核）
- 这**不等于**解析完成：token 没有挂到几何（扫描件无 CAD 实体），
  kind/dia 的证据学语义与 DXF 通道不同——OCR token 是"看到了字"，
  不是"量到了几何"。它进 L3 时算独立一票（文本票），不算几何票。

用法：
    python scripts/scan_route.py <pdf>...           # 渲染+OCR+抽取
    python scripts/scan_route.py --pdf-dir <目录>   # 批量
"""

import argparse
import glob
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import tol_compare as tc  # noqa: E402
from evidence import jsonable as _jsonable  # noqa: E402  Tol→可序列化

# 数值±公差（OCR 常见形态："413.6 ±0.3"、"371 ±0.3"）
RE_DIM_TOL = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*[±]\s*([0-9]+(?:\.[0-9]+)?)\s*$")
RE_DIM = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*$")

CONF_REVIEW = 0.90          # 低于此的 token 标 needs_review


def render_pdf(pdf_path, dpi=300, outdir=None):
    """→ [{page, png, w, h}]。整页渲染（扫描件的页面就是一张大图）。"""
    import pymupdf
    outdir = outdir or os.path.join(ROOT, "out", "scan_render")
    os.makedirs(outdir, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    base = os.path.splitext(os.path.basename(pdf_path))[0]
    outs = []
    for i, page in enumerate(doc, 1):
        png = os.path.join(outdir, "%s_p%d.png" % (base, i))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72.0, dpi / 72.0))
        pix.save(png)
        outs.append({"page": i, "png": png, "w": pix.width, "h": pix.height})
    doc.close()
    return outs


def ocr_tokens(png_path, lang="en"):
    """Paddle OCR → [{text, score, box}]（box = x0,y0,x1,y1 像素坐标）。"""
    from paddleocr import PaddleOCR
    ocr = PaddleOCR(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        lang=lang,
        enable_mkldnn=False,  # paddle 3.3.1 oneDNN bug 的绕法（smoke 实测）
    )
    res = ocr.predict(png_path)
    out = []
    for r in res:
        # rec_boxes 是 numpy ndarray（166,4,2）：4 个角点各 (x,y)。
        # 第一版按"每项是 list"处理，ndarray 的角点取出来还是数组，
        # 转换抛异常被上层吞掉 → 0 token（smoke 能识别 166 条，这里却报 0——
        # 就是这个类型差）。逐元素 float() 转成普通 list。
        import numpy as _np
        boxes = r.get("rec_boxes")
        if boxes is None:
            boxes = r.get("dt_polys") or []
        for t, sc, box in zip(r["rec_texts"], r["rec_scores"], boxes):
            try:
                bx = [_np.asarray(box, dtype=float).ravel()] if False else None
                b = _np.asarray(box, dtype=float)
                if b.ndim == 2 and b.shape[0] >= 3:
                    # 角点框：左上与右下
                    xy = [float(b[0][0]), float(b[0][1]),
                          float(b[2][0]), float(b[2][1])]
                elif b.ndim == 1 and b.size >= 4:
                    xy = [float(b[0]), float(b[1]),
                          float(b[2]), float(b[3])]
                else:
                    xy = None
            except Exception:            # noqa: BLE001 —— 单条框坏了不拖垮整页
                xy = None
            out.append({"text": t, "score": round(float(sc), 3),
                        "box": [round(v, 0) for v in xy] if xy else None})
    return out


def classify_tokens(tokens):
    """给 token 分型并抽取结构。→ [token]（增 type/value/tol/needs_review）。"""
    out = []
    for t in tokens:
        r = dict(t)
        txt = (t.get("text") or "").strip()
        m = RE_DIM_TOL.match(txt)
        if m:
            r["type"] = "dim_with_tol"
            r["value"] = float(m.group(1))
            r["tol"] = _jsonable(tc.parse("±%s" % m.group(2)))
            r["tol_str"] = "±%s" % m.group(2)
        elif RE_DIM.match(txt) and len(txt) <= 8:
            r["type"] = "dim"
            r["value"] = float(txt)
        elif any(k in txt for k in ("公司", "有限公司")):
            r["type"] = "company"
        elif re.search(r"(19|20)\d{2}[.\-\s]*\d{1,2}", txt):
            r["type"] = "date"
        elif re.search(r"[A-Z]{1,6}[-]?\d{3,}", txt):
            r["type"] = "drawing_no"
        else:
            r["type"] = "text"
        r["needs_review"] = t.get("score", 0) < CONF_REVIEW
        out.append(r)
    return out


def route(pdf_path, dpi=300):
    """整链路：PDF → 渲染 → OCR → 分型。→ report dict。"""
    pages = render_pdf(pdf_path, dpi=dpi)
    all_tokens = []
    for pg in pages:
        try:
            toks = ocr_tokens(pg["png"])
        except Exception as ex:        # noqa: BLE001 —— OCR 失败要记，不能装跑过
            all_tokens.append({"page": pg["page"], "error": "%s: %s"
                               % (type(ex).__name__, ex), "tokens": []})
            continue
        cls = classify_tokens(toks)
        for c in cls:
            c["page"] = pg["page"]
        all_tokens.append({"page": pg["page"], "n": len(cls), "tokens": cls})

    n_tok = sum(p.get("n", 0) for p in all_tokens)
    dims = [t for p in all_tokens for t in p.get("tokens", [])
            if t.get("type") == "dim_with_tol"]
    n_review = sum(1 for p in all_tokens for t in p.get("tokens", [])
                   if t.get("needs_review"))
    return {"pdf": os.path.relpath(pdf_path, ROOT) if os.path.isabs(pdf_path) else pdf_path,
            "pages": [{"page": p["page"], "png": os.path.basename(p["png"]),
                       "n": p.get("n", 0)} for p in pages],
            "pages_detail": all_tokens,
            "n_tokens": n_tok, "n_dims_with_tol": len(dims),
            "n_needs_review": n_review,
            "dims": [{"value": d["value"], "tol": str(d["tol"]),
                      "score": d["score"], "page": d["page"]} for d in dims[:12]]}


def render(rep):
    L = ["扫描件链路：PDF → 300dpi → L1 OCR → token", "=" * 72]
    L.append("PDF：%s（%d 页）" % (os.path.basename(rep["pdf"]), len(rep["pages"])))
    det = {d["page"]: d for d in rep.get("pages_detail") or []}
    for p in rep["pages"]:
        d = det.get(p["page"]) or {}
        n = d.get("n", p.get("n", 0))
        err = ("  ⚠ %s" % d["error"][:40]) if d.get("error") else ""
        L.append("  页%d %s → %d token%s" % (p["page"], p["png"], n, err))
    L.append("token 总数 %d ｜ 带公差尺寸 %d ｜ 待复核 %d（score<%.2f）"
             % (rep["n_tokens"], rep["n_dims_with_tol"],
                rep["n_needs_review"], CONF_REVIEW))
    if rep["dims"]:
        L.append("尺寸+公差（前 8）：")
        for d in rep["dims"][:8]:
            mark = "⚠" if d["score"] < CONF_REVIEW else "·"
            L.append("  %s %g %s（score=%.2f 页%d）"
                     % (mark, d["value"], d["tol"], d["score"], d["page"]))
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdfs", nargs="*", default=None)
    ap.add_argument("--pdf-dir", default=None, help="目录批量（*.pdf）")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "scan_route.json"))
    args = ap.parse_args()

    pdfs = list(args.pdfs)
    if args.pdf_dir:
        pdfs += sorted(glob.glob(os.path.join(args.pdf_dir, "*.pdf")))
    if not pdfs:
        print("用法：scan_route.py <pdf>... 或 --pdf-dir <目录>")
        return 2

    reps = []
    for p in pdfs:
        rep = route(p)
        reps.append(rep)
        print(render(rep))
        print()

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump({"schema": "ScanRoute/1", "reports": reps}, f,
                  ensure_ascii=False, indent=1)
    print("报告：%s" % os.path.relpath(args.json, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
