# -*- coding: utf-8 -*-
"""test_xfile_compare.py — 跨件语义对齐：只配"能确定是同一处"的值。

真实背景（2026-12-03）：H66A 二排 vs 三排，集合 diff 里 `791.7±0.5` 与 `644±0.5`
是两个孤值，人得自己猜"这是同一根外管的长度"。配对纪律保守到"宁可不配"：
公差相同才同桶、桶内数量不等整桶不配、多成员时相对差 >3% 不配。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import xfile_compare as xc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ===== 单值桶：唯一配对（H66A 真实一对）=====
a = {("dimension", "791.7±0.5"): 1}
b = {("dimension", "644±0.5"): 1}
p = xc.pair_value_changes(a, b)
check("唯一配对: 同公差两侧各 1 个 → 配上",
      len(p) == 1 and p[0]["a"] == "791.7±0.5" and p[0]["b"] == "644±0.5", str(p))
check("唯一配对: 差值/百分比算对",
      p and p[0]["delta"] == -147.7 and abs(p[0]["pct"] + 18.66) < 0.01, str(p))

# ===== 桶内数量不等：整桶不配（11 个 ±0.1 对 2 个，配了就是编故事）=====
a2 = {("dimension", "%d.1±0.1" % i): 1 for i in range(1, 12)}
b2 = {("dimension", "22.6±0.1"): 1, ("dimension", "2-9±0.1"): 1}
check("数量不等: 整桶跳过（不猜谁配谁）", xc.pair_value_changes(a2, b2) == [])

# ===== 桶内等量多成员：按名义值排序配，超 3% 丢掉 =====
a3 = {("dimension", "100±0.2"): 1, ("dimension", "200±0.2"): 1}
b3 = {("dimension", "101±0.2"): 1, ("dimension", "202±0.2"): 1}
p3 = xc.pair_value_changes(a3, b3)
check("等量多成员: 1% 差全部配上", len(p3) == 2, str(p3))

a4 = {("dimension", "100±0.2"): 1, ("dimension", "200±0.2"): 1}
b4 = {("dimension", "101±0.2"): 1, ("dimension", "260±0.2"): 1}
p4 = xc.pair_value_changes(a4, b4)
check("等量多成员: 30% 差的不配", len(p4) == 1 and p4[0]["b"] == "101±0.2", str(p4))

# ===== 公差不同：不同桶，不配 =====
check("公差不同: 不配",
      xc.pair_value_changes({("dimension", "100±0.2"): 1},
                            {("dimension", "100±0.3"): 1}) == [])

# ===== 解析不了的值：不参与配对（宁可漏，不可错）=====
check("非尺寸串: 不参与", xc.pair_value_changes({("text", "外管(L)"): 1},
                                                {("text", "外管(R)"): 1}) == [],
      str(xc.pair_value_changes({("text", "外管(L)"): 1}, {("text", "外管(R)"): 1})))
check("解析: φ 前缀可解析", xc._parse_dim("φ48") == ("", 48.0, ""), str(xc._parse_dim("φ48")))
check("解析: 段数前缀可解析", xc._parse_dim("2-6.9±0.1")[1] == 6.9, str(xc._parse_dim("2-6.9±0.1")))
check("解析: 零值不当尺寸", xc._parse_dim("0±0.1") is None, str(xc._parse_dim("0±0.1")))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("XFILE_COMPARE TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
