# -*- coding: utf-8 -*-
"""build_review86_v2.py — 把 86 条的读数合并成「最新逻辑」结果文件（2026-12-15 16:4x，17:3x 加确证）。

输入: out/exp_review86_harness.json（v1: 描述式/旋90/hunyuan）
      out/exp_review86_v2_raw.json（v2: + 照抄式 copy_read）
输出: out/exp_review86_v2.json — 每条带:
      qwen_read / copy_read / rot_read / hunyuan_read
      best_read (描述式→照抄→旋90 第一个断言无红的) / best_src
      fails (best 的 check_reading 结果)
      cc = cross_confirm(best, hunyuan)  {status, token, why}
      constraints = check_constraints(best)
      grade = surface_grade_verdict(best, [hunyuan])
      suspects = confirm_suspects(...) 每条带 status: CONFIRMED_MERGE / REFUTED_TABLE / UNRESOLVED
      final = 最新逻辑的最终状态 (DONE_* / TODO_*)

2026-12-15 17:3x 新增「确证」步（用户：先怀疑→多方面比对→确证/证伪/确证不了记疑点）：
  · CONFIRMED_MERGE（序号连读，如 `245-6.5`=序号24+`5-6.5`）→ 修正读数后在修正读数上重判
  · REFUTED_TABLE（未注公差表跨行/跨单元格误拼）→ 疑点排除，按正常逻辑重判
  · UNRESOLVED → `TODO_疑点`（反馈上游 L5，不当场已完成）
"""
import glob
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
DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
NONDIM = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "non_dimension_86.json")


def load_same_drawing():
    """ctr → 同图全部条目 [{id, token, status}]（确证时做同图比对，旁证用）。"""
    out = {}
    for cp in glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json")):
        ctr = os.path.basename(os.path.dirname(cp))
        try:
            d = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        out[ctr] = [{"id": it.get("id"), "token": it.get("token"),
                     "status": it.get("status")} for it in (d.get("items") or [])]
    return out


def apply_fix(text, fix):
    """把读数里的连读原串换成拆开后的串（如 `245-6.5` → `5-6.5`）。"""
    if not text or not fix:
        return text
    frm, to = fix.get("from"), fix.get("to")
    if frm and frm in text:
        return text.replace(frm, to)
    return text


