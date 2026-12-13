# -*- coding: utf-8 -*-
"""探针：用修复后的逻辑重算各契约的 tol_conform，看 out_of_range 变化。

背景：当前正在跑的全批用的是修复前的 range_table（进程 00:07 启动，修复 01:05），
所以契约里 `5>` 档 lo/hi 仍是 None，≤5 的尺寸全被记成 out_of_range。

本脚本**只重算、不写回契约**：
  1. 读契约的 extra.tol_tables（已有结构，只补 `5>` 的 lo/hi）
  2. 用当前代码的 tol_conform.check() 重算
  3. 并排输出「修复前 / 修复后」

为什么不重跑链路：parse_half 在 range_table 的 PDF 阶段，pdf 阶段要 12 分钟/需求。
这里补 lo/hi 等价于链路修复后的效果，可用作验收依据。
"""
import copy
import glob
import json
import os
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, os.path.join(ROOT, "src"))
import tol_conform  # noqa: E402
import range_table  # noqa: E402

DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def patch_halves(entries):
    """把单边档（`5>` / `1000>`）补成带 lo/hi 的整档，复刻 parse_half 的修法。"""
    n = 0
    for e in entries:
        if e.get("lo") is not None and e.get("hi") is not None:
            continue
        half = range_table.parse_half(e.get("range") or "")
        if not half:
            continue
        if half["half"] == "upper":
            e.update(lo=0.0, hi=half["bound"], lo_open=True, hi_open=False)
        else:
            e.update(lo=half["bound"], hi=1e9, lo_open=False, hi_open=True)
        n += 1
    return n


def main():
    rows = []
    for p in sorted(glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json"))):
        if os.sep + "p1" + os.sep in p:
            continue
        d = json.load(open(p, encoding="utf-8"))
        tts = (d.get("extra") or {}).get("tol_tables") or []
        if not tts:
            continue
        before = (d.get("extra") or {}).get("tol_conform") or {}
        fixed = copy.deepcopy(tts)
        patched = sum(patch_halves(t.get("entries") or []) for t in fixed)
        r = tol_conform.check(d["items"], fixed)
        req = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(p))))
        rows.append({
            "contract": d.get("source", {}).get("file") or req,
            "demand": req,
            "halves_patched": patched,
            "before": {k: before.get(k) for k in ("checked", "exact", "tighter", "suspect", "out_of_range")},
            "after": {k: r[k] for k in ("checked", "exact", "tighter", "suspect", "out_of_range")},
            "oor_detail": [{"token": x["token"], "nominal": x["nominal"]}
                           for x in (r.get("out_of_range_detail") or [])],
        })

    print("%-22s %-5s %-28s %s" % ("契约", "补档", "修复前 chk/exa/tig/sus/oor", "修复后"))
    for x in rows:
        b, a = x["before"], x["after"]
        print("%-22s %-5d %-28s %s" % (
            x["demand"][:20], x["halves_patched"],
            "%s/%s/%s/%s/%s" % (b["checked"], b["exact"], b["tighter"], b["suspect"], b["out_of_range"]),
            "%s/%s/%s/%s/%s" % (a["checked"], a["exact"], a["tighter"], a["suspect"], a["out_of_range"])))

    tb = sum(x["before"]["out_of_range"] or 0 for x in rows)
    ta = sum(x["after"]["out_of_range"] or 0 for x in rows)
    eb = sum(x["before"]["exact"] or 0 for x in rows)
    ea = sum(x["after"]["exact"] or 0 for x in rows)
    print("\nout_of_range 合计 %d → %d ；exact 合计 %d → %d" % (tb, ta, eb, ea))
    print("\n剩余 out_of_range 明细：")
    for x in rows:
        for o in x["oor_detail"]:
            print("   %-18s %-12s nominal=%s" % (x["demand"][:16], o["token"][:12], o["nominal"]))

    out = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "tol_recheck.json")
    json.dump({"note": "纯探针：补单边档后重算 tol_conform，未写回契约",
               "rows": rows}, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n写入", out)


if __name__ == "__main__":
    main()
