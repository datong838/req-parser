# -*- coding: utf-8 -*-
"""recall_check.py — 用 STP 几何做**召回真值**对账（可测口径，不是口号）。

问题：收录率 100% 只说明"读到的没丢"，不说明"该读的读到了"。
召回需要真值，而本体系唯一的外部真值就是需求目录里的三维数模（STP）。

口径（保守，宁可少判"该有"）：
  真值集合 = STP 量出的实体长度 + 圆柱直径（去重）
  命中判据 = 契约里存在某项读数，其数值与真值在容差内（默认 max(0.3, 0.1%)）
  召回 = 命中的真值数 / 真值总数

**注意**：数模里的特征不一定全部在图上标注（有些是派生/工艺面），
所以"未命中"只能说明"图纸解析没找到这个值"，不能直接判缺陷；
但未命中清单本身是有价值的下游线索（要么图上没标，要么我们漏了）。

用法：
  python scripts/recall_check.py --run "out/_loop18_h67a" --stp "....stp"
  python scripts/recall_check.py --run <dir> --stp <file> --json
"""
import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import normalize  # noqa: E402
import stp_measure  # noqa: E402


def _nums(t):
    """取**全部**数值（不是只取第一个）。

    2026-12-07 修：旧实现只取首个数字，`2-Φ2.6±0.1` 被读成 `2`，
    于是 Φ2.6 被判"未命中"——**评测工具自己有 bug，把召回算低了**。
    同页还有 `2025-11-14` 这类日期会假命中，故数值全部取出后按类型再筛。
    """
    t = normalize.normalize_symbols(t or "")
    out = []
    for m in re.finditer(r"-?\d+(?:\.\d+)?", t):
        try:
            out.append(float(m.group(0)))
        except ValueError:
            pass
    return out


def _is_dia(text):
    return bool(re.search(r"[φΦ∅⌀Øø]", normalize.normalize_symbols(text or "")))


def check(run_dir, stp_path, tol_abs=0.3, tol_rel=0.001):
    m = stp_measure.measure(stp_path)
    if not m.get("ok"):
        return {"ok": False, "note": m.get("note") or "数模未能量测"}
    truths = []
    for x in m["measures"]:
        if x["kind"] in ("length", "diameter"):
            truths.append({"kind": x["kind"], "value": float(x["value"]), "src": x["src"]})
    # 去重（同值不同实体只算一次真值）
    seen, uniq = set(), []
    for t in truths:
        k = (t["kind"], round(t["value"], 2))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(t)

    values = []
    for cj in glob.glob(os.path.join(run_dir, "**", "contract.json"), recursive=True):
        cd = json.load(open(cj, encoding="utf-8"))
        for it in cd.get("items") or []:
            for v in _nums(it.get("token", "")):
                values.append((v, it.get("id"), it.get("status"),
                               _is_dia(it.get("token", ""))))

    found, missing = [], []
    for t in uniq:
        tol = max(tol_abs, tol_rel * abs(t["value"]))
        # 直径真值优先在带 φ/Ø 的读数里找（避免 `2025-11-14` 这种日期假命中）
        pool = [x for x in values if x[3]] if t["kind"] == "diameter" else values
        hit = next((x for x in pool if abs(x[0] - t["value"]) <= tol), None)
        (found if hit else missing).append({**t, "tol": round(tol, 3),
                                            "hit": ({"id": hit[1], "status": hit[2]} if hit else None)})
    return {"ok": True, "stp": os.path.basename(stp_path), "run": run_dir,
            "n_truth": len(uniq), "n_found": len(found), "n_missing": len(missing),
            "recall": round(len(found) / max(1, len(uniq)), 4),
            "found": found, "missing": missing,
            "note": "未命中≠缺陷：数模特征不一定在图上标注；清单供人工核对"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--stp", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = check(a.run, a.stp)
    if not r.get("ok"):
        print("无法评估：%s" % r.get("note"))
        return 1
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    print("== 召回对账：%s ｜ 数模 %s" % (r["run"], r["stp"]))
    print("  真值 %d 条（长度+直径，去重）｜ 命中 %d ｜ 未命中 %d ｜ **召回 %.1f%%**"
          % (r["n_truth"], r["n_found"], r["n_missing"], r["recall"] * 100))
    if r["missing"]:
        print("  未命中清单（前 12 条，供人工核对是图上没标还是漏读）：")
        for x in r["missing"][:12]:
            print("    %-8s %8.3f  %s" % (x["kind"], x["value"], x["src"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
