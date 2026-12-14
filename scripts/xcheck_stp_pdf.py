# -*- coding: utf-8 -*-
"""交叉印证：STP 几何量测 vs 图纸标注。

用户的问题（2026-12-14）：「其他需求资料更多，客户资料之间应该相互印证或者补齐，
没有冲突的吧（如果有，是否是你解析错了数据）」。

目前三个来源：
  PDF  → OCR 读图（或文本层直读）
  DWG  → CAD 原生文本（只有 8 557 有文字；5 H67A / 7 H66A三排 已转曲线）
  STP  → **几何量测**（与图纸独立，是唯一能真正"印证"的第三方）

本脚本拿 STP 的孔径/外形尺寸，去契约里找同名标注，输出：
  matched   图纸有该尺寸且落在公差带内（印证成立）
  out_band  图纸有该尺寸但量测值在公差带外（**冲突，需人看**）
  no_label  图纸没标（几何有、图纸未注 → 属"补齐"候选，不是冲突）

只读，不改契约。
"""
import json
import glob
import os
import re
import sys

DEMAND_ROOT = "D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def load_measures(dem):
    ps = (glob.glob(os.path.join(DEMAND_ROOT, dem, "解析", "stp", "stp_measure.json"))
          or glob.glob(os.path.join(DEMAND_ROOT, dem, "解析", "*", "stp_measure.json")))
    if not ps:
        return None
    d = json.load(open(ps[0], encoding="utf-8"))
    return d.get("measures") or []


def load_dims(dem):
    """契约里的尺寸：[(token, nominal_float, upper, lower)]"""
    ps = glob.glob(os.path.join(DEMAND_ROOT, dem, "解析", "*", "contract.json"))
    out = []
    for p in ps:
        d = json.load(open(p, encoding="utf-8"))
        for it in d.get("items") or []:
            if (it.get("domain") or "") != "dimension":
                continue
            dm = it.get("dimension") or {}
            nom = dm.get("nominal")
            if nom is None:
                continue
            m = re.search(r"\d+(?:\.\d+)?", str(nom))
            if not m:
                continue
            val = float(m.group(0))
            def _f(x):
                try:
                    return float(str(x).replace("+", ""))
                except Exception:
                    return None
            out.append({"token": it.get("token"), "nominal": val,
                        "upper": _f(dm.get("upper")), "lower": _f(dm.get("lower")),
                        "diameter": ("φ" in str(it.get("token"))) or ("Φ" in str(it.get("token")))
                                    or ("Ø" in str(it.get("token"))) or ("∅" in str(it.get("token")))})
    return out


def main():
    demands = sys.argv[1:] or ["8 557", "5 H67A", "7 H66A三排"]
    for dem in demands:
        ms = load_measures(dem)
        dims = load_dims(dem)
        print("=" * 74)
        print("需求 %s ｜ STP 量测 %d 条 ｜ 契约尺寸 %d 条" % (
            dem, len(ms or []), len(dims)))
        if not ms:
            print("  无 stp_measure.json")
            continue

        matched, out_band, no_label = [], [], []
        for m in ms:
            v = m.get("value")
            kind = m.get("kind")
            if v is None:
                continue
            # 匹配容差按**图纸公差带**给，不用固定阈值：
            # 8 557 的 `684±0.5` 量测 684.34，差 0.34，固定 0.05 会漏判成"图纸未注"。
            def tol_of(d):
                return max(0.02, abs(d["upper"] or 0.0) + abs(d["lower"] or 0.0) + 0.01)
            if kind in ("diameter", "length"):
                cand = [d for d in dims
                        if (kind != "diameter" or d["diameter"])
                        and abs(d["nominal"] - v) <= tol_of(d)]
            else:
                cand = []
            if not cand:
                no_label.append((kind, v, m.get("detail")))
                continue
            # 取最近的那条，判是否落在公差带内
            c = min(cand, key=lambda x: abs(x["nominal"] - v))
            up = c["upper"] or 0.0
            lo = c["lower"] or 0.0
            inband = (c["nominal"] + lo - 1e-6) <= v <= (c["nominal"] + up + 1e-6)
            rec = (kind, v, c["token"], c["nominal"], c["upper"], c["lower"], round(v - c["nominal"], 3))
            (matched if inband else out_band).append(rec)

        print("\n  印证成立（图纸有该尺寸，量测在公差带内）: %d" % len(matched))
        for r in matched[:12]:
            print("    %-8s 量测 %-9s ↔ 图纸 %-16s (名义 %s, +%s/%s, 差 %+.3f)" % r)
        print("\n  ★ 冲突（量测在公差带外，需人看）: %d" % len(out_band))
        for r in out_band:
            print("    %-8s 量测 %-9s ↔ 图纸 %-16s (名义 %s, +%s/%s, 差 %+.3f)" % r)
        print("\n  图纸未注（几何有、图纸没标 → 补齐候选，不是冲突）: %d" % len(no_label))
        for r in no_label[:10]:
            print("    %-8s %-9s %s" % (r[0], r[1], json.dumps(r[2], ensure_ascii=False)[:60]))
        print()


if __name__ == "__main__":
    main()
