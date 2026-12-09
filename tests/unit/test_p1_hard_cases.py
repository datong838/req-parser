# -*- coding: utf-8 -*-
"""P1 回归：难题①前导引线噪声（1650.6 vs 650.6）+ 难题②形位框抽值。

纪律：全部用自造等价形态串，**不含任何真实图纸标注**（保密件不出库）。
运行： python -m pytest tests/unit/test_p1_hard_cases.py -v
      （无 pytest 时： python tests/unit/test_p1_hard_cases.py）
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src")))

from annot_grammar import parse, rescue_form_text  # noqa: E402
from crosscheck import leading_noise_pair, pick_leading_noise, _tok_text  # noqa: E402


# ---------------------------------------------------------------- 难题② 形位框
def test_form_rescue_clean():
    assert rescue_form_text("⊕Ø0.4 A B C").replace("Ø","") == "⊕0.4 A B C"


def test_form_rescue_phi_read_as_zero():
    # Ø 被读成 0，且多夹一个 0：⊕00.4ABC
    out = rescue_form_text("⊕00.4ABC")
    assert out.startswith("⊕0.4"), out


def test_form_rescue_leading_one_noise():
    # 引线被读成 1：⊕10.4 A B
    out = rescue_form_text("⊕10.4 A B")
    assert out.startswith("⊕1"), out   # 规整保真；1 的取舍由 annot_grammar/人工裁决，不在此偷剥


def test_form_rescue_dup_value():
    out = rescue_form_text("⊥0.020.02A")
    assert out.startswith("⊥0.02"), out


def test_form_rescue_keeps_normal_dim_untouched():
    # 非形位符号开头：绝不动
    assert rescue_form_text("1650.6") == "1650.6"
    assert rescue_form_text("10-3.5") == "10-3.5"


def test_form_parse_yields_value():
    r = parse("⊕Ø0.4 A B C")
    assert r["form"]["value"] == 0.4, r


def test_form_parse_noisy_yields_value():
    r = parse("⊕00.4ABC")
    assert r["form"]["value"] == 0.4, r
    assert r["form"]["datums"] == ["A", "B", "C"], r


# ---------------------------------------------------------------- 难题① 前导噪声
def test_leading_noise_pair_basic():
    assert leading_noise_pair("1650.6", "650.6") == ("650.6", "1650.6", "1")
    assert leading_noise_pair("650.6", "1650.6") == ("650.6", "1650.6", "1")


def test_leading_noise_pair_rejects_real_different():
    # 10.5 vs 0.5：去 1 后确实相等 → 判噪声（图纸上 `1` 是引线）；但 1650 vs 650.5 不等 → 不判
    assert leading_noise_pair("1650", "650.5") is None
    # 孤零不判
    assert leading_noise_pair("10", "0") is None


def test_pick_leading_noise_three_engines():
    cl = {"tokens": [{"engine": "L1", "text": "1650.6"}, {"engine": "L2", "text": "650.6"},
                     {"engine": "L3", "text": "1650.6"}]}
    win, msg = pick_leading_noise(cl)
    assert _tok_text(win) == "650.6", msg


def test_pick_leading_noise_third_engine_disagrees():
    # 第三家读数完全不同 → 不裁，交冲突逻辑
    cl = {"tokens": [{"engine": "L1", "text": "1650.6"}, {"engine": "L2", "text": "650.6"},
                     {"engine": "L3", "text": "1651.6"}]}
    assert pick_leading_noise(cl) is None


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    bad = 0
    for f in fns:
        try:
            f()
            print("PASS", f.__name__)
        except Exception as e:  # noqa
            bad += 1
            print("FAIL", f.__name__, e)
    # run_all.py 靠 "XXX TEST n/n" 抓统计，否则判"未报告结果"
    print("P1_HARD_CASES TEST %d/%d" % (len(fns) - bad, len(fns)))
    sys.exit(1 if bad else 0)
