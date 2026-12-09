# -*- coding: utf-8 -*-
"""符号通道（symbol_channel）单元回归。

两部分：
1. `classify_cell` —— 用 **cv2 画出来的合成符号**测（不依赖 GPU/VLM）；
2. `parse_vlm_form` —— 用 2026-12-08 M50 实跑的 VLM 原始返回（含它照抄模板的那次）。
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import symbol_channel as S  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ---------------------------------------------------------------- 1. 符号分类（合成图）

def _canvas(w=54, h=49):
    img = np.zeros((h, w), np.uint8)
    return img


def _draw_circle_cross():
    """⊕：圆 + 贯穿十字（圆心略偏，模拟真实图纸的抖动）。"""
    img = _canvas()
    cv2.circle(img, (27, 25), 12, 255, 2)
    cv2.line(img, (5, 25), (49, 25), 255, 2)
    cv2.line(img, (27, 3), (27, 47), 255, 2)
    return img


def _draw_parallel():
    img = _canvas()
    cv2.line(img, (12, 36), (24, 12), 255, 2)
    cv2.line(img, (30, 36), (42, 12), 255, 2)
    return img


def _draw_perp():
    img = _canvas()
    cv2.line(img, (10, 40), (44, 40), 255, 2)
    cv2.line(img, (27, 8), (27, 40), 255, 2)
    return img


def _draw_circle_only():
    img = _canvas()
    cv2.circle(img, (27, 24), 13, 255, 2)
    return img


def _draw_two_circles():
    img = _canvas()
    cv2.circle(img, (27, 24), 15, 255, 2)
    cv2.circle(img, (27, 24), 7, 255, 2)
    return img


def _draw_parallelogram():
    img = _canvas(h=49)
    pts = np.array([[10, 38], [22, 10], [44, 10], [32, 38]], np.int32)
    cv2.polylines(img, [pts], True, 255, 2)
    return img


CASES = [
    ("⊕", _draw_circle_cross, ("⊕",)),
    ("∥", _draw_parallel, ("∥",)),
    ("⊥", _draw_perp, ("⊥",)),
    ("○", _draw_circle_only, ("○",)),
    ("◎", _draw_two_circles, ("◎",)),
    ("▱", _draw_parallelogram, ("▱",)),
]
for want, fn, accept in CASES:
    got, why = S.classify_cell(fn())
    check("符号分类 %s（合成图）" % want, got in accept or got == want,
          "实得 %s (%s)" % (got, why))


# ---------------------------------------------------------------- 2. VLM 返回解析

VLM_CASES = [
    # (原始返回, 期望符号, 期望值, 期望基准, 期望 mmc)
    ("| ⊕ | ∅0.4 | A | B | M | C | M |", "⊕", "Ø0.4", ["A", "B", "C"], [False, True, True]),
    ("⊕ 0.6 A B M C M", "⊕", "0.6", ["A", "B", "C"], [False, True, True]),
    ("⊕ |Ø0.4| A B ○ M C ○", "⊕", "Ø0.4", ["A", "B", "C"], [False, True, False]),
    ("⊕|0.6|基准1|基准2|基准3", "⊕", "0.6", [], []),          # VLM 照抄模板 → 无基准
    ("|0.5", "", "0.5", [], []),                               # 只读到数值
    ("∥ ±0.05", "∥", "0.05", [], []),
    ("▱|0.5|", "▱", "0.5", [], []),
]
for raw, sym, val, datums, mmc in VLM_CASES:
    pr = S.parse_vlm_form(raw)
    ok = pr is not None and pr["symbol"] == (sym or S.UNKNOWN) and pr["value"] == val \
        and pr["datums"] == datums and pr["mmc"] == mmc
    check("VLM 解析 %r" % raw, ok, str(pr))

check("空输入返回 None", S.parse_vlm_form("") is None and S.parse_vlm_form(None) is None, "")


# ---------------------------------------------------------------- 3. 聚行（形位框是每格一个矩形）

# 模拟 M50 p1 的 4 格：符号(54) | 数值(88) | 基准(39) | 基准(39)，同一 y
cells = [(100, 200, 54, 49), (154, 200, 88, 49), (242, 200, 39, 49), (281, 200, 39, 49)]
rows = S._rows(cells)
check("聚行：4 个相邻格 → 1 行", len(rows) == 1 and len(rows[0]) == 4,
      "实得 %d 行 %s" % (len(rows), [len(r) for r in rows]))

# 断开的格（间隙 30px）不能聚成一行
cells2 = [(100, 200, 54, 49), (184, 200, 88, 49)]
check("聚行：间隙 30px 断开", len(S._rows(cells2)) == 0,
      "实得 %d 行" % len(S._rows(cells2)))


def main():
    ok = sum(1 for _n, c, _d in results if c)
    for n, c, d in results:
        if not c:
            print("  FAIL %s | %s" % (n, d))
    print("SYMBOL_CHANNEL TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
