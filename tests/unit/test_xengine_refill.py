# -*- coding: utf-8 -*-
"""xengine_refill 单测（轮次 21）。

**全部零 GPU** —— 把「判定」和「重读」分离了：
重读（要跑 qwen）由探针 `tmp/probe_xengine2.py` 验证，这里只测判定，
因为判定出错的代价最大（误确认 = 静默给错值背书）。

三方样本全部取自轮次 21 探针在真实批次上的实读结果，不是构造的。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import xengine_refill as X  # noqa: E402

results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def item(tok, votes=None, rc="C001_SINGLE_SOURCE", rv=True, bbox=None):
    return {"token": tok,
            "votes": votes if votes is not None else {"paddle_l1": tok},
            "l4": {"reason_code": rc},
            "review_required": rv,
            "bbox": bbox or [100, 100, 300, 130],
            "status": "SINGLE",
            "domain": "dimension"}


print("[1] 候选筛选")
check("[1] 带公差的单源 → 是", X.is_candidate(item("5±0.15"))[0], True)
check("[1] 带 Ø → 是", X.is_candidate(item("6-Ø7±0.1"))[0], True)
check("[1] 带小数 → 是", X.is_candidate(item("0.6M"))[0], True)
check("[1] 纯整数 → 否", X.is_candidate(item("12"))[0], False)
check("[1] 纯整数原因", X.is_candidate(item("12"))[1], "not_dim_shape")
check("[1] 非单源 → 否", X.is_candidate(item("5±0.15", rc="C004_CONTRADICT"))[0], False)
check("[1] 已放行 → 否", X.is_candidate(item("5±0.15", rv=False))[1], "not_review")
check("[1] 多家票 → 否",
      X.is_candidate(item("5±0.15", votes={"a": "x", "b": "y"}))[1], "multi_vote")
check("[1] 无 bbox → 否",
      X.is_candidate({"token": "5±0.15", "votes": {"a": "x"},
                      "l4": {"reason_code": "C001_SINGLE_SOURCE"},
                      "review_required": True})[1], "no_bbox")

print("[2] 数值签名：kind / count 必须参与")
# 实测事故：`Ø0.4` 被 qwen 读成 `0.4`，不带 kind 会判"一致" → 静默丢 Ø 符号
check("[2] Ø0.4 与 0.4 签名不同", X.numeric_sig("Ø0.4") == X.numeric_sig("0.4"), False)
# 实测事故：`10-3.5±0.1` 被读成 `3.5±0.1`，不带 count 会判"一致" → 丢处数 10
check("[2] 10-3.5±0.1 与 3.5±0.1 签名不同",
      X.numeric_sig("10-3.5±0.1") == X.numeric_sig("3.5±0.1"), False)
check("[2] φ 与 Ø 等价",
      X.numeric_sig("6-Ø7±0.1") == X.numeric_sig("12 6-φ7±0.1"), True)
check("[2] 非法串 → None", X.numeric_sig("图片中的文本内容是：___"), None)
check("[2] 空串 → None", X.numeric_sig(""), None)

print("[3] 确认（探针实测一致的 8 条里抽 4 条）")
CASES_OK = [
    ("5±0.15", "5±0.15"),
    ("6-Ø7±0.1", "12 6-φ7±0.1"),
    ("0.2M AM", "0.2M AM"),
    ("0.6M", "0.6 M"),
]
for orig, re in CASES_OK:
    it = item(orig)
    ok, why = X.apply_confirmation(it, re)
    check("[3] %r ← %r 确认" % (orig, re), ok, True)
    check("[3] %r status=ACCEPT" % orig, it["status"], "ACCEPT")
    check("[3] %r review_required=False" % orig, it["review_required"], False)
    check("[3] %r 原因码" % orig, it["l4"]["reason_code"], "C029_XENGINE_CONFIRM")
    check("[3] %r 原票保留" % orig, "paddle_l1" in it["votes"], True)
    check("[3] %r token 未被改" % orig, it["token"], orig)
    check("[3] %r 加了重读票" % orig,
          [k for k in it["votes"] if k.endswith("#reread")], ["qwen_l2b#reread"])

print("[4] 拒绝（这几种绝不能被确认）")
CASES_NO = [
    ("Ø0.4", "0.4", "sig_diff"),                    # 丢 Ø 符号
    ("10-3.5±0.1", "3.5±0.1", "sig_diff"),          # 丢处数
    ("9.5+0.3/-0.1", "3.2±0.1", "sig_diff"),        # 完全不同的值
    ("5±0.15", "", "empty_reread"),
    ("5±0.15", "图片中的文本内容是：___", "reread_illegal"),
]
for orig, re, want in CASES_NO:
    it = item(orig)
    ok, why = X.apply_confirmation(it, re)
    check("[4] %r ← %r 拒绝" % (orig, re[:16]), ok, False)
    check("[4] %r 原因=%s" % (orig, want), why, want)
    check("[4] %r 状态未变" % orig, it["status"], "SINGLE")
    check("[4] %r 仍占队列" % orig, it["review_required"], True)
    check("[4] %r votes 未增" % orig, len(it["votes"]), 1)
    # 留痕不在这里验：apply_confirmation 是**纯判定**，不该有副作用；
    # reread_tried 由 run_confirm 只在拿到真实重读结果时写（GPU 层）。

print("[5] 批量入口：无 GPU 时安全返回")
n_ok, n_try = X.run_confirm([item("5±0.15")], "no/such.pdf")
check("[5] 无 PDF 时不崩", isinstance(n_ok, int) and isinstance(n_try, int), True)

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("  FAIL %s  %s" % (name, detail))
print("\nXENGINE_REFILL TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                          "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
