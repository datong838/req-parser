# -*- coding: utf-8 -*-
"""make_truth_pack — 生成留出集公差标注包（D-006 的解锁钥匙）。

为什么是"标注表"而不是"直接跑 VAL"
----------------------------------
方案表 7-1 的反例（注入 ± 改写 → VAL 红）与 P/R/F1 都需要**字段级真值**。
留出集 40 件里一件都没有。本脚本把"该标什么"列出来：

- 每条 DIMENSION 一行：CAD 测量值、显示文本、解析出的公差
- 人工只填 3 列：**真实公差是多少（up/low 或代号）**、**文本有没有被改写**、
  **这条标的是什么**（直径/长度/宽度/角度）
- 填完 → `scripts/score_truth_pack.py` 对照解析结果算 P/R

标注量：g04 有 26 条 DIMENSION，其中 8 条带公差。5 组约 100~130 行，
纯人工约 1.5~2 小时（看图 + 填表）。

为什么这么设计（不是让 AI 标）
------------------------------
"标注者 = 被评估者"是本项目真值最软的一环（32 条开发集真值就是这么来的）。
标注包里**每行都带位置坐标**，人可以打开 CAD 对着图填；
AI 填等于自己给自己出题——D-006 就永远解不了。

用法：
    python scripts/make_truth_pack.py            # 5 组全出
    python scripts/make_truth_pack.py --only g04 # 单组
"""

import argparse
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402
import dim_text  # noqa: E402
import tol_compare as tc  # noqa: E402

GROUPS = ["g02", "g04", "g05", "g07", "g09"]


def extract_rows(dxf_path):
    """每条 DIMENSION → 一行（含 CAD 侧全部可机读信息）。"""
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    rows = []
    for e in msp:
        if e.dxftype() != "DIMENSION":
            continue
        raw = e.dxf.get("text", None)
        try:
            meas = e.get_measurement()
        except Exception:                # noqa: BLE001
            meas = None
        mp = e.dxf.text_midpoint
        plain = dim_text.plain(raw, meas)
        # 公差串：显示文本里 plain 后的尾部
        tol_str = ""
        if raw and raw != "<>" and "<>" not in (raw or ""):
            # override 文本：取 <> 后面的部分当公差串
            tail = (plain or "")
            m = tc.parse if False else None
        # 从 plain 里找公差串：± / +x/-x / 单边 +x。
        # 两版教训：
        #   v1 只认 ± 与成对 +x/-x，漏了 g04 的 8-30+0.5（单边 +0.5）
        #   v2 加了"数字后跟 -x"想抓单边负公差，结果把 9-11.9996（数量前缀 N-）当公差
        # 数量前缀（GB/T 4458.4 的"8-"）与公差负号的形态冲突，**只认 + 开头的单边**，
        # 负单边公差极罕见且与数量前缀不可区分，标 unknown 交人工（标注包正好有这列）
        import re
        m = re.search(r"(±\s*[0-9.]+|"
                      r"[+][0-9.]+\s*/\s*[+\-]?[0-9.]+|"
                      r"[+][0-9.]+)", plain or "")
        if m:
            tol_str = m.group(1).strip()
        rows.append({
            "handle": e.dxf.handle,
            "meas": round(float(meas), 4) if meas is not None else None,
            "raw_text": raw,
            "plain": plain,
            "tol_str": tol_str or "",
            # tol_compare 的解析（解析器输出，供对照）
            "parsed": {"kind": tc.parse(tol_str).kind if tol_str else "none",
                       "up": str(tc.parse(tol_str).up) if tol_str and tc.parse(tol_str).up else None,
                       "low": str(tc.parse(tol_str).low) if tol_str and tc.parse(tol_str).low else None,
                       "code": tc.parse(tol_str).code if tol_str else None}
            if tol_str else {"kind": "none", "up": None, "low": None, "code": None},
            "x": round(mp.x, 1), "y": round(mp.y, 1),
            # dimtype 的 0x80 位 = 直径标注（DXF R2000+ 标准语义）。
            # 2026-11-26 实测：留出集 5 组的标注 60%+ 是直径型（如 g05 22/26）。
            # 这让 truth_kind 有了硬核对依据：人标 dia，CAD 也说 dia → 一致；
            # 人标 length 但 CAD 说直径 → 提示复查（人可能看错行）。
            "cad_is_diameter": bool(getattr(e.dxf, "dimtype", 0) & 0x80),
            # ---- 人工填的三列（留空）----
            "truth_tol": "",        # 真实公差，如 "±0.1" 或 "H7" 或 "无"
            "truth_kind": "",       # 这条标的是什么：dia/length/width/angle/other
            "text_overridden": "",  # 图上文本与测量值是否不符：yes/no
            "note": "",
        })
    return rows


def render_csv(rows, out_path, group, dxf_name):
    import csv
    cols = ["handle", "meas", "raw_text", "plain", "tol_str",
            "parsed", "x", "y", "cad_is_diameter",
            "truth_tol", "truth_kind", "text_overridden", "note"]
    with io.open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["# 组 %s ｜ %s ｜ %d 条 ｜ 坐标为 WCS mm，可对照 CAD 查看" %
                    (group, dxf_name, len(rows))])
        w.writerow(cols)
        for r in rows:
            w.writerow([r[c] if r[c] is not None else "" for c in cols])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--outdir", default=os.path.join(ROOT, "tests", "truth_pack"))
    args = ap.parse_args()

    groups = args.only or GROUPS
    os.makedirs(args.outdir, exist_ok=True)
    index = []
    for g in groups:
        d = os.path.join(ROOT, "tests", "validate", "dxf", g, "internal")
        if not os.path.isdir(d):
            print("跳过 %s（无 DXF）" % g)
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".dxf"):
                continue
            p = os.path.join(d, fn)
            rows = extract_rows(p)
            base = "%s_%s" % (g, fn.replace(".dxf", ""))
            csvp = os.path.join(args.outdir, "%s.csv" % base)
            render_csv(rows, csvp, g, fn)
            n_tol = sum(1 for r in rows if r["tol_str"])
            index.append({"group": g, "dxf": fn, "csv": os.path.relpath(csvp, ROOT),
                          "n_dims": len(rows), "n_with_tol": n_tol})
            print("%s_%s：%d 条 DIMENSION（带公差 %d）→ %s"
                  % (g, fn, len(rows), n_tol, os.path.relpath(csvp, ROOT)))

    idxp = os.path.join(args.outdir, "index.json")
    with io.open(idxp, "w", encoding="utf-8") as f:
        json.dump({"schema": "TruthPack/1",
                   "note": "留出集字段级真值标注包。填 truth_tol / truth_kind / "
                           "text_overridden 三列；填完跑 scripts/score_truth_pack.py。",
                   "groups": index}, f, ensure_ascii=False, indent=1)
    print("\n索引：%s" % os.path.relpath(idxp, ROOT))
    n = sum(x["n_dims"] for x in index)
    print("共 %d 条 DIMENSION，其中带公差 %d 条。人工约 %s 分钟。"
          % (n, sum(x["n_with_tol"] for x in index),
             int(n * 0.8) + 10))


if __name__ == "__main__":
    sys.exit(main())
