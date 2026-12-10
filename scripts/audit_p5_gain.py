# -*- coding: utf-8 -*-
"""audit_p5_gain.py — 只读审计：P5 三项主张在**当前 main 产物**上能拿多少
（不改交付链路，D-09）

审计对象（已有 contract.json + stp_measure.json，不重新跑链路）：
  A. geom：单源条目里，几何能不能唯一命中 → 新增 C013 放行的条数
     同时量化 P5 的 MIN_MATCH_NOMINAL=5 闸会挡掉多少"凑巧命中"
  B. F1：单数字条目的 bbox 短边分布 → 22px 判据会误杀几条真尺寸
  C. 处数：6-∅5.8 这类带处数的 token 有几条、数模实例数够不够

用法：
  python scripts/audit_p5_gain.py            # 审计 M50 + G68
  python scripts/audit_p5_gain.py --all      # 审计批次2 全部需求
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
DEMANDS = ["2 M50", "3 G68", "10 L97", "5 H67A", "9 761外管",
           "7 H66A三排", "6 H66A二排", "4 Blanc"]
_ANNOT = {"dimension", "form_tol", "tolerance", "datum", "range"}


def _load(p):
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def contracts_of(demand: str):
    """一个需求下可能有多个 PDF 子目录，每个都有自己的 contract.json。"""
    d = os.path.join(BASE, demand, "解析")
    out = []
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        sub = os.path.join(d, name)
        if not os.path.isdir(sub) or name == "stp":
            continue
        c = _load(os.path.join(sub, "contract.json"))
        if c:
            out.append((name, c))
    return out


def measures_of(demand: str):
    d = os.path.join(BASE, demand, "解析", "stp", "stp_measure.json")
    m = _load(d)
    if not m:
        return []
    return (m.get("measures") or []) if m.get("ok") else []


def audit_demand(demand: str) -> dict:
    import geom_authority as ga

    ms = measures_of(demand)
    rows = {"demand": demand, "n_measures": len(ms),
            "c013_now": 0, "c013_potential": 0, "blocked_small": 0,
            "blocked_ambig": 0, "no_geom": 0,
            "single_total": 0, "single_annot": 0,
            "single_digit": 0, "sd_small": 0, "sd_big": 0,
            "sd_small_samples": [], "c013_samples": [], "blocked_samples": [],
            "f1_only": 0, "both_kill": 0, "host_only": 0,
            "f1_only_samples": [], "host_only_samples": []}
    if not ms:
        rows["note"] = "无 STP 量测"
        return rows

    for name, c in contracts_of(demand):
        items = c.get("items") or []
        # 现在这版链路的几何裁决结果（已有 C013 的条目）
        for it in items:
            if ((it.get("l4") or {}).get("reason_code") or "") == "C013_GEOM_AUTHORITY_MATCH":
                rows["c013_now"] += 1
        # 单源标注
        singles = []
        for i, it in enumerate(items):
            if (it.get("domain") or "") not in _ANNOT:
                continue
            if not it.get("review_required"):
                continue
            rows["single_total"] += 1
            rows["single_annot"] += 1
            if (it.get("status") or "").upper() == "SINGLE":
                singles.append((i, it))
        try:
            gbi, _ev = ga.bind(items, ms)
        except Exception as e:  # noqa: BLE001
            rows.setdefault("errors", []).append("%s: %s" % (name, e))
            continue
        for i, it in singles:
            tok = (it.get("token") or "").strip()
            g = gbi.get(i)
            if not g or g.get("near") or g.get("ambiguous"):
                rows["no_geom"] += 1
                if g and g.get("ambiguous"):
                    rows["blocked_ambig"] += 1
                continue
            nom = ga._num(tok)
            # P5 闸：裸单数字 + 名义值 <5 不救
            if nom is not None and nom < 5.0 and not ga._DIA_RE.search(tok):
                rows["blocked_small"] += 1
                if len(rows["blocked_samples"]) < 8:
                    rows["blocked_samples"].append(
                        {"token": tok, "geom": g.get("value"), "kind": g.get("kind")})
                continue
            rows["c013_potential"] += 1
            if len(rows["c013_samples"]) < 10:
                rows["c013_samples"].append(
                    {"token": tok, "geom": g.get("value"), "kind": g.get("kind"),
                     "delta": g.get("delta")})

    # ---- B. 待人工里的单数字：短边分布 + 两种判据对照 ----
    #   F1(P5)   ：短边 <22px 一律判废
    #   包含判据(a55ab58)：同页另一 token 的 bbox 完全包含它 且 文本含该数字
    # 两者结论不一致的条目 = "F1 会杀但包含判据留" —— 这些就是 F1 的误杀风险
    import re as _re
    _RE1 = _re.compile(r"^\d$")
    _RE0 = _re.compile(r"^0+(?:\.0+)?$")

    def _inside(inner, outer, tol=2.0):
        return (inner[0] >= outer[0] - tol and inner[1] >= outer[1] - tol
                and inner[2] <= outer[2] + tol and inner[3] <= outer[3] + tol)

    for name, c in contracts_of(demand):
        items = c.get("items") or []
        dims = [it for it in items if (it.get("domain") or "") == "dimension"]
        for it in dims:
            if not it.get("review_required"):
                continue                      # 只看待人工，已放行的不在指标里
            tok = (it.get("token") or "").strip()
            if not (_RE1.match(tok) or _RE0.match(tok)):
                continue
            bb = it.get("bbox") or []
            if len(bb) != 4:
                continue
            w, h = abs(bb[2] - bb[0]), abs(bb[3] - bb[1])
            short = min(w, h)
            # 包含判据
            hosted = False
            for o in dims:
                if o is it:
                    continue
                ob = o.get("bbox") or []
                if len(ob) != 4 or (o.get("page") != it.get("page")):
                    continue
                if _inside(bb, ob) and tok in (o.get("token") or ""):
                    hosted = True
                    break
            rec = {"token": tok, "page": it.get("page"), "name": name,
                   "box": [round(w, 1), round(h, 1)],
                   "short": round(short, 1), "hosted": hosted,
                   "f1_kill": short < 22.0, "status": it.get("status")}
            rows["single_digit"] += 1
            if rec["f1_kill"]:
                rows["sd_small"] += 1
            else:
                rows["sd_big"] += 1
            # 四种组合
            if rec["f1_kill"] and not hosted:
                rows["f1_only"] += 1              # F1 杀、包含判据留 → 误杀风险
                if len(rows["f1_only_samples"]) < 15:
                    rows["f1_only_samples"].append(rec)
            elif rec["f1_kill"] and hosted:
                rows["both_kill"] += 1            # 两种判据都杀 → 真碎片
            elif (not rec["f1_kill"]) and hosted:
                rows["host_only"] += 1            # F1 留、包含判据杀 → F1 漏杀
                if len(rows["host_only_samples"]) < 10:
                    rows["host_only_samples"].append(rec)
    return rows


def main():
    dems = DEMANDS if "--all" in sys.argv else ["2 M50", "3 G68"]
    tot = {}
    for d in dems:
        r = audit_demand(d)
        print("\n=== %s ===" % d)
        for k in ("n_measures", "single_annot", "c013_now", "c013_potential",
                  "blocked_small", "blocked_ambig", "no_geom",
                  "single_digit", "sd_small", "sd_big",
                  "f1_only", "both_kill", "host_only"):
            print("  %-16s %s" % (k, r.get(k)))
        if r.get("c013_samples"):
            print("  可救样本:", json.dumps(r["c013_samples"][:6], ensure_ascii=False))
        if r.get("blocked_samples"):
            print("  被<5闸挡:", json.dumps(r["blocked_samples"][:6], ensure_ascii=False))
        if r.get("f1_only_samples"):
            print("  F1杀/包含留(误杀风险):", json.dumps(r["f1_only_samples"][:10], ensure_ascii=False))
        if r.get("host_only_samples"):
            print("  F1留/包含杀(漏杀):", json.dumps(r["host_only_samples"][:6], ensure_ascii=False))
        if r.get("errors"):
            print("  ERR:", r["errors"])
        for k, v in r.items():
            if isinstance(v, int):
                tot[k] = tot.get(k, 0) + v
    print("\n=== 合计（%d 个需求）===" % len(dems))
    for k in ("single_annot", "c013_now", "c013_potential",
              "blocked_small", "blocked_ambig", "no_geom",
              "single_digit", "sd_small", "sd_big",
              "f1_only", "both_kill", "host_only"):
        print("  %-16s %s" % (k, tot.get(k)))


if __name__ == "__main__":
    main()
