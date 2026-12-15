# -*- coding: utf-8 -*-
"""build_review86_v2.py — 把 86 条的读数合并成「最新逻辑」结果文件（2026-12-15 16:4x）。

输入: out/exp_review86_harness.json（v1: 描述式/旋90/hunyuan）
      out/exp_review86_v2_raw.json（v2: + 照抄式 copy_read）
输出: out/exp_review86_v2.json — 每条带:
      qwen_read / copy_read / rot_read / hunyuan_read
      best_read (描述式→照抄→旋90 第一个断言无红的) / best_src
      fails (best 的 check_reading 结果)
      cc = cross_confirm(best, hunyuan)  {status, token, why}
      constraints = check_constraints(best)
      grade = surface_grade_verdict(best, [hunyuan])
      final = 最新逻辑的最终状态 (DONE_* / TODO_*)
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import read_checks as RC
import semantic_rules as SR

V1 = os.path.join(ROOT, "out", "exp_review86_harness.json")
V2 = os.path.join(ROOT, "out", "exp_review86_v2_raw.json")
OUT = os.path.join(ROOT, "out", "exp_review86_v2.json")


def main():
    v1 = json.load(open(V1, encoding="utf-8"))["rows"]
    v2 = json.load(open(V2, encoding="utf-8"))
    v2k = {(r["req"], r["id"], r["ctr"]): r for r in v2}
    rows = []
    for r in v1:
        r = dict(r)
        k = (r["req"], r["id"], r["ctr"])
        if k in v2k:
            r["copy_read"] = v2k[k].get("copy_read")
            r["copy_fails"] = v2k[k].get("copy_fails")
        rows.append(r)

    from collections import Counter
    stat = Counter()
    for r in rows:
        # best read：描述式 → 照抄式 → 旋90 （第一个断言无红的）
        best, src = None, None
        for name in ("qwen_read", "copy_read", "rot_read"):
            t = r.get(name) or ""
            if t and not RC.check_reading(t):
                best, src = t, name
                break
        if best is None:  # 都红 → 退而求其次用描述式
            best, src = r.get("qwen_read") or "", "qwen_read"
        r["best_read"] = best
        r["best_src"] = src
        r["best_fails"] = [f["test"] for f in RC.check_reading(best)]
        cc = SR.cross_confirm(best, r.get("hunyuan_read") or "")
        r["cc"] = cc
        # 常识/合理性怀疑（先怀疑→确证；只在逐字读数上跑：照抄/旋90/hunyuan）
        sus, _seen = [], set()
        for _f in ("copy_read", "rot_read", "hunyuan_read"):
            # 只取稳定规则：S1 数量过百 / S2 公差≥名义（S4 跨通道在真实数据上被 hunyuan 行号误报 → 暂不启用）
            for _x in SR.sanity_suspects(r.get(_f) or ""):
                if _x.get("rule") not in ("S1_count_implausible", "S2_tol_ge_nominal"):
                    continue
                _k = (_x.get("rule"), _x.get("msg"))
                if _k not in _seen:
                    _seen.add(_k); sus.append(_x)
        r["suspects"] = sus
        # 约束只在「照抄式/旋90」这种逐字读数上跑；描述式是分点列表（"- " 会被当负号）→ 不跑
        _raw = r.get("copy_read") or r.get("rot_read") or ""
        r["constraints"] = SR.check_constraints(_raw)
        r["grade"] = RC.surface_grade_verdict(best, [r.get("hunyuan_read") or ""])

        # 最新逻辑最终状态
        v = r["verdict"]
        if v in ("SEQ_INDEX", "NOISE"):
            r["final"] = "DONE_非标注"
        elif v == "GEOM_CONFLICT":
            r["final"] = "TODO_几何冲突"
        elif sus:
            r["final"] = "TODO_疑点"
        elif cc["status"] == "CONFIRMED":
            r["final"] = "DONE_互补确认"
        elif cc["status"] == "CONFLICT":
            r["final"] = "TODO_互斥"
        else:
            r["final"] = "TODO_未确认"
        stat[r["final"]] += 1

    json.dump({"schema": "Review86/v2", "n": len(rows), "stat": dict(stat), "rows": rows},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("stat:", dict(stat))


if __name__ == "__main__":
    main()
