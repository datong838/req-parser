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


print("[6] C009 第三票多数决（轮次 22）")
def c009(tok, votes, rv=True, rc="C009_OFFSET_AMBIGUOUS"):
    return {"token": tok, "votes": dict(votes), "review_required": rv,
            "l4": {"reason_code": rc},
            "bbox": [100, 100, 300, 130], "status": "CONFLICT", "domain": "dimension"}

# 候选筛选：必须两家票 + 两端签名不同
check("[6] 两家 ±/+ 之争 → 是",
      X.is_offset_candidate(c009("12 +0.1", {"h": "12 ±0.1", "p": "12 +0.1"}))[0], True)
check("[6] 三家票 → 否",
      X.is_offset_candidate(c009("12", {"a": "1", "b": "2", "c": "3"}))[1], "not_two")
check("[6] 两家签名相同（只是写法差）→ 否",
      X.is_offset_candidate(c009("12±0.1", {"h": "12±0.1", "p": "12 ±0.1"}))[1], "same_sig")
check("[6] 非 C009 → 否",
      X.is_offset_candidate(c009("12", {"h": "1", "p": "2"}, rc="C001_SINGLE_SOURCE"))[0], False)
check("[6] 非 C009 原因",
      X.is_offset_candidate(c009("12", {"h": "1", "p": "2"}, rc="C001_SINGLE_SOURCE"))[1], "not_c009")

# 裁决：第三票与恰好一家一致
it = c009("12 +0.1", {"hunyuan_l2": "12 ±0.1", "paddle_l1": "12 +0.1"})
ok, why = X.apply_offset_majority(it, "12 ±0.1")
check("[6] 与 hunyuan 一致 → 裁决", ok, True)
check("[6] 原因=majority", why, "majority")
check("[6] token 取胜出写法", it["token"], "12 ±0.1")
check("[6] ACCEPT", it["status"], "ACCEPT")
check("[6] 不占队列", it["review_required"], False)
check("[6] 原因码", it["l4"]["reason_code"], "C030_OFFSET_MAJORITY")
check("[6] 原票保留", sorted(k for k in it["votes"] if "#" not in k), ["hunyuan_l2", "paddle_l1"])
check("[6] 加了第三票", "qwen_l2b#tiebreak" in it["votes"], True)
check("[6] 记录胜出者", it["tiebreak"]["winner"], "hunyuan_l2")

# 反例：无多数 / 与两家都一致 / 非法
it2 = c009("Φ31 +0.125", {"hunyuan_l2": "Φ31±0.1", "paddle_l1": "Φ31 +0.1"})
ok2, why2 = X.apply_offset_majority(it2, "Φ31 +0.1 -0.25")   # 探针实测：读出不对称
check("[6] 第三票读成不对称 → 不裁决", ok2, False)
check("[6] 原因=no_clear_majority", why2, "no_clear_majority")
check("[6] 状态未变", it2["status"], "CONFLICT")

it3 = c009("12 +0.1", {"hunyuan_l2": "12 ±0.1", "paddle_l1": "12 +0.1"})
check("[6] 空第三票 → 不裁决", X.apply_offset_majority(it3, "")[0], False)
check("[6] 非法第三票 → 不裁决", X.apply_offset_majority(it3, "图片中的文本内容是：")[0], False)


print("[7] 闸门：胜出值不许比第三票更弱（轮次 22 全批实测事故）")
# 事故：5+0.15 的两家票是 '5'(漏公差) 与 '5+0.15'，qwen 读出 '5 5±0.15'（含公差）。
# numeric_sig('5 5±0.15') 只吃开头 '5'，与 '5' 签名相同 → 判 hunyuan 胜出 → token 变 '5'，丢了 +0.15。
_it = c009("5+0.15", {"hunyuan_l2": "5", "paddle_l1": "5+0.15"})
ok, why = X.apply_offset_majority(_it, "5 5±0.15")
check("[7] 5+0.15 遇 '5 5±0.15' → 不裁决", ok, False)
check("[7] 原因=winner_weaker", why, "winner_weaker")
check("[7] token 未被削弱", _it["token"], "5+0.15")
check("[7] 仍占队列", _it["review_required"], True)
# 回归：第三票也含公差时仍能正常裁决
_it2 = c009("12 +0.1", {"hunyuan_l2": "12 ±0.1", "paddle_l1": "12 +0.1"})
check("[7] 12±0.1 正常裁决", X.apply_offset_majority(_it2, "12 ±0.1")[0], True)
# 单源确认同样受这条闸门保护
check("[7] 单源确认也拦（5 → '5 5±0.15'）",
      X.apply_confirmation(item("5"), "5 5±0.15")[1], "winner_weaker")


print("[8] C004 两家冲突也能用第三票（轮次 23，探针实测 7/21 可裁决）")
def c004(tok, votes, rv=True):
    return {"token": tok, "votes": dict(votes), "review_required": rv,
            "l4": {"reason_code": "C004_CONTRADICT"},
            "bbox": [100, 100, 300, 130], "status": "CONFLICT", "domain": "dimension"}

