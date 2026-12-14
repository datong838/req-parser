# -*- coding: utf-8 -*-
"""知识库接入的健壮性测试（2026-12-14）。

针对这一次「把知识库接进各层」的改动，测四类容易出事的地方：

  ① 异常输入：非字符串 / None / 超长 / 控制字符 / 超大数字 —— 都能崩链路
  ② 兜底：知识库不可用时，各层必须用内置表继续跑（不能停摆）
  ③ 确定性：同一 token 两次结果一致（缓存不能污染）
  ④ 性能护栏：超长输入不许正则回溯（实测 5000 位数字曾 156ms）
  ⑤ 边界不动摇：职责边界闸/符号表/判域的关键行为回归
"""
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import kb as KB                        # noqa: E402
import crosscheck as CC                # noqa: E402
import symbol_channel as SC            # noqa: E402
from kb import semantic as SEMANTIC    # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  ❌ %-46s %s" % (name, detail if detail is not None else ""))


def main():
    k = KB.get_kb()

    # ---------------- ① 异常输入：不崩 ----------------
    # `explain(123)` 曾抛 AttributeError（进到 strip 时 int 没有这方法）。
    # 契约 token 偶尔混进非字符串，崩一处会让整份契约生不出来。
    BAD_INPUTS = [None, "", "   ", "\n\t", 123, 0, [1, 2], {"a": 1}, True, False,
                  1.5, b"bytes", "\x00\x01", "😀"]
    crashes = []
    for x in BAD_INPUTS:
        for fn, label in ((k.explain, "explain"), (SEMANTIC.parse_frame, "parse_frame"),
                          (SEMANTIC.parse_frame_loose, "loose"),
                          (CC.domain_of, "domain_of"), (SC.parse_vlm_form, "parse_vlm_form")):
            try:
                fn(x)
            except Exception as e:
                crashes.append((label, repr(x)[:20], type(e).__name__))
    check("异常输入不崩", not crashes, crashes[:4])

    # 超长输入：不许慢，也不许崩
    t0 = time.perf_counter()
    for big in ("1" * 5000, "A" * 5000, "±" * 2000, "⊕" * 2000, "(" * 500):
        k.explain(big)
    dt = (time.perf_counter() - t0) * 1000
    check("超长输入不触发回溯（<100ms）", dt < 100, "%.0f ms" % dt)

    # 真实长 token（934 字符英文技术要求）不能崩、要判成文字
    long_txt = ("Bore a hole approximately 7mm in diameter at the center of a 100 x 100"
                " plate. " * 12)
    r = k.explain(long_txt)
    check("长英文技术要求判文字/说明", r["kind"] == "文字/说明", r["kind"])

    # ---------------- ② 兜底：KB 不可用时各层继续跑 ----------------
    # 每一处从知识库取符号表的地方都必须有内置兜底 —— 库缺失不能让链路停摆。
    _orig = KB.get_kb
    try:
        KB.get_kb = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("模拟库缺失"))
        import importlib
        import container_sym as CS
        import tol_conform as TC
        import lexicon as LX
        import symbol_refill as SR
        ok = True
        for mod in (CS, TC, LX, SR, CC):
            try:
                importlib.reload(mod)
            except Exception:
                ok = False
        check("KB 不可用时各模块仍能加载", ok)
        # 回了兜底表，不是空
        check("container_sym 兜底非空", len(CS._FORM_CHARS) >= 8, len(CS._FORM_CHARS))
        check("tol_conform 兜底非空", len(TC._FORM_CHARS) >= 8, len(TC._FORM_CHARS))
        check("lexicon 兜底非空", len(LX.GT_SYMBOLS) >= 10, len(LX.GT_SYMBOLS))
        check("symbol_refill 兜底非空", len(SR.SHAPE_MAP) >= 7, len(SR.SHAPE_MAP))
        # 判域退化到形态正则，不抛异常
        d = CC.domain_of("⊕0.2 A B(M)")
        check("KB 不可用时 domain_of 不崩", d in ("symbol", "other"), d)
        # 契约侧：只记 error，不影响生成
        import output_contract as OC
        OC._SEM_CACHE.clear()
        rr = OC._semantics_of({"token": "⊕0.2 A B(M)", "bbox": [0, 0, 2, 2], "page": 1,
                               "sources": [], "votes": {}, "conf": 1.0,
                               "status": "ACCEPT", "domain": "symbol"})
        check("KB 不可用时 _semantics_of 只记 error",
              isinstance(rr, dict) and ("error" in rr or "kind" in rr), rr)
    finally:
        KB.get_kb = _orig
        # 恢复模块状态（换回真 KB）
        import importlib
        for modname in ("container_sym", "tol_conform", "lexicon",
                        "symbol_refill", "crosscheck"):
            importlib.reload(sys.modules["src.%s" % modname] if ("src.%s" % modname) in sys.modules
                             else importlib.import_module(modname))

    # ---------------- ③ 确定性 / 缓存不污染 ----------------
    import json
    SAMPLE = ["⊕0.2 A B(M) C(M)", "▱0.5", "Ra3.2", "M6", "C1", "R23",
              "880±0.5", "2026-08-17", "13201-0137-A", "外管(L)", "10"]
    bad = []
    for t in SAMPLE:
        a = json.dumps(k.explain(t), ensure_ascii=False, sort_keys=True)
        b = json.dumps(k.explain(t), ensure_ascii=False, sort_keys=True)
        if a != b:
            bad.append(t)
    check("同一 token 两次解释一致", not bad, bad)
    # 判域缓存一致（_KB_DOMAIN_CACHE 不能串值）
    bad2 = [t for t in SAMPLE if CC.domain_of(t) != CC.domain_of(t)]
    check("domain_of 多次调用一致", not bad2, bad2)

    # ---------------- ③b 并发：缓存/单例不能串值 ----------------
    # explain 有 `_SEM_CACHE` 之类的进程内缓存；多线程同时写不能把
    # 一个 token 的结果串到另一个 token 上。
    from concurrent.futures import ThreadPoolExecutor
    from collections import defaultdict

    def _work(i):
        t = SAMPLE[i % len(SAMPLE)]
        return json.dumps(k.explain(t), ensure_ascii=False, sort_keys=True) + "|" + CC.domain_of(t)

    with ThreadPoolExecutor(max_workers=8) as ex:
        outs = list(ex.map(_work, range(2000)))
    by_tok = defaultdict(set)
    for i, o in enumerate(outs):
        by_tok[SAMPLE[i % len(SAMPLE)]].add(o)
    mixed = [t for t, v in by_tok.items() if len(v) > 1]
    check("并发 2000 次同 token 结果一致", not mixed, mixed[:3])

    # ---------------- ④ 性能护栏 ----------------
    t0 = time.perf_counter()
    for _ in range(5000):
        k.explain("⊕0.8 A B(M) C(M)")
    per = (time.perf_counter() - t0) / 5000 * 1000
    check("explain 单次 < 0.5 ms（含缓存）", per < 0.5, "%.3f ms" % per)

    # 单例是同一对象（不重复加载）
    check("get_kb 单例幂等", KB.get_kb() is KB.get_kb())

    # ---------------- ⑤ 关键行为回归（这几条是 2026-12-14 修的）----------------
    REG = [
        ("▱0.5", "kind", "形位公差框"),
        ("Ra3.2", "kind", "表面结构标注"),
        ("R23", "kind", "半径标注"),
        ("M6", "kind", "螺纹标记"),
        ("0.2M", "kind", "形位公差值（含材料条件）"),
        ("2026-08-17", "kind", "其他"),
        ("13201-0137-A", "kind", "其他"),
        ("外管(L)", "kind", "文字/说明"),
    ]
    for t, _k, want in REG:
        got = (k.explain(t) or {}).get("kind")
        check("回归 explain(%r) → %s" % (t, want), got == want, got)

    DOM = [("⊕0.2 A B(M) C(M)", "symbol"), ("▱0.5", "symbol"), ("3-∅2.6±0.1", "dimension"),
           ("±0.2", "tolerance"), ("2026-08-17", "date"), ("B1", "dimension"),
           ("外管(L)", "text"), ("CM", "label")]
    for t, want in DOM:
        got = CC.domain_of(t)
        check("回归 domain_of(%r) → %s" % (t, want), got == want, got)

    print("KB_ROBUSTNESS TEST %d/%d" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
