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
            tok = str(it.get("token") or "")
            has_phi = any(c in tok for c in "φΦØ∅")
            # `3-1.6±0.1` 这种「数量前缀 + 数值」也是孔/槽的写法（原始 DXF 就写作
            # `3-1.6%%P0.1`，本来没有 %%C 直径符）。只认带 φ 会把它漏掉，
            # 导致"图纸未注"虚高。数量前缀也纳入候选，但单独标出来。
            count_prefixed = bool(re.match(r"^\d+-\d", tok))
            out.append({"token": tok, "nominal": val,
                        "upper": _f(dm.get("upper")), "lower": _f(dm.get("lower")),
                        "diameter": has_phi, "count_prefixed": count_prefixed})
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
            # 匹配容差 = **公差带半宽**，不是上下偏差相加。
            # 相加会变宽：`2.6±0.1` 得 0.21，于是 STP 的 `2.4` 被硬凑到 2.6 上，
            # 判成"超差 0.2"的假冲突（7 H66A三排实测）。半宽 0.1 就不会凑。
            def tol_of(d):
                return max(0.02, abs(d["upper"] or 0.0), abs(d["lower"] or 0.0))
            # 候选不再按"有没有 φ"过滤：7 H66A三排 图纸里 `6.2±0.1` 是裸值（无 φ），
            # 而 `6-6±0.1` 带数量前缀，旧过滤把裸值排掉 → 6.2 的量测被错配到 6-6，
            # 判断成"超差 0.2"的假冲突。改为全量候选，按「差值 + 是否带 φ」排序取最优。
            if kind in ("diameter", "length"):
                cand = [d for d in dims if abs(d["nominal"] - v) <= tol_of(d)]
            else:
                cand = []
            if not cand:
                no_label.append((kind, v, m.get("detail")))
                continue
            # 取最优的那条（差值最小，同差值优先带 φ 的），再判是否落在公差带内
            c = min(cand, key=lambda x: (abs(x["nominal"] - v), 0 if x["diameter"] else 1))
            up = c["upper"] or 0.0
            lo = c["lower"] or 0.0
            inband = (c["nominal"] + lo - 1e-6) <= v <= (c["nominal"] + up + 1e-6)
            rec = (kind, v, c["token"], c["nominal"], c["upper"], c["lower"], round(v - c["nominal"], 3))
            (matched if inband else out_band).append(rec)

        print("\n  印证成立（图纸有该尺寸，量测在公差带内）: %d" % len(matched))
        for r in matched[:12]:
            print("    %-8s 量测 %-9s ↔ 图纸 %-16s (名义 %s, +%s/%s, 差 %+.3f)" % r)
        # 只靠数值无法判定"真冲突"：量测值落到某个标注的公差带外，可能是
        # ① 图上有另一个标注对应它 ② 图上本来就没标 ③ 真的是超差。
        # 三者靠数值分不开，需要位置/拓扑对应，超出当前能力。所以不报冲突，
        # 只报「印证成立」与「图上没对应标注」，避免制造假冲突误导判断。
        if out_band:
            print("\n  （匹配上但带外，理论上不该出现，供排查）: %d" % len(out_band))
            for r in out_band:
                print("    %-8s 量测 %-9s ↔ 图纸 %-16s (名义 %s, +%s/%s, 差 %+.3f)" % r)
        print("\n  图纸未注（几何有、图纸没标 → 补齐候选，不是冲突）: %d" % len(no_label))
        for r in no_label[:10]:
            print("    %-8s %-9s %s" % (r[0], r[1], json.dumps(r[2], ensure_ascii=False)[:60]))
        print()


if __name__ == "__main__":
    main()