REASONS = ("C009_OFFSET_AMBIGUOUS", "C004_CONTRADICT")
check("[8] C004 两家 → 是候选",
      X.is_offset_candidate(c004("38.7 ±0.2", {"hunyuan_l2": "7 ±0.2", "paddle_l1": "38.7 ±0.2"}),
                            reasons=REASONS)[0], True)
check("[8] 默认 reasons 不含 C004 → 否",
      X.is_offset_candidate(c004("38.7 ±0.2", {"h": "7 ±0.2", "p": "38.7 ±0.2"}))[1], "not_c009")

# 实测样本：qwen 与 paddle 一致（hunyuan 漏读 38.）
_it = c004("38.7 ±0.2", {"hunyuan_l2": "7 ±0.2", "paddle_l1": "38.7 ±0.2"})
ok, why = X.apply_offset_majority(_it, "38.7 ±0.2")
check("[8] 38.7 裁决 paddle", ok, True)
check("[8] token 取 38.7", _it["token"], "38.7 ±0.2")
check("[8] 胜出者", _it["tiebreak"]["winner"], "paddle_l1")

# 实测样本：44.6（paddle 多一位）
_it2 = c004("44.6±0.1", {"hunyuan_l2": "44.6±0.1", "paddle_l1": "444.6±0.1"})
check("[8] 44.6 裁决 hunyuan", X.apply_offset_majority(_it2, "44.6±0.1")[0], True)
check("[8] 44.6 胜出者", _it2["tiebreak"]["winner"], "hunyuan_l2")

# 反例：qwen 给出第三个答案（实测 '1.3±0.1' → '9 1.3±0.1'，sig 的 nominal 是 9）
_it3 = c004("1.3±0.1", {"hunyuan_l2": "1.3±0.1", "paddle_l1": "91.3±0.1"})
_ok3, _why3 = X.apply_offset_majority(_it3, "9 1.3±0.1")
check("[8] 第三票是第三个答案 → 不裁决", _ok3, False)
check("[8] 原因=no_clear_majority", _why3, "no_clear_majority")
check("[8] 状态未变", _it3["status"], "CONFLICT")


print("[9] 两家「真等价」合并（轮次 23，零 GPU）")
def c004e(tok, votes):
    return {"token": tok, "votes": dict(votes), "review_required": True,
            "l4": {"reason_code": "C004_CONTRADICT"},
            "bbox": [100, 100, 300, 130], "status": "CONFLICT", "domain": "dimension"}

# 真等价 4 条（探针 dry 实测）
EQ_CASES = [
    ("3±0.1", {"hunyuan_l2": "3±0.1", "paddle_l1": "V3±0.1"}, "3±0.1"),
    ("19±0.2", {"hunyuan_l2": "19±0.2", "paddle_l1": "V19±0.2"}, "19±0.2"),
    ("6.3±0.1", {"hunyuan_l2": "6.3±0.1", "paddle_l1": "V6.3±0.1"}, "6.3±0.1"),
    ("10.1±0.2", {"hunyuan_l2": "10.1±0.2", "paddle_l1": "26/10.1±0.2"}, "26/10.1±0.2"),
]
for tok, v, want in EQ_CASES:
    it = c004e(tok, v)
    ok, why = X.apply_equivalent_merge(it) if X.is_equiv_candidate(it)[0] else (False, "not_cand")
    check("[9] %r 合并" % tok, ok, True)
    check("[9] %r 取 %r" % (tok, want), it["token"], want)
    check("[9] %r ACCEPT" % tok, it["status"], "ACCEPT")
    check("[9] %r 原因码" % tok, it["l4"]["reason_code"], "C031_EQUIV_MERGE")
    check("[9] %r 原票保留" % tok, len([k for k in it["votes"] if "#" not in k]), 2)

# 反例：带连读的两条（长的那侧多了 `x6.2±0.1`）绝不许合并
for tok, v in [("8.2±0.1", {"hunyuan_l2": "8.2±0.1", "paddle_l1": "8.2 ±0.1x6.2±0.1"}),
               ("13±0.1x6.2=", {"hunyuan_l2": "13±0.1x6.2=", "paddle_l1": "13 ±0.1x6.2±0.1"})]:
    it = c004e(tok, v)
    check("[9] %r 连读不合并" % tok, X.is_equiv_candidate(it)[0], False)
    check("[9] %r 原因=len_far" % tok, X.is_equiv_candidate(it)[1], "len_far")
    check("[9] %r 仍冲突" % tok, it["status"], "CONFLICT")

# 反例：签名不同 / 非 C004 / 两家文本相同
check("[9] 签名不同 → 否",
      X.is_equiv_candidate(c004e("12", {"a": "12 ±0.1", "b": "12 +0.1"}))[0], False)
check("[9] 文本相同 → 否",
      X.is_equiv_candidate(c004e("12±0.1", {"a": "12±0.1", "b": "12±0.1"}))[1], "same_text")

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("  FAIL %s  %s" % (name, detail))
print("\nXENGINE_REFILL TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                          "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
