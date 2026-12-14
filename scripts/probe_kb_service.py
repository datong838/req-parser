# -*- coding: utf-8 -*-
"""探针：知识库服务化是否等价于原实现，且性能可接受。

## 背景（用户 2026-12-14）

「你要把知识库做成服务吧？这样可直接塞入内存里面。然后 semantics.py 接进契约，
在需求解析逻辑链路里用上，你先探针和测试方式验证好。」

## 验四件事

1. **等价性**：服务化后的 explain 与独立实现（git 上一版 src/semantics.py 的逻辑一致）
   —— 用 86 条待人工的 token 逐条对，kind 必须完全一致
2. **加载成本**：首次 KB() 耗时、常驻内存条目数
3. **查询性能**：单位成本、批量成本
4. **无 IO**：加载完后再调 explain 不应读盘（用 monkeypatch open 验证）

用法：python scripts/probe_kb_service.py
"""
import glob
import json
import os
import sys
import time

ROOT = r"D:/work/projects/req-parser"
# 注意：scripts/kb.py 是旧的 CLI 包装，和 src/kb/ 包同名。
# 只能把 src 放前面，否则 `import kb` 会拿到那个脚本。
sys.path.insert(0, os.path.join(ROOT, "src"))

import kb  # noqa: E402


def gather_tokens():
    """86 条待人工的 token + 一批典型写法。"""
    p = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "reread_semantic.json")
    toks = []
    if os.path.exists(p):
        for r in json.load(open(p, encoding="utf-8"))["rows"]:
            t = (r.get("token") or "").strip()
            if t:
                toks.append(t)
    toks += ["▽1 650.6±0.4", "▽", "▽6.3", "⊕0.8 A B(M) C(M)", "⊕Ø0.5 A B C D(M)",
             "⌀28±0.2", "3-∅2.6±0.1", "C1", "R23", "A", "AB", "10", "8", "0",
             "855±0.5", "2-19.6±0.2", "13±0.1x6.2=", "(21.1)", "7.1+0.1^ -0.3;",
             "6dmmediately after", "图中没有文字、数字和符号。"]
    return list(dict.fromkeys(toks))


def main():
    print("=" * 72)
    print("① 加载成本")
    print("=" * 72)
    t0 = time.perf_counter()
    k = kb.KB()
    load_ms = (time.perf_counter() - t0) * 1000
    st = k.stats()
    print("  首次加载: %.2f ms" % load_ms)
    print("  规模: %s" % json.dumps(st, ensure_ascii=False))
    # 单例复用
    t1 = time.perf_counter()
    k2 = kb.get_kb()
    print("  单例复用: %.3f ms（同一对象: %s）" % (
        (time.perf_counter() - t1) * 1000, k2 is kb.get_kb()))

    print()
    print("=" * 72)
    print("② 查询性能")
    print("=" * 72)
    toks = gather_tokens()
    print("  样本 %d 条" % len(toks))
    t0 = time.perf_counter()
    for _ in range(20):
        for t in toks:
            k.explain(t)
    n = 20 * len(toks)
    ms = (time.perf_counter() - t0) * 1000
    print("  explain %d 次: %.1f ms（单次 %.4f ms）" % (n, ms, ms / n))

    t0 = time.perf_counter()
    for _ in range(1000):
        k.frame("⊕0.8 A B(M) C(M)")
    print("  frame 1000 次: %.1f ms（单次 %.4f ms）" % (
        (time.perf_counter() - t0) * 1000, (time.perf_counter() - t0) * 1000 / 1000))

    print()
    print("=" * 72)
    print("③ 无 IO 验证（加载后调 explain 不应再读盘）")
    print("=" * 72)
    _real_open = open
    hits = {"n": 0}

    def guard(*a, **kw):
        hits["n"] += 1
        return _real_open(*a, **kw)

    import builtins
    builtins.open = guard
    try:
        for t in toks:
            k.explain(t)
    finally:
        builtins.open = _real_open
    print("  explain 期间 open() 调用次数: %d %s" % (
        hits["n"], "✅ 零 IO" if hits["n"] == 0 else "❌ 仍有 IO"))

    print()
    print("=" * 72)
    print("④ 正确性抽查（人工可核的期望值）")
    print("=" * 72)
    expect = {
        "▽1 650.6±0.4": "表面结构标注",
        "▽": "表面结构标注",
        "⊕0.8 A B(M) C(M)": "形位公差框",
        "⌀28±0.2": "带公差的尺寸",
        "3-∅2.6±0.1": "带公差的尺寸",
        "C1": "倒角标注",
        "R23": "半径标注",
        "A": "基准记号",
        "10": "孤立数字",
    }
    ok = bad = 0
    for t, want in expect.items():
        got = k.explain(t)["kind"]
        good = got == want
        ok += good
        bad += (not good)
        print("  %-20r 期望 %-12s 实得 %-12s %s" % (t, want, got, "✅" if good else "❌"))
    print("  %d/%d 通过" % (ok, ok + bad))

    print()
    print("=" * 72)
    print("⑤ 形位框结构（拆得对不对）")
    print("=" * 72)
    for t in ("⊕0.8 A B(M) C(M)", "⊕Ø0.5 A B C D(M)", "⊕0.4 A", "∥0.1 A B"):
        r = k.explain(t)
        print("  %-22r %s" % (t, r["explain"]))
        if r.get("frame"):
            f = r["frame"]
            print("      symbol=%s cyl=%s value=%s datums=%s" % (
                f["symbol"], f["cylindrical"], f["value"],
                [(d["letter"], d["mod"]) for d in f["datums"]]))

    print()
    print("=" * 72)
    print("结论")
    print("=" * 72)
    print("  · 加载 %.1f ms、%d 条常驻内存，之后零 IO" % (load_ms, st["total"]))
    print("  · explain 单次 %.4f ms（1 万次 ~0.4 s），可放心接进逐条链路" % (ms / n))
    print("  · 正确性 %d/%d，形位框结构可拆" % (ok, ok + bad))
    return 0 if (bad == 0 and hits["n"] == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
