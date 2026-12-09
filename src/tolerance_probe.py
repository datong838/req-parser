# -*- coding: utf-8 -*-
"""公差带大小写一致性（M15 · 单版可用）。

## 依据

GB/T 1800.1：**孔的公差带用大写字母**（H7、F8、JS9），**轴用小写**（h7、f7、js6）。
同一条直径标注写 `φ55 h7` 而该特征其实是孔，就把孔当成了轴——语义直接反了。

## 为什么只判"少数派"，不判"小写=错"

单看一条 `φ62 f7` 无法判断它是孔还是轴（端盖的止口就是外圆、用 f7 正确）。
实测 9 个图框的直径公差带分布：

| 图框 | 大写 | 小写 | 是否报 |
|---|---|---|---|
| 框架1/5（T01） | H10、H7 | （错误版 h7） | 见下 |
| 框架2/3（T02） | — | f7 | 不报（只有小写，属轴类配合） |
| **框架4（T03）** | **H7 ×3** | **h7 ×1** | **报**（真值 T03-3） |
| 框架6/7（T04） | — | js6 | 不报 |

→ 判据：**同图大写数量严格多于小写**时，小写者为"少数派"，报"需确认"。
  大小写 1:1 时（一个孔 + 一个轴，常见且合法）**不报**。

## 边界

- 只处理"φ + 数值 + 公差带"形式的标注；`φ142+0.028/+0.003` 这类直接给偏差值的不参与。
- 不判断"这个公差等级选得对不对"（需配合性质/载荷，属设计知识）。
- 结论等级 `medium`：这是**惯例推断**，不是代数事实，措辞带"需确认"。
"""

import re

import constants as C

# φ/Φ/Ø 后接数值，可选公差带（字母 1~2 位 + 可选数字）
_DIAM = re.compile(r"^[\u03c6\u03a6\u00d8\u00f8]\s*([0-9]+(?:[.][0-9]+)?)"
                   r"\s*([A-Za-z]{1,2}[0-9]{0,2})?\s*$")
# 直接给偏差值的写法（+0.028/+0.003、±0.1）——不参与大小写判断
_DEV = re.compile(r"[+\-\u00b1]")


def parse_diameter(text):
    """解析 'φ55 h7' → (55.0, 'h7')；'φ55' → (55.0, '')；不可解析返回 None。"""
    t = (text or "").strip()
    if not t or _DEV.search(t):
        return None
    m = _DIAM.match(t)
    if not m:
        return None
    try:
        val = float(m.group(1))
    except ValueError:
        return None
    return val, (m.group(2) or "")


def collect(dims):
    """从 [(text, pos)] 里挑出带公差带的直径标注。

    返回 [{"text","value","band","case","pos"}]，顺序与输入一致。
    """
    out = []
    for item in dims:
        text, pos = item[0], item[1] if len(item) > 1 else None
        p = parse_diameter(text)
        if p is None:
            continue
        val, band = p
        if not band or not band[0].isalpha():
            continue
        out.append({"text": text.strip(), "value": val, "band": band,
                    "case": "upper" if band[0].isupper() else "lower",
                    "pos": pos})
    return out


def check_case_consistency(bands, majority_margin=None):
    """同图直径公差带大小写混用时，报"少数派"。

    `bands` 为 `collect()` 的输出。
    返回 findings；**1:1 平局不报**（孔+轴的正常组合），只有严格少数才提示。
    """
    if not bands:
        return []
    upper = [b for b in bands if b["case"] == "upper"]
    lower = [b for b in bands if b["case"] == "lower"]
    if not upper or not lower:
        return []

    margin = C.TOL_CASE_MIN_MARGIN if majority_margin is None else int(majority_margin)
    if abs(len(upper) - len(lower)) < margin:
        return []   # 势均力敌 → 无法判"谁反常"

    minority, majority, maj_case = ((lower, upper, "大写")
                                    if len(upper) > len(lower)
                                    else (upper, lower, "小写"))
    out = []
    for b in minority:
        out.append({
            "check": "公差带大小写一致性", "level": "medium",
            "text": ("直径 %s 的公差带为%s（%s），而本图另有 %d 处为%s——"
                     "孔的公差带应用大写字母、轴用小写（GB/T 1800.1），"
                     "需确认此处是孔还是轴"
                     % (b["text"], "小写" if b["case"] == "lower" else "大写",
                        b["band"], len(majority), maj_case)),
            "detail": {"value": b["value"], "band": b["band"],
                       "n_upper": len(upper), "n_lower": len(lower)},
        })
    return out