def main():
    v1 = json.load(open(V1, encoding="utf-8"))["rows"]
    v2 = json.load(open(V2, encoding="utf-8"))
    v2k = {(r["req"], r["id"], r["ctr"]): r for r in v2}
    same_map = load_same_drawing()
    ndmap = {(x["req"], x["id"]): x
             for x in json.load(open(NONDIM, encoding="utf-8"))["rows"]}
    zp = os.path.join(ROOT, "out", "probe_hunyuan_zoom9.json")
    zoom_map = json.load(open(zp, encoding="utf-8")) if os.path.exists(zp) else {}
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
        # qwen 侧：描述式/照抄式/旋90 同属 qwen 家族 → 数字集合取并集（同一个 VLM，多次问）
        qside = "\n".join(x for x in (r.get("qwen_read") or "", r.get("copy_read") or "",
                                       r.get("rot_read") or "") if x)
        cc = SR.cross_confirm(qside, r.get("hunyuan_read") or "", token=r.get("token"))
        r["cc"] = cc
        # 常识/合理性怀疑（先怀疑→确证；只在逐字读数上跑：照抄/旋90/hunyuan）
        #   S5 序号粘连需要**跨通道** ref：查 copy/rot 时以 hunyuan 为参照，查 hunyuan 时以 copy/rot 为参照
        #   （2026-12-15 I0059：qwen 照抄 `1650.6±0.4` vs hunyuan `1 650.6±0.4` —— 两通道不同答案必须警觉）
        sus, _seen = [], set()
        for _f in ("copy_read", "rot_read", "hunyuan_read"):
            if _f == "hunyuan_read":
                _ref = r.get("copy_read") or r.get("rot_read") or ""
            else:
                _ref = r.get("hunyuan_read") or ""
            for _x in SR.sanity_suspects(r.get(_f) or "", ref_text=_ref or None):
                if _x.get("rule") not in ("S1_count_implausible", "S2_tol_ge_nominal",
                                          "S5_seq_glued"):
                    continue
                _k = (_x.get("rule"), _x.get("msg"))
                if _k not in _seen:
                    _seen.add(_k); sus.append(_x)
        # 确证（多方面比对）：跨通道分离 / 图形符号内数字 / 同图旁证 / 未注公差表
        readings = {"describe": r.get("qwen_read") or "", "copy": r.get("copy_read") or "",
                    "rot": r.get("rot_read") or "", "hunyuan": r.get("hunyuan_read") or ""}
        r["suspects"] = SR.confirm_suspects(sus, readings, orig_token=r.get("token"),
                                            same_drawing=same_map.get(r["ctr"]))
        # S1（连读 `910-3.5`）与 S5（粘连 `910`）会命中同一处 → 已有 S1 确证时 S5 不重复列
        if any(s.get("rule", "").startswith("S1") and s.get("status") == "CONFIRMED_MERGE"
               for s in r["suspects"]):
            r["suspects"] = [s for s in r["suspects"]
                             if not (s.get("rule", "").startswith("S5")
                                     and s.get("status") == "CONFIRMED_MERGE")]
        unresolved = [s for s in r["suspects"] if s.get("status") == "UNRESOLVED"]
        merges = [s for s in r["suspects"] if s.get("status") == "CONFIRMED_MERGE"]
        r["merges"] = merges
        r["unresolved"] = unresolved

        # 确证为序号连读 → 修正读数后在修正读数上重跑断言/互补/约束
        fixed = None
        if merges:
            fix = merges[0].get("fix") or {}
            base_src = r.get("copy_read") or ""
            if fix.get("from") and fix["from"] in base_src:
                fixed = apply_fix(base_src, fix)
            elif fix.get("from") and fix["from"] in (r.get("rot_read") or ""):
                fixed = apply_fix(r.get("rot_read"), fix)
            if fixed and not RC.check_reading(fixed):
                r["best_read"] = fixed
                r["best_src"] = (r.get("best_src") or "") + "+确证修正"
                r["best_fails"] = []
                cc = SR.cross_confirm(fixed + "\n" + (r.get("qwen_read") or ""),
                                      r.get("hunyuan_read") or "", token=r.get("token"))
                r["cc"] = cc
                r["fixed_read"] = fixed
        # 约束只在「照抄式/旋90」这种逐字读数上跑；描述式是分点列表（"- " 会被当负号）→ 不跑
        _raw = r.get("fixed_read") or r.get("copy_read") or r.get("rot_read") or ""
        r["constraints"] = SR.check_constraints(_raw)
        r["grade"] = RC.surface_grade_verdict(r["best_read"], [r.get("hunyuan_read") or ""])

        # 900dpi 放大图 hunyuan 复读探针（out/probe_hunyuan_zoom9.json，仅作证据展示）
        if zoom_map:
            r["hunyuan_zoom"] = zoom_map.get(r["id"])
        # 非标注核验表（放大图探针核验）+ 形位框确认
        nd = ndmap.get((r["req"], r["id"]))
        r["non_dim"] = nd
        r["frame"] = None
        v = r["verdict"]
        if (nd is None and cc["status"] != "CONFIRMED"
                and v not in ("SEQ_INDEX", "NOISE", "GEOM_CONFLICT") and not unresolved):
            r["frame"] = SR.frame_confirm(r.get("token"), readings)

        # 最新逻辑最终状态
        # 非标注核验表（逐条放大图人眼核验）优先于互补确认：I0065 token `0` 只是 I0062/I0063 的
        # 下偏差片段，修了 `3+2/0` 归一后 cc 会把它"确认"成 3+2-0 → 仍按核验表判非标注（2026-12-16）
        if v == "GEOM_CONFLICT":
            r["final"] = "TODO_几何冲突"
        elif unresolved:
            r["final"] = "TODO_疑点"
        elif nd:
            r["final"] = "DONE_非标注"
        elif cc["status"] == "CONFIRMED":
            r["final"] = "DONE_互补确认"
        elif cc["status"] == "CONFLICT":
            r["final"] = "TODO_互斥"
        elif merges and fixed:
            # 序号粘连修正后读到真实尺寸（I0059：序号1+650.6 → 650.6±0.4；I0041：29+5.5 → 5.5±0.5）
            # 必须排在 SEQ_INDEX/NOISE 前，否则落「非标注」→ describe 写「不做尺寸描述」与修正读数矛盾
            r["final"] = "DONE_确证修正"
        elif v in ("SEQ_INDEX", "NOISE"):
            r["final"] = "DONE_非标注"
        elif r.get("frame"):
            r["final"] = "DONE_形位框"
        elif nd:
            r["final"] = "DONE_非标注"
        else:
            r["final"] = "TODO_未确认"
        stat[r["final"]] += 1

    json.dump({"schema": "Review86/v2", "n": len(rows), "stat": dict(stat), "rows": rows},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("stat:", dict(stat))


if __name__ == "__main__":
    main()
