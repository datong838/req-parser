# -*- coding: utf-8 -*-
"""recompute_explain.py —— 不重读图，只把语义单元的「解释」按新知识库重算。

## 为什么需要

`build_semantic_units.py` 跑全量要 1 小时（VLM），但它落盘的 `semantic_units.json`
里**已经存了 VLM 的整体读数 `read`**。知识库/解释逻辑更新后（职责边界闸、
5 处 explain 修复），重算解释不需要再调模型 —— 只要把同样的 `read`
用新 explain 重新解释一遍。

用法：
    python scripts/recompute_explain.py            # 全部
    python scripts/recompute_explain.py --dry      # 只看变化不改
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import kb                    # noqa: E402
import semantic_unit as SU   # noqa: E402

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只看变化，不写盘")
    a = ap.parse_args()

    K = kb.get_kb()
    files = sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "semantic_units.json")))
    n_units = n_changed = 0
    changes = []

    for p in files:
        ctr = os.path.dirname(p)
        cp = os.path.join(ctr, "contract.json")
        if not os.path.exists(cp):
            continue
        contract = json.load(open(cp, encoding="utf-8"))
        items = contract.get("items") or []
        units = SU.build_units(items)          # 重建，拿到 member 对象
        by_key = {",".join(it.get("id") or "" for it in u["members"]): u for u in units}

        su = json.load(open(p, encoding="utf-8"))
        changed = 0
        for rec in su.get("units") or []:
            n_units += 1
            key = ",".join(rec.get("members") or [])
            u = by_key.get(key)
            if not u:
                continue
            old_exp = rec.get("explain")
            new = SU.explain_unit(u, K, read_text=rec.get("read"))
            if new.get("explain") != old_exp or new.get("kind") != rec.get("kind"):
                changed += 1
                if len(changes) < 25:
                    changes.append((key[:34], old_exp, new.get("explain"), new.get("kind")))
            rec["kind"] = new.get("kind")
            rec["explain"] = new.get("explain")
            rec["frame"] = new.get("frame")
            rec["dims"] = new.get("dims")
            rec["complete"] = new.get("complete")
        n_changed += changed
        if changed and not a.dry:
            json.dump(su, open(p, "w", encoding="utf-8"), ensure_ascii=False)
        print("  %-46s %3d 单元, 改 %d" % (os.path.basename(ctr)[:46], len(su.get("units") or []), changed))

    print("\n总单元 %d，解释变化 %d" % (n_units, n_changed))
    if changes:
        print("\n变化样例:")
        for k, o, n, kind in changes[:12]:
            print("  [%s] %s" % (kind or "", k))
            print("    旧: %s" % (o or "")[:64])
            print("    新: %s" % (n or "")[:64])


if __name__ == "__main__":
    main()
