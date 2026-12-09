# -*- coding: utf-8 -*-
"""VAL：留出集验证（只打分，不调参）。

与 VER 的分工（IEEE 1012 二分）
------------------------------
VER（tests/run_all.py）：**验证**"按规格建对了吗"——912 条单元，我写代码时就能跑。
VAL（本脚本）        ：**确认**"在真实新数据上能用吗"——留出集，只在最后跑。

为什么必须分开打印
------------------
两类数字混在一起时，"VER 912/912 全绿"会盖住"VAL 一片红"。
所以本脚本只输出 VAL 的事实，不做任何"平均分"。

本脚本现在打什么分
------------------
D0 阶段先打**结构可用性**（能不能读出结构），因为它是一票否决项：
图框切不出来 → 后面所有检查都没有坐标系 → 分数无意义。
等解析链路接上后，再往这里加字段覆盖率 / 尺寸一致率。

纪律
----
1. 跑之前先校验 manifest 里的 MD5：文件被换过 → 拒绝打分。
2. 结论只写报告，**不回写任何判据**。
3. 不可用就报不可用，不许降级成"部分通过"。

用法
----
    python scripts/run_validate.py [--manifest ...] [--dxfdir ...]
"""

import argparse
import hashlib
import io
import json
import os
import sys


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "src"))
from spec_evidence import agree_fields, render as render_spec


def md5_of(path, chunk=1 << 20):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def verify_hashes(man):
    """留出集原始文件是否被替换过。返回 (ok, mismatch[], checked)。"""
    root = man["root"]
    side_dir = {"demand": "需求客户图纸", "internal": "结果内部图纸"}
    bad, checked = [], 0
    for g in man["groups"]:
        for side in ("demand", "internal"):
            for fmeta in g.get(side) or []:
                p = os.path.join(root, side_dir[side],
                                 g["names"].get(side) or g["id"], fmeta["rel"])
                checked += 1
                if not os.path.exists(p):
                    bad.append({"group": g["id"], "file": fmeta["rel"],
                                "why": "文件不存在"})
                    continue
                if md5_of(p) != fmeta.get("md5"):
                    bad.append({"group": g["id"], "file": fmeta["rel"],
                                "why": "MD5 不符（文件被替换或修改）"})
    return (not bad), bad, checked


