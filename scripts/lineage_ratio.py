# -*- coding: utf-8 -*-
"""lineage_ratio — 主线 / 审计 / 工具 的代码占比（方案 §8.5 验收：主线占比 ≥75%）。

为什么要机器算
--------------
"我们把审计侧退役了"这种话没有任何约束力。方案给的是可核对的数：
主线占比由 48% 升至约 80%。所以占比必须能被一条命令复现，否则就是口号。

口径唯一来源是 `config/lineage.json`（哪个模块算哪一侧）。脚本不写 if 判断，
新模块不登记会被列进 `unclassified` 并**计入失败**——不允许"没分类就默认算主线"，
那等于自己给自己调分。

为什么必须递归统计（2026-11-26 v2）
----------------------------------
v1 只扫 `src/*.py`，不递归子目录。后果是：**把代码挪进 `src/mainline/` 就能让它从
分母里消失**——占比瞬间变好看，代码一行没少。这不是理论问题：方案 §8.5 恰好要求
"export_csv 升为 src/mainline/report/"，一挪就触发。

v2 递归扫 `src/` 全树，模块标识用相对路径。另加两条防刷规则：
  1. 同一 basename 出现在两个路径 → 明确告警（防"复制一份到主线目录"）
  2. 未登记模块 → 报错（防"新模块默认算主线"）

用法：
    python scripts/lineage_ratio.py            # 打印 + 与阈值比对（<75% 或未登记 → 退出码 1）
    python scripts/lineage_ratio.py --json out/lineage.json
"""

import argparse
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
CONF = os.path.join(ROOT, "config", "lineage.json")
MIN_MAINLINE = 0.75          # 方案 §8.5 验收信号


def loc_of(path):
    """有效行：去掉空行与纯注释行。否则注释写得越多占比越高，容易被刷。"""
    n = 0
    with io.open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                n += 1
    return n


def iter_modules():
    """递归列 src/ 下的模块 → [(rel_mod, path)]，rel_mod 形如 mainline/report/export_csv。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(SRC):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for fn in sorted(filenames):
            if not fn.endswith(".py") or fn.startswith("_"):
                continue
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, SRC).replace("\\", "/")[:-3]
            out.append((rel, p))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=None)
    ap.add_argument("--min-mainline", type=float, default=MIN_MAINLINE)
    ap.add_argument("--config", default=CONF, help="分类配置（测试注入用）")
    args = ap.parse_args()

    with io.open(args.config, encoding="utf-8") as f:
        conf = json.load(f)

    # 登记表：既接受完整相对路径（mainline/report/export_csv），也接受平铺短名（guards）
    side_of, short_of = {}, {}
    errs = []
    for side in ("mainline", "audit", "tool"):
        for m in conf.get(side) or []:
            key = m.replace("\\", "/")
            if key in side_of:
                errs.append("配置冲突：%s 同时出现在 %s 与 %s" % (key, side_of[key], side))
                continue
            side_of[key] = side
            short_of.setdefault(key.split("/")[-1], []).append(key)

    rows, unclassified, ambiguous = [], [], []
    for rel, path in iter_modules():
        n = loc_of(path)
        side = side_of.get(rel)
        if side is None:
            cands = short_of.get(rel.split("/")[-1]) or []
            if len(cands) == 1:
                side = side_of.get(cands[0])
            elif len(cands) > 1:
                ambiguous.append({"module": rel, "candidates": cands})
                side = "unclassified"
        if side is None:
            unclassified.append({"module": rel, "loc": n})
            side = "unclassified"
        rows.append({"module": rel, "loc": n, "side": side})

    # 防"复制一份到主线目录"：同一份实现只该有一个位置
    same_name = {}
    for r in rows:
        same_name.setdefault(r["module"].split("/")[-1], []).append(r["module"])
    clones = {k: v for k, v in same_name.items() if len(v) > 1}

    tot = {k: 0 for k in ("mainline", "audit", "tool", "unclassified")}
    for r in rows:
        tot[r["side"]] += r["loc"]
    total = sum(tot.values()) or 1
    ratio = tot["mainline"] / float(total)

    print("代码占比（递归扫 src/，有效行=去空行与纯注释）")
    print("%-12s %7s %7s" % ("分类", "LOC", "占比"))
    for k in ("mainline", "audit", "tool", "unclassified"):
        print("%-12s %7d %6.1f%%" % (k, tot[k], tot[k] / float(total) * 100))
    print("%-12s %7d" % ("合计", total))
    print("")
    print("主线占比 %.1f%%（阈值 ≥%.0f%%）%s"
          % (ratio * 100, args.min_mainline * 100,
             "✅" if ratio >= args.min_mainline else "❌"))
    if tot["audit"]:
        top = sorted([r for r in rows if r["side"] == "audit"],
                     key=lambda x: -x["loc"])[:5]
        print("审计侧最大五块：%s" % "、".join("%s %d" % (r["module"], r["loc"])
                                          for r in top))

    if clones:
        print("")
        print("⚠ 同名模块出现在多个路径（确认不是两份实现）：")
        for k, v in sorted(clones.items()):
            print("   %-18s %s" % (k, " / ".join(v)))
    if unclassified:
        print("")
        print("❌ 未分类模块 %d 个（新模块必须在 config/lineage.json 登记）：" %
              len(unclassified))
        for u in sorted(unclassified, key=lambda x: -x["loc"]):
            print("   %-34s %5d 行" % (u["module"], u["loc"]))
    for e in errs:
        print("❌ %s" % e)

    if args.json:
        os.makedirs(os.path.dirname(args.json), exist_ok=True)
        with io.open(args.json, "w", encoding="utf-8") as f:
            json.dump({"schema": "Lineage/2", "rows": rows, "totals": tot,
                       "total": total, "mainline_ratio": round(ratio, 4),
                       "min_mainline": args.min_mainline,
                       "unclassified": unclassified,
                       "ambiguous": ambiguous,
                       "duplicate_basenames": clones,
                       "config_errors": errs}, f, ensure_ascii=False, indent=1)
        print("清单：%s" % args.json)

    ok = (ratio >= args.min_mainline) and not unclassified and not errs
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
