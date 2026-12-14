# -*- coding: utf-8 -*-
"""把 tol_tables / tol_conform 按当前代码重算并**写回契约**。

## 为什么必须做

2026-12-14 的全批量是 00:07 启动的进程跑的，而 `parse_half` 的修复在 01:05 才提交。
D-23 记过这条：**运行中的 Python 不会加载新代码**。
结果是契约里 `5>` 这一档的 lo/hi 仍是 None，于是所有 ≤5 的尺寸全被记成 out_of_range：

  10 L97    checked 10 / oor 5   → 修复后应为 checked 22 / oor 3
  2 M50     checked 10 / oor 5   → 15 / 4
  5 H67A    checked 35 / oor 12  → 35 / 0
  9 761外管  checked 15 / oor 7   → 20 / 2

契约里挂着过时数字，谁看都会误判"这需求公差问题很多"。重跑全批要 88 分钟，
而这两个字段是**纯后处理**：用当前 `range_table.parse_half` 补档 + `tol_conform.check` 重算，
不需要重新读图、不需要 VLM。

## 只改什么

  ① `extra.tol_tables[*].entries[*]`：单边档补 lo/hi/lo_open/hi_open
  ② `extra.tol_conform`：整体替换为重算结果

**不动** items / review_queue / aux_queue / metrics / counts —— 那些是识别结果，与本修复无关。

## 用法

  python scripts/fix_tol_conform.py --dry     # 只看差异
  python scripts/fix_tol_conform.py           # 写回
"""
import argparse
import copy
import glob
import json
import os
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, os.path.join(ROOT, "src"))
import range_table   # noqa: E402
import tol_conform   # noqa: E402

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def patch_halves(entries):
    """单边档（`5>` / `1000>`）补成带 lo/hi 的整档。返回补了几档。"""
    n = 0
    for e in entries or []:
        if e.get("lo") is not None and e.get("hi") is not None:
            continue
        h = range_table.parse_half(e.get("range") or "")
        if not h:
            continue
        if h["half"] == "upper":
            e.update(lo=0.0, hi=float(h["bound"]), lo_open=True, hi_open=False)
        else:
            e.update(lo=float(h["bound"]), hi=1e9, lo_open=False, hi_open=True)
        n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--demand", default=None, help="只处理某个需求（目录名）")
    a = ap.parse_args()

    pat = os.path.join(DEMAND_ROOT, a.demand or "*", "解析", "*", "contract.json")
    files = sorted(glob.glob(pat))
    if not files:
        print("没找到契约")
        return 1

    print("%-12s %-30s %-22s %-22s %s" % ("需求", "契约", "修复前 checked/oor", "修复后 checked/oor", "补档"))
    print("-" * 105)
    changed = 0
    for p in files:
        d = json.load(open(p, encoding="utf-8"))
        extra = d.get("extra") or {}
        tts = extra.get("tol_tables") or []
        before = extra.get("tol_conform") or {}
        if not tts:
            continue
        req = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(p))))
        name = os.path.basename(os.path.dirname(p))

        tts2 = copy.deepcopy(tts)
        n_patch = 0
        for t in tts2:
            n_patch += patch_halves(t.get("entries"))
        after = tol_conform.check(d.get("items") or [], tts2)

        b = (before.get("checked"), before.get("out_of_range"))
        af = (after.get("checked"), after.get("out_of_range"))
        print("%-12s %-30s %-22s %-22s %d" % (req[:12], name[:30], "%s/%s" % b, "%s/%s" % af, n_patch))

        if a.dry:
            continue
        d.setdefault("extra", {})["tol_tables"] = tts2
        d["extra"]["tol_conform"] = after
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        changed += 1

    if a.dry:
        print("\n[dry] 未写回。去掉 --dry 执行写回。")
    else:
        print("\n已写回 %d 份契约（只改 extra.tol_tables / extra.tol_conform）" % changed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
