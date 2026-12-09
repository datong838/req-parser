# -*- coding: utf-8 -*-
"""test_p0_annot_regression.py — P0 整改回归（2026-12-09，M50/G68 演练驱动）。

全部为**自造等价形态串**，不含任何客户图纸原文。打的路径：
  P0-1 容器符号（▽ 三角序号 / ⊕ 形位框 / [n] 引出序号）不得被删、编号不得拼进名义值
  P0-2 前导零（`0` 当 Ø 读）归约，件号不误伤，纯小数字值零保留
  P0-3 上下偏差 `+a/-b` 整体成条，`/-0` 原样保留；单侧不补下偏差
  P0-4 裸 0 / 数量-0 / 同数字连打 → 判废，不进 dimension 装合法值
  C016  crosscheck 同页+同域+位置重叠才升格（规则级：_C016 判定表）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import repair as rp                       # noqa: E402
import output_contract as oc              # noqa: E402
import container_sym as cs                # noqa: E402

_fails = []


_pass_count = [0]


def ck(name, cond, detail=""):
    if not cond:
        _fails.append("%s %s" % (name, detail))
    else:
        _pass_count[0] += 1
    print(("PASS " if cond else "FAIL ") + name + (" " + str(detail) if detail else ""))


_xfails = []


def xfail(name, cond, detail="", reason=""):
    """已知未实现（《使用说明》里列过的）。cond 为真说明已经做完了 → 必须把 xfail 改回 ck。"""
    if cond:
        _fails.append("%s 已实现，请把 xfail 改回 ck（reason: %s）" % (name, reason))
        print("XPASS " + name + "  ← 已实现，请改回 ck")
    else:
        _xfails.append(name)
        print("XFAIL " + name + ("  [P1 待做: %s]" % reason if reason else ""))


def dim(t):
    return oc.parse_dimension(t)


def nom(d):
    return str(d.get("nominal"))


# ---------- P0-1 容器 ----------
d = dim("▽5.5±0.15")
ck("P0-1 ▽ 尺寸值对且记 anchor", nom(d) == "5.5" and d.get("anchor", {}).get("symbol") == "▽", d)

d = dim("[1]Ø5.2±0.1")
ck("P0-1 序号框[1]不拼进名义值", nom(d).lstrip("φ") == "5.2" and d.get("anchor", {}).get("code") == "1", d)

d = dim("[12]6-Ø7±0.1")
ck("P0-1 [12]6-Ø7 → cnt=6 nom=7", d.get("count") == 6 and nom(d).lstrip("φ") == "7", d)

d = dim("⊕φ0.4 A B C")
xfail("P0-1 形位框 form_sym+datum，值 0.4", nom(d) == "0.4" and d.get("form_sym") and d.get("datum"), d,
      reason="形位框内数值未抽出（container_sym 已分出符号/基准，数值待 P1）")

n, r = rp.repair("▽5.5±0.15")
ck("P0-1 repair 切▽留痕且值不动", n == "5.5±0.15" and any("R1b" in x for x in r), (n, r))
ck("P0-1 container_sym 唯一口径", "▽" in cs.CONTAINER_CHARS and "⊕" in cs.CONTAINER_CHARS)

# ---------- P0-2 前导零 ----------
n, _ = rp.repair("2-02.4")
ck("P0-2 repair 02.4→去前导零", "02.4" not in n, n)
d = dim("02.4")
ck("P0-2 parse 02.4 名义无前导零", nom(d).lstrip("φ") == "2.4", d)
d = dim("6-02.4")
ck("P0-2 6-02.4 → cnt=6 nom=2.4(φ)", d.get("count") == 6 and nom(d).lstrip("φ") == "2.4", d)
n, _ = rp.repair("26111A00263-01")
ck("P0-2 件号不误伤", n == "26111A00263-01", n)
ck("P0-2 件号不进尺寸", dim("26111A00263-01").get("nominal") is None)
ck("P0-2 纯小数 0.5 保留", nom(dim("0.5")) == "0.5")
ck("P0-2 10-3.5 → range（P2-A6 已落地）", nom(dim("10-3.5")) == "10" and dim("10-3.5").get("mode") == "range",
   dim("10-3.5"))

# ---------- P0-3 上下偏差 ----------
d = dim("855 +0.6/-0")
ck("P0-3 名义855不丢 + lower=-0", nom(d) == "855" and d.get("upper") == "+0.6" and d.get("lower") == "-0", d)
d = dim("0.5+0.3/-0.1")
ck("P0-3 asym 合成一条", nom(d) == "0.5" and d.get("upper") == "+0.3" and d.get("lower") == "-0.1", d)
d = dim("10+0.1")
ck("P0-3 单侧 lower=None 不补", nom(d) == "10" and d.get("upper") == "+0.1" and d.get("lower") is None, d)

# ---------- P0-4 噪声 ----------
# P2-A7 已落地：同数字连打 ≥3 判废；单个 `0` 不匹配 {2,}，仍待做
for junk in ("222", "333", "3333"):
    p = rp.plausibility(junk)
    ok = (not p.get("plausible")) if isinstance(p, dict) else (not p)
    ck("P0-4 repair 判废 %r（P2-A7 已落地）" % junk, ok, p)
p = rp.plausibility("0")
xfail("P0-4 repair 判废 '0'", (not p.get("plausible")) if isinstance(p, dict) else (not p), p,
      reason="单个裸 0 不在 A7 的连打规则内，需单独的端点判据")
d = dim("8-0")
ck("P0-4 8-0 不造 nominal=0", d.get("nominal") is None, d)

# ---------- 不得回归：正常尺寸照旧 ----------
d = dim("105.2±0.1")
ck("回归 105.2±0.1 原样", nom(d) == "105.2" and d.get("lower") == "-0.1", d)
d = dim("15±0.3")
ck("回归 15±0.3", nom(d) == "15" and d.get("lower") == "-0.3", d)

_ok = _pass_count[0]
_all = _ok + len(_fails)
print("P0_ANNOT_REGRESSION TEST %d/%d" % (_ok, _all))
print("P0 REGRESSION done")
if _xfails:
    print("已知未实现 %d 项（P1 待做）：" % len(_xfails))
    for x in _xfails:
        print("  - " + x)
if _fails:
    print("\n".join(_fails))
    sys.exit(1)
