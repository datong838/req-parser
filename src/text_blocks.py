# -*- coding: utf-8 -*-
"""text_blocks.py — 同行文本合并（消解"断句不同导致的假不一致"）。

问题（T01 实测）：中文技术条件是一条长句，各引擎断句不同——
  L1: '3.未注尺寸公差按GB/'      L2: '3.未注尺寸公差按GB/T 1804-2000-m。'
切成 token 后长度不同 → 判为不一致 → 单源/冲突，人工队列被"半句话"塞满。

做法（确定性、无模型）：
  1. 同一**文本行**（垂直重叠 ≥ 60%）
  2. 水平**相邻**（间隙 ≤ 1.6 × 该行字符高度）
  3. 两者都是"文本性"（汉字/字母 ≥ 2，且不含独立尺寸结构）
  4. 合并为一个块：CJK 直接拼接，拉丁/数字间补空格；bbox 取并集

**只合并文本，不合并尺寸**（尺寸之间相邻很常见，合并会毁掉数值）。
开关：**默认关闭**（`--merge-text` 显式启用）。

⚠ 实测结论（2026-11-25，T01 图纸）：
   只合并 L1 一方 → **更差**（无人值守 33.9% → 26.6%，单源 41 → 46）。
   原因：L2(spotting) 仍是行级 token，单边归一破坏了跨引擎对齐。
   **教训：任何归一/合并必须在所有引擎上对称做，否则比不做更糟。**
   若要启用，必须同时对 L2/L3 施加同一规则，并重新过双闸门。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import normalize  # noqa: E402

MIN_ALPHA = 2          # 至少 2 个汉字/字母才算"文本性"
GAP_FACTOR = 1.6       # 允许间隙 = 字符高度 × 该系数
V_OVERLAP = 0.60       # 垂直重叠比例阈值


def _alpha_count(t):
    return sum(1 for ch in t if ch.isalpha())


def _textish(tok):
    t = normalize.normalize_symbols(tok.get("text", ""))
    if _alpha_count(t) < MIN_ALPHA:
        return False
    # 形如纯尺寸（含 ± 或 φ 前缀且无汉字）不参与合并
    if "±" in t and _alpha_count(t) < 3:
        return False
    return True


def _height(b):
    return max(1.0, float(b[3]) - float(b[1]))


def _v_overlap(a, b):
    y0 = max(float(a[1]), float(b[1]))
    y1 = min(float(a[3]), float(b[3]))
    inter = max(0.0, y1 - y0)
    return inter / min(_height(a), _height(b))


def _h_gap(a, b):
    """水平间隙（a 在左则 b0-a2，反之 a0-b2）。"""
    if float(a[2]) <= float(b[0]):
        return float(b[0]) - float(a[2])
    if float(b[2]) <= float(a[0]):
        return float(a[0]) - float(b[2])
    return 0.0


def _join(t1, t2):
    """拼接：CJK 直接连；拉丁/数字之间补空格。"""
    if not t1:
        return t2
    if not t2:
        return t1
    a, b = t1[-1], t2[0]
    need_space = (a.isascii() and a.isalnum()) and (b.isascii() and b.isalnum())
    return t1 + (" " if need_space else "") + t2


def _union(a, b):
    return [min(float(a[0]), float(b[0])), min(float(a[1]), float(b[1])),
            max(float(a[2]), float(b[2])), max(float(a[3]), float(b[3]))]


def merge_text_lines(tokens, gap_factor=GAP_FACTOR):
    """把同一行相邻的文本 token 合并。返回新列表（不改入参）。

    非文本 token（尺寸/裸数字）原样保留、且**作为合并的阻断点**
    （避免把尺寸两侧的文字跨过尺寸连起来）。
    """
    if not tokens:
        return []
    # 先按 y 排序，保证确定性
    order = sorted(range(len(tokens)),
                   key=lambda i: (round(float(tokens[i]["bbox"][1]), 1),
                                  round(float(tokens[i]["bbox"][0]), 1), i))
    out = []
    for idx in order:
        tok = tokens[idx]
        if not _textish(tok):
            out.append(dict(tok))        # 非文本：原样，且阻断
            continue
        merged = False
        for prev in reversed(out):
            if not _textish(prev):
                break                    # 遇到非文本即停止（阻断）
            if _v_overlap(prev["bbox"], tok["bbox"]) < V_OVERLAP:
                continue
            if _h_gap(prev["bbox"], tok["bbox"]) > _height(tok["bbox"]) * gap_factor:
                continue
            prev["text"] = _join(prev.get("text", ""), tok.get("text", ""))
            prev["bbox"] = _union(prev["bbox"], tok["bbox"])
            prev["merged_from"] = prev.get("merged_from", 1) + 1
            merged = True
            break
        if not merged:
            out.append(dict(tok))
    return out


def stats(before, after):
    return {"before": len(before), "after": len(after),
            "merged": len(before) - len(after)}
