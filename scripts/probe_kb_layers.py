# -*- coding: utf-8 -*-
"""probe_kb_layers.py —— 知识库在各层的作用探针。

回答一个问题：把「判域/判符号/认表格」这类**语义判定**从硬编码正则换到知识库，
到底能改善多少？用全批真实 token 量，不猜。

用法：
    python scripts/probe_kb_layers.py
"""
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import crosscheck            # noqa: E402  互证层的 domain_of
import kb                    # noqa: E402

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def load_tokens():
    """全批所有契约的去重 token。"""
    toks = set()
    for cp in glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json")):
        try:
            d = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        for it in d.get("items") or []:
            t = (it.get("token") or "").strip()
            if t:
                toks.add(t)
    return sorted(toks)


def main():
    K = kb.get_kb()
    st = K.stats()
    print("知识库：符号 %d / 画法 %d / 正文 %d = %d 条"
          % (st["symbols"], st["conventions"], st["reserve"], st["total"]))
    print()

    toks = load_tokens()
    print("全批去重 token：%d 条" % len(toks))
    print()

    # ---- ① 判域：旧（纯正则）vs 新（先问知识库再走正则）----
    def old_domain(t):
        for name, pat in crosscheck._DOMAIN_PATTERNS:
            if pat.match(t):
                return name
        return "other"

    changed = []
    for t in toks:
        o, n = old_domain(t), crosscheck.domain_of(t)
        if o != n:
            changed.append((t, o, n))
    print("=== ① 判域：纯正则 vs 知识库优先 ===")
    print("  全批去重 token %d，判域变化 **%d 条（%.1f%%）**"
          % (len(toks), len(changed), len(changed) / max(1, len(toks)) * 100))
    from collections import Counter
    print("  变化类型:", dict(Counter("%s→%s" % (o, n) for _, o, n in changed)))
    print()
    for t, o, n in changed[:12]:
        print("    %-26r %s → %s" % (t[:26], o, n))
    print()

    # ---- ② 符号：知识库能认多少种形位符号 ----
    print("=== ② 符号覆盖 ===")
    gt = K.symbols("geometric_tolerance")
    syms = set()
    for s in gt:
        for k in [s.get("canonical")] + list(s.get("aliases") or []):
            if k:
                syms.add(k)
    print("  知识库形位符号种类: %d" % len(syms))
    import symbol_channel
    hard = set(symbol_channel.SYMBOLS)
    print("  symbol_channel 硬编码: %d" % len(hard))
    print("  硬编码有、知识库没有: %s" % (hard - syms or "无"))
    print("  知识库有、硬编码没有: %s" % ("".join(sorted(syms - hard)) or "无"))
    # 含义冲突
    conflict = []
    for k in sorted(hard & syms):
        cn_kb = next((s.get("cn_name") for s in gt
                      if k == s.get("canonical") or k in (s.get("aliases") or [])), None)
        if cn_kb and cn_kb != symbol_channel.SYMBOLS[k]:
            conflict.append((k, symbol_channel.SYMBOLS[k], cn_kb))
    print("  **含义冲突: %d 处**" % len(conflict))
    for k, a, b in conflict:
        print("    %s  硬编码=「%s」 vs 知识库=「%s」" % (k, a, b))
    print()

    # ---- ③ 表结构：L3 该认的表格列头 ----
    print("=== ③ L3 表格：reserve 里的表格条目 ===")
    res = K._reserve or {}
    tabs = [v for v in res.values() if str(v.get("item", "")).startswith("表")]
    print("  reserve 里表条目: %d 张" % len(tabs))
    print("  示例: %s" % "、".join(str(v.get("title"))[:12] for v in tabs[:6]))
    print()

    # ---- ④ 性能：如果每层都查，代价多大 ----
    import time
    N = 5000
    t0 = time.perf_counter()
    for i in range(N):
        K.explain("⊕0.8 A B(M) C(M)")
    dt = (time.perf_counter() - t0) / N * 1000
    print("=== ④ 性能 ===")
    print("  explain 单次 %.3f ms → 全批 %d 条 token 各查一次 = %.1f s"
          % (dt, len(toks), dt * len(toks) / 1000))


if __name__ == "__main__":
    main()
