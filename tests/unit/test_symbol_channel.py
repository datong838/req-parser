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


# ---------------------------------------------------------------- 2b. 符号表来自知识库（2026-12-14）

# 单一数据源：符号含义必须以国标知识库为准，本模块不再自己维护一份。
# 踩过的坑：这里曾写 `▱ = 面轮廓`，而 GB/T 1182-2018 表1 第2条 `▱` 是平面度。
check("符号 ▱ 是平面度（知识库）", S.SYMBOLS.get("▱") == "平面度", S.SYMBOLS.get("▱"))
check("符号 ⌓ 是面轮廓度", S.SYMBOLS.get("⌓") == "面轮廓度", S.SYMBOLS.get("⌓"))
check("符号 ◎ 是同心度", S.SYMBOLS.get("◎") == "同心度", S.SYMBOLS.get("◎"))
# 知识库的 5 个补充符号要能进来（原来硬编码只有 12 个）
for ch in ("⏤", "◯", "⊙", "⌯", "⌰"):
    check("知识库符号 %s 已纳入" % ch, ch in S.SYMBOLS, sorted(S.SYMBOLS))
# 但会吞掉数值的 OCR 近似写法必须排除：`—`/`－` 是直线度 ⏤ 的近似，
# 收了会把 `5－0.2` 的减号当符号；`//` 同理（路径/平行双线分不清）。
for bad in ("—", "－", "//", "-"):
    check("危险近似写法 %r 被排除" % bad, bad not in S.SYMBOLS, sorted(S.SYMBOLS))
# 跨域符号（⌒ 既是弧长又是线轮廓度、∠ 既是斜度又是倾斜度）本层不认，
# 交给语义层按上下文判 —— 单看字形分不出来。
check("跨域符号 ⌒ 不由本层认", "⌒" not in S.SYMBOLS, sorted(S.SYMBOLS))
pr = S.parse_vlm_form("5－0.2")
check("全角减号不被当成符号", pr and pr["symbol"] == S.UNKNOWN, pr)


# ---------------------------------------------------------------- 2c. 材料条件 M/L/R（2026-12-14）

# 原来只认 M：`("(M)" in t) or ("Ⓜ" in t)`。`(L)` 最小实体、`(R)` 可逆要求会被
# 当成基准字母 L/R —— 而 L/R 恰好也是合法基准字母，读出来"看着像对的"，
# 实际把材料条件整个丢了。依据 GB/T 1182-2018 表3 → GB/T 16671。
MC_CASES = [
    # raw,                    datums,        mods
    ("⊕ 0.4 A B M C M",       ["A", "B", "C"], [None, "M", "M"]),
    ("⊕ 0.4 A B(M) C(M)",     ["A", "B", "C"], [None, "M", "M"]),   # 不能再丢 B/C
    ("⊕0.2 A B(L) C(R)",      ["A", "B", "C"], [None, "L", "R"]),   # 新增能力
    ("⊕0.1 A BⓁ CⓇ",          ["A", "B", "C"], [None, "L", "R"]),   # 圈字母写法
    ("∥ 0.05 A",              ["A"],           [None]),
]
for raw, ds, mods in MC_CASES:
    pr = S.parse_vlm_form(raw)
    check("材料条件 %r" % raw,
          pr and pr["datums"] == ds and pr["mods"] == mods, str(pr))
# mmc 兼容字段：只反映“是否最大实体”
pr = S.parse_vlm_form("⊕0.2 A B(L) C(M)")
check("mmc 字段仍向后兼容", pr and pr["mmc"] == [False, False, True], pr)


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
