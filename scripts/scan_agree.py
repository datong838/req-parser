# -*- coding: utf-8 -*-
"""scan_agree — 扫描件 OCR ↔ DXF measurement 的数值对照（L3 文本票）。

对照的性质（先说清，别误读结果）
--------------------------------
组5 实测发现：需求版 PDF（OCR 来源）与内部版 DXF 是**同零件的不同图**：
- 大尺寸精确一致（443.8、855.0 两值双源）→ 证明零件同一、比例同一
- 大量独有值（OCR 17.7/24.8/175.7...，DXF 2.4/5.2/7.0...）→ **版本差异**，
  不是误差：需求版标总长/装配尺寸，内部图标加工细节

所以本脚本的输出分两类，不许混：
- MATCHED   双源一致的值 → dia 字段升 ACCEPT（几何+文本两票）
- 版本差异  各自独有 → 如实报"仅需求版/仅内部版"，这是**客户审图要的发现**，
  不是解析失败

数值容差：DXF measurement 是原始几何（全精度），OCR 读的是显示文本
（作者可能取整）。±0.05 对小数位一致的情况；大尺寸允许 0.1% 相对差。

用法：
    python scripts/scan_agree.py --pdf-dir <需求PDF目录> --dxf <内部DXF>...
"""

import argparse
import glob
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

ABS_TOL = 0.05          # 小值绝对容差（文本取整一位小数内）
REL_TOL = 0.001         # 大值相对容差（0.1%）
BIG = 100.0             # 大于这个走相对容差


def ocr_dim_values(scan_json):
    """从 scan_route.json 抽尺寸值。→ [(value, tol_str, score, box, page)]"""
    with io.open(scan_json, encoding="utf-8") as f:
        d = json.load(f)
    out = []
    for rep in d.get("reports") or []:
        for p in rep.get("pages_detail") or []:
            for t in p.get("tokens") or []:
                if t.get("type") in ("dim_with_tol", "dim") and t.get("value") is not None:
                    out.append({"value": float(t["value"]),
                                "tol": t.get("tol_str") or "",
                                "score": t.get("score", 0),
                                "box": t.get("box"), "page": p.get("page")})
    return out


def dxf_dim_values(dxf_paths):
    import ezdxf
    out = []
    for path in dxf_paths:
        doc = ezdxf.readfile(path)
        for e in doc.modelspace():
            if e.dxftype() != "DIMENSION":
                continue
            try:
                m = e.get_measurement()
            except Exception:            # noqa: BLE001 —— 取不到就少一票
                continue
            if m is None:
                continue
            raw = e.dxf.get("text", None)
            out.append({"value": round(float(m), 4),
                        "file": os.path.basename(path),
                        "handle": e.dxf.handle,
                        "text": raw})
    return out


def _match(a, b):
    if abs(a - b) <= ABS_TOL:
        return True
    if max(abs(a), abs(b)) >= BIG and abs(a - b) <= REL_TOL * max(abs(a), abs(b)):
        return True
    return False


def agree(ocr_dims, dxf_dims):
    """数值对照。MATCHED 双源；两侧独有的按值聚合（版本差异，报给客户）。"""
    matched = []
    used_dxf = set()
    for o in ocr_dims:
        best = None
        for i, d in enumerate(dxf_dims):
            if i in used_dxf:
                continue
            if _match(o["value"], d["value"]):
                best = (i, d)
                break
        if best:
            used_dxf.add(best[0])
            matched.append({"value": o["value"],
                            "ocr_tol": o["tol"], "ocr_score": o["score"],
                            "dxf_file": best[1]["file"],
                            "dxf_text": best[1]["text"]})
    ocr_only = [o for o in ocr_dims
                if not any(_match(o["value"], m["value"]) for m in matched)]
    dxf_only = [d for i, d in enumerate(dxf_dims) if i not in used_dxf]
    # 去重汇总
    def _dedup(items):
        seen, out = set(), []
        for x in items:
            v = round(float(x["value"]), 2)
            if v in seen:
                continue
            seen.add(v)
            out.append(v)
        return sorted(out)

    n_o, n_d = len(ocr_dims), len(dxf_dims)
    return {"n_ocr": n_o, "n_dxf": n_d,
            "matched": matched, "n_matched": len(matched),
            "match_rate": round(len(matched) / n_o, 4) if n_o else 0.0,
            "ocr_only_vals": _dedup(ocr_only),
            "dxf_only_vals": _dedup(dxf_only),
            "n_ocr_only": len(_dedup(ocr_only)),
            "n_dxf_only": len(_dedup(dxf_only))}


def render(rep):
    L = ["扫描件 OCR ↔ DXF 数值对照（L3 文本票）", "=" * 72]
    L.append("OCR 尺寸 %d ｜ DXF measurement %d" % (rep["n_ocr"], rep["n_dxf"]))
    L.append("双源一致 %d（匹配率 %.1f%%）——这些值可升 ACCEPT"
             % (rep["n_matched"], rep["match_rate"] * 100))
    if rep["matched"]:
        L.append("  一致值：%s" % "、".join("%g" % m["value"] for m in rep["matched"][:10]))
    L.append("")
    L.append("仅需求版（OCR）%d 个：%s" % (rep["n_ocr_only"],
             "、".join("%g" % v for v in rep["ocr_only_vals"][:12]) or "—"))
    L.append("  → 需求版标了内部图没有的尺寸（总长/装配类），**版本差异，报客户**")
    L.append("仅内部版（DXF）%d 个：%s" % (rep["n_dxf_only"],
             "、".join("%g" % v for v in rep["dxf_only_vals"][:12]) or "—"))
    L.append("  → 内部图标了需求版没有的加工细节，**版本差异，报客户**")
    L.append("")
    L.append("解读：匹配率低不是解析失败——两侧本就是同零件的不同图。")
    L.append("  一致的大尺寸（如 443.8/855）证明零件同一；独有值是版本差异，")
    L.append("  正是客户审图要的发现。")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan-json", default=os.path.join(ROOT, "out", "scan_route.json"))
    ap.add_argument("--pdf-dir", default=None, help="需求 PDF 目录（没跑过 scan_route 时用）")
    ap.add_argument("--dxf", nargs="+", required=True)
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "scan_agree.json"))
    args = ap.parse_args()

    if not os.path.exists(args.scan_json) and args.pdf_dir:
        import subprocess
        pdfs = sorted(glob.glob(os.path.join(args.pdf_dir, "*.pdf")))
        if not pdfs:
            print("目录里没有 PDF：%s" % args.pdf_dir)
            return 2
        r = subprocess.run([sys.executable,
                            os.path.join(ROOT, "scripts", "scan_route.py"),
                            "--pdf-dir", args.pdf_dir],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=ROOT)
        if r.returncode != 0:
            print("scan_route 失败：%s" % (r.stderr or "")[-300:])
            return 1

    if not os.path.exists(args.scan_json):
        print("没有 %s（先跑 scan_route 或给 --pdf-dir）" % args.scan_json)
        return 2

    ocr_dims = ocr_dim_values(args.scan_json)
    dxf_dims = dxf_dim_values(args.dxf)
    if not ocr_dims or not dxf_dims:
        print("数据不足：OCR %d ｜ DXF %d" % (len(ocr_dims), len(dxf_dims)))
        return 2

    rep = agree(ocr_dims, dxf_dims)
    print(render(rep))
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("\n报告：%s" % os.path.relpath(args.json, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
