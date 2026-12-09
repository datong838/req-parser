# -*- coding: utf-8 -*-
"""score_truth_pack — 回填后的评分：标注真值 vs 解析结果（D-006 的另一半）。

跑之前：`tests/truth_pack/*.csv` 的 truth_tol / truth_kind / text_overridden
三列必须已回填（见 README.md）。没回填的行按"未标"统计，**不当对**。

三个指标（方案表 11 的最小可算子集）：
- tol_hit      公差语义命中：parsed 与 truth_tol 用 tol_eq 判等（不是字符串比）
- override_hit 文本改写检出：text_overridden=yes 的行，解析是否也发现了
              （meas 与 plain 数值差 > 0.5%）
- kind_hit     标注类型命中（dia/length/width...）

任一真值行解析不到 → miss（进分母）。这就是 P/R 的雏形：
  recall = hit / (hit + miss)；truth_tol 空的行不进任何分母。

用法：
    python scripts/score_truth_pack.py               # 全部
    python scripts/score_truth_pack.py --only g04
"""

import argparse
import csv
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import tol_compare as tc  # noqa: E402
import ezdxf  # noqa: E402
import dim_text  # noqa: E402

PACK = os.path.join(ROOT, "tests", "truth_pack")


def load_csv(path):
    with io.open(path, encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    hdr = rows[1]
    out = []
    for r in rows[2:]:
        if len(r) < len(hdr):
            r += [""] * (len(hdr) - len(r))
        out.append(dict(zip(hdr, r)))
    return out


def parse_dxf(dxf_rel):
    """解析侧：handle → {meas, plain, tol}（与标注包同一解析口径）。"""
    p = os.path.join(ROOT, dxf_rel)
    doc = ezdxf.readfile(p)
    import re
    out = {}
    for e in doc.modelspace():
        if e.dxftype() != "DIMENSION":
            continue
        raw = e.dxf.get("text", None)
        try:
            meas = e.get_measurement()
        except Exception:                # noqa: BLE001
            meas = None
        plain = dim_text.plain(raw, meas)
        m = re.search(r"(±\s*[0-9.]+|[+][0-9.]+\s*/\s*[+\-]?[0-9.]+|[+][0-9.]+)",
                      plain or "")
        tol_str = m.group(1).strip() if m else ""
        out[e.dxf.handle] = {
            "meas": round(float(meas), 4) if meas is not None else None,
            "plain": plain or "", "tol_str": tol_str,
            "tol": tc.parse(tol_str) if tol_str else tc.Tol("none")}
    return out


def num_of(plain):
    import re
    m = re.search(r"([0-9]+\.[0-9]+|[0-9]+)", plain or "")
    return float(m.group(1)) if m else None


def score_group(g, dxf_rel, csv_rel):
    truth = load_csv(os.path.join(ROOT, csv_rel))
    parsed = parse_dxf(dxf_rel)
    n_label = n_hit = n_miss = n_tol_eq = n_tol_ne = 0
    n_ov_truth = n_ov_hit = 0
    bad_cases = []

    for t in truth:
        h = t["handle"]
        p = parsed.get(h)
        if p is None:
            continue
        # 只统计已回填的行
        tt = (t.get("truth_tol") or "").strip()
        tk = (t.get("truth_kind") or "").strip()
        ov = (t.get("text_overridden") or "").strip().lower()
        if not (tt or tk or ov):
            continue
        n_label += 1

        if tt:
            # 公差语义比较：tol_eq（类型化，不是字符串）
            truth_tol = tc.parse(tt)
            got = p["tol"]
            if tc.tol_eq(truth_tol, got):
                n_tol_eq += 1
            else:
                n_tol_ne += 1
                bad_cases.append({"handle": h, "field": "tol",
                                  "truth": tt, "parsed": p["tol_str"] or "none",
                                  "why": "tol_eq 判不等"})
        if tk:
            # kind 硬核对：DXF 的 dimtype 0x80 位 = 直径标注。
            # 人标 dia 且 CAD 也说直径 → hit；人标 length 且 CAD 说非直径 → hit；
            # 不一致 → miss（要么人看错行，要么 CAD 类型位被误设——都该被看见）
            cad_dia = (t.get("cad_is_diameter") or "").strip().lower() == "true"
            truth_dia = tk in ("dia", "diameter")
            if cad_dia == truth_dia:
                n_hit += 1
            else:
                n_miss += 1
                bad_cases.append({"handle": h, "field": "kind",
                                  "truth": tk, "parsed": "diameter" if cad_dia else "linear",
                                  "why": "人标 %s 但 CAD dimtype 说 %s"
                                         % (tk, "直径" if cad_dia else "线性")})
        if ov == "yes":
            n_ov_truth += 1
            # 解析侧发现 override：meas 与 plain 主数值差 >0.5%
            pn = num_of(p["plain"])
            if p["meas"] is not None and pn is not None and p["meas"] != 0:
                if abs(pn - p["meas"]) / abs(p["meas"]) > 0.005:
                    n_ov_hit += 1
                else:
                    bad_cases.append({"handle": h, "field": "override",
                                      "truth": "yes", "parsed": "no",
                                      "why": "meas=%s plain=%s 差<0.5%%"
                                             % (p["meas"], pn)})
            else:
                bad_cases.append({"handle": h, "field": "override",
                                  "truth": "yes", "parsed": "no",
                                  "why": "meas 或 plain 数值缺失"})

    tol_total = n_tol_eq + n_tol_ne
    return {"group": g, "n_labeled": n_label,
            "tol_eq": n_tol_eq, "tol_ne": n_tol_ne,
            "tol_acc": round(n_tol_eq / tol_total, 4) if tol_total else None,
            "override_truth": n_ov_truth, "override_hit": n_ov_hit,
            "kind_hit": n_hit, "kind_miss": n_miss,
            "bad_cases": bad_cases}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "truth_pack_score.json"))
    args = ap.parse_args()

    idx = json.load(io.open(os.path.join(PACK, "index.json"), encoding="utf-8"))
    groups = [g for g in idx["groups"]
              if not args.only or g["group"] in args.only]

    L = ["留出集标注评分（truth_tol vs 解析，tol_eq 判等）", "=" * 72]
    reps = []
    tot = {"n_labeled": 0, "tol_eq": 0, "tol_ne": 0,
           "override_truth": 0, "override_hit": 0}
    for g in groups:
        # csv 路径 → dxf 路径：tests/truth_pack/g02_01.csv →
        # tests/validate/dxf/g02/internal/01.dxf（组名在文件名前缀里）
        base = os.path.basename(g["csv"]).replace("\\", "/")   # g02_01.csv
        gid, seq = base.replace(".csv", "").rsplit("_", 1)       # g02, 01
        dxf_rel = ("tests/validate/dxf/%s/internal/%s.dxf" % (gid, seq))
        rep = score_group(g["group"], dxf_rel, g["csv"])
        reps.append(rep)
        for k in tot:
            tot[k] += rep[k]
        acc = "%.1f%%" % (rep["tol_acc"] * 100) if rep["tol_acc"] is not None else "—"
        L.append("%-6s 已标 %3d 行 ｜ 公差命中 %2d/%2d（%s）｜ "
                 "改写检出 %d/%d ｜ 类型 %d/%d"
                 % (rep["group"], rep["n_labeled"],
                    rep["tol_eq"], rep["tol_eq"] + rep["tol_ne"], acc,
                    rep["override_hit"], rep["override_truth"],
                    rep["kind_hit"], rep["kind_hit"] + rep["kind_miss"]))
        for b in rep["bad_cases"][:6]:
            L.append("    ❌ %s %s: truth=%r parsed=%r（%s）"
                     % (b["handle"], b["field"], b["truth"], b["parsed"], b["why"]))

    L.append("=" * 72)
    tt = tot["tol_eq"] + tot["tol_ne"]
    if tot["n_labeled"] == 0:
        L.append("结论：0 行已回填——先填 tests/truth_pack/*.csv（见同目录 README.md）")
        print("\n".join(L))
        return 2
    L.append("合计：已标 %d 行 ｜ 公差语义命中 %d/%d ｜ 改写检出 %d/%d"
             % (tot["n_labeled"], tot["tol_eq"], tt,
                tot["override_hit"], tot["override_truth"]))
    if tt:
        L.append("  公差语义精确率 %.1f%%（tol_eq 判等，非字符串比）"
                 % (tot["tol_eq"] / tt * 100))
    print("\n".join(L))

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump({"groups": reps, "total": tot}, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