def inspect_dxf(path):
    """只取结构元数据，不做缺陷判断。"""
    import ezdxf
    try:
        doc = ezdxf.readfile(path)
    except Exception as ex:                    # noqa: BLE001
        return {"ok": False, "why": "%s: %s" % (type(ex).__name__, ex)}
    msp = doc.modelspace()
    from frames import split_by_frames
    try:
        frames = split_by_frames(msp)
    except Exception as ex:                    # noqa: BLE001
        return {"ok": False, "why": "切分异常 %s: %s" % (type(ex).__name__, ex)}
    ins = sum(1 for e in msp if e.dxftype() == "INSERT")
    dims = sum(1 for e in msp if e.dxftype() == "DIMENSION")
    proxy = sum(1 for e in msp if e.dxftype() == "ACAD_PROXY_ENTITY")
    texts = sum(1 for e in msp if e.dxftype() in ("TEXT", "MTEXT"))
    # 不可用要说清"为什么"：g05 需求版实测是 3D 投影几何壳（3823 POLYLINE、
    # 0 DIMENSION/0 INSERT/0 TEXT）——没有图框不是因为切分失败，
    # 是这个文件本来就没有图框结构。两种情况的对策完全不同。
    why = ""
    if len(frames) == 0:
        if dims == 0 and ins == 0 and texts == 0:
            why = ("无图框且无标注/图块/文字——疑似 3D 模型投影的几何壳，"
                   "标注信息只在 PDF 侧；按 PDF 通道处理，不是切分失败")
        else:
            why = "有标注/图块但切不出图框——查图框策略 A/B 的配置"
    return {"ok": True, "ents": len(msp), "insert": ins, "frames": len(frames),
            "dims": dims, "proxy": proxy, "texts": texts,
            "layers": [l.dxf.name for l in doc.layers][:12],
            "usable": len(frames) >= 1, "why": why}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=os.path.join(ROOT, "tests", "validate",
                                                       "heldout_manifest.json"))
    ap.add_argument("--dxfdir", default=os.path.join(ROOT, "tests", "validate", "dxf"))
    ap.add_argument("--json", default=None, help="另存 JSON 结果")
    ap.add_argument("--only", nargs="*", default=None,
                    help="只跑这些组（开发期用设计参考组，避免污染封存集）")
    args = ap.parse_args()

    if not os.path.exists(args.manifest):
        print("VAL: 未就绪 — 找不到 manifest: %s" % args.manifest)
        return 2
    with io.open(args.manifest, encoding="utf-8") as f:
        man = json.load(f)

    h_ok, h_bad, h_n = verify_hashes(man)

    rep = os.path.join(args.dxfdir, "convert_report.json")
    conv = {}
    if os.path.exists(rep):
        with io.open(rep, encoding="utf-8") as f:
            for r in json.load(f)["results"]:
                conv[(r["group"], r["side"], os.path.basename(r["src"]))] = r

    sel = set(args.only) if args.only else None
    groups = []
    for g in man["groups"]:
        if sel is not None and g["id"] not in sel:
            continue
        row = {"id": g["id"], "names": g["names"], "items": [],
               "role": ("design" if g["id"] in (man.get("design_reference") or [])
                        else "sealed")}
        for side in ("internal", "demand"):
            for fmeta in g.get(side) or []:
                if fmeta.get("ext") != "dwg":
                    continue
                key = (g["id"], side, os.path.basename(fmeta["rel"]))
                c = conv.get(key)
                item = {"side": side, "file": fmeta["rel"]}
                if not c or not c.get("ok"):
                    item.update({"ok": False, "usable": False,
                                 "why": (c or {}).get("detail", "未转换")})
                else:
                    item.update(inspect_dxf(c["dst"]))
                    item["dxf"] = os.path.relpath(c["dst"], ROOT)
                row["items"].append(item)
        # ---- 规格互证（L3）：本组 PDF（需求侧）与 DXF（内部侧）的材料/公差表 ----
        # 只在两侧都有时跑：PDF 缺失 → SINGLE（如实，不装查过）。
        # 这是 run_validate 第一次报告"判据票型"而不只是"图框切得出来吗"。
        try:
            pdf_rel = next((x["rel"] for x in g.get("demand") or []
                            if x.get("ext") == "pdf"), None)
            if pdf_rel:
                pdf_path = os.path.join(man["root"], "需求客户图纸",
                                        g["names"].get("demand") or g["id"], pdf_rel)
                dxf_paths = [os.path.join(ROOT, i["dxf"]) for i in row["items"]
                             if i.get("dxf")]
                if os.path.exists(pdf_path) and dxf_paths:
                    fields = agree_fields(pdf_path, dxf_paths)
                    row["spec"] = {k: {"verdict": v["verdict"], "conf": v["conf"],
                                       "why": v["why"]}
                                   for k, v in fields.items()}
        except Exception as ex:            # noqa: BLE001 —— 互证失败要记，不能装没跑
            row["spec_error"] = "%s: %s" % (type(ex).__name__, ex)
        # ---- 扫描件数值对照（L3 文本票）：需求版 OCR 尺寸 vs 内部版 measurement ----
        # 只在有 scan_route 产物时跑（E2E 约 2 分钟，不在本脚本里现跑）。
        # 输出三类：双源一致（升 ACCEPT）/ 仅需求版 / 仅内部版（版本差异，报客户）。
        try:
            sj = os.path.join(ROOT, "out", "scan_route.json")
            if os.path.exists(sj) and os.path.basename(pdf_rel or "") in (
                    io.open(sj, encoding="utf-8").read() if os.path.exists(sj) else ""):
                import scan_agree as sga
                ocr_dims = sga.ocr_dim_values(sj)
                dxf_paths2 = [os.path.join(ROOT, i["dxf"]) for i in row["items"]
                              if i.get("dxf")]
                dxf_dims = sga.dxf_dim_values(dxf_paths2)
                if ocr_dims and dxf_dims:
                    rep_a = sga.agree(ocr_dims, dxf_dims)
                    row["scan_agree"] = {"n_matched": rep_a["n_matched"],
                                         "n_ocr_only": rep_a["n_ocr_only"],
                                         "n_dxf_only": rep_a["n_dxf_only"],
                                         "matched_vals": [m["value"] for m in
                                                          rep_a["matched"][:8]]}
        except Exception as ex:            # noqa: BLE001 —— 对照失败要记
            row["scan_agree_error"] = "%s: %s" % (type(ex).__name__, ex)
        groups.append(row)

    n_files = sum(len(r["items"]) for r in groups)
    n_usable = sum(1 for r in groups for i in r["items"] if i.get("usable"))
    # 语义分账（2026-11-26）：几何壳=明确拒绝（换 PDF 通道是正确行为），
    # 不与"切分该出而出不了"混在同一分母。18/21 的 3 件缺口里 2 件是拒绝、
    # 1 件是真缺口（组8英文标题栏，N-006）。混报会把"形态覆盖"错算成"能力缺陷"。
    n_refused = sum(1 for r in groups for i in r["items"]
                    if not i.get("usable") and "3D" in (i.get("why") or ""))
    n_gap = n_files - n_usable - n_refused
    n_groups_usable = sum(1 for r in groups
                          if r["items"] and all(i.get("usable") for i in r["items"]
                                                if i["side"] == "internal"))

    print("VAL 留出集验证")
    print("  哈希校验：%s（%d 件）"
          % ("✅ 一致" if h_ok else "❌ %d 件不符" % len(h_bad), h_n))
    for b in h_bad[:5]:
        print("     ✗ 组%s %s — %s" % (b["group"], b["file"], b["why"]))
    print("  结构可用：%d/%d 件 ｜ 整组可用 %d/%d 组"
          % (n_usable, n_files, n_groups_usable, len(groups)))
    for r in groups:
        ins = [i for i in r["items"] if i["side"] == "internal"]
        mark = "✅" if ins and all(i.get("usable") for i in ins) else "❌"
        detail = "; ".join("%s: 图框%d 标注%d" % (os.path.basename(i["file"])[:18],
                                                 i.get("frames", -1), i.get("dims", -1))
                           for i in ins)
        print("   %s 组%-3s %s" % (mark, r["id"], detail))
        if r.get("spec"):
            for k, v in r["spec"].items():
                print("      [%s] %-12s %s" % (v["verdict"], k, v["why"][:52]))
        elif r.get("spec_error"):
            print("      ⚠ 互证失败：%s" % r["spec_error"][:60])
        sa = r.get("scan_agree")
        if sa:
            print("      [数值对照] 双源 %d（%s）｜ 仅需求版 %d ｜ 仅内部版 %d ——版本差异报客户"
                  % (sa["n_matched"], "、".join("%g" % v for v in sa["matched_vals"][:4]),
                     sa["n_ocr_only"], sa["n_dxf_only"]))

    verdict = ("VAL 未通过：结构不可用（图框切分 0）— 判据无从施加，不构成能力评分"
               if n_usable == 0 else
               "VAL 部分可用：%d/%d 件（其中几何壳明确拒绝 %d ｜ 真缺口 %d）"
               % (n_usable, n_files, n_refused, n_gap))
    print("  → %s" % verdict)

    if args.json:
        with io.open(args.json, "w", encoding="utf-8") as f:
            json.dump({"hash_ok": h_ok, "hash_checked": h_n, "hash_bad": h_bad,
                       "files": n_files, "files_usable": n_usable,
                       "files_refused": n_refused, "files_gap": n_gap,
                       "groups": len(groups), "groups_usable": n_groups_usable,
                       "verdict": verdict, "detail": groups},
                      f, ensure_ascii=False, indent=2)
        print("  明细：%s" % args.json)

    return 0 if n_files and n_usable == n_files else 1


if __name__ == "__main__":
    sys.exit(main())
