# -*- coding: utf-8 -*-
"""recompute_contract_semantics.py —— 存量契约的 semantics 字段按新知识库刷新。

## 为什么需要

`semantics` 字段是 output_contract 在生契约时算的。知识库/解释逻辑更新后
（2026-12-14：职责边界闸 + 5 处 explain 修复 + 符号表单一数据源），
**存量契约里的 semantics 还是旧版**：

  · `M6` 还写着「symbol=M、nominal=6」（螺纹被当成尺寸）
  · `Ra3.2` 还写着「半径 R3.2」
  · `▱0.5` 还写着「其他」
  · `2026-08-17` 还写着「尺寸 2026 带公差 -08」

重跑链路要 88 分钟（VLM）。但 semantics 是**纯函数**（token → 解释），
不需要重新读图 —— 直接按 token 重算、写回即可，几秒钟。

## 纪律

· 只改 `semantics` 一个字段，**不碰** items 数量 / domain / status / review；
· 写盘前逐条 diff，把变化列出来（--dry 只看不改）。
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    import importlib
    import output_contract as OC
    importlib.reload(OC)                # 确保用最新 explain

    files = sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json")))
    n_items = n_changed = 0
    samples = []
    per_ctr = []

    for p in files:
        ctr = os.path.basename(os.path.dirname(p))
        req = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(p))))
        d = json.load(open(p, encoding="utf-8"))
        its = d.get("items") or []
        changed = 0
        for it in its:
            n_items += 1
            old = it.get("semantics")
            # 不走「复用上游已挂」的分支：这里就是要重算
            it.pop("semantics", None)
            OC._SEM_CACHE.clear()
            new = OC._semantics_of(it)
            it["semantics"] = new
            if json.dumps(old, ensure_ascii=False, sort_keys=True) != \
               json.dumps(new, ensure_ascii=False, sort_keys=True):
                changed += 1
                if len(samples) < 20:
                    samples.append((req[:10], (it.get("token") or "")[:20],
                                    (old or {}).get("kind"), (new or {}).get("kind"),
                                    (new or {}).get("explain") or ""))
        n_changed += changed
        per_ctr.append((req[:12], ctr[:30], len(its), changed))
        if changed and not a.dry:
            json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False)

    for req, ctr, n, c in per_ctr:
        print("  %-12s %-34s %3d 条, semantics 改 %d" % (req, ctr[:30], n, c))
    print("\n契约 %d 份 / items %d / semantics 变化 %d" % (len(files), n_items, n_changed))
    if samples:
        print("\n变化样例:")
        for req, tok, ok, nk, ex in samples[:14]:
            print("  [%s] %-18r %s → %s" % (req, tok, ok, nk))
            print("       %s" % ex[:76])


if __name__ == "__main__":
    main()
