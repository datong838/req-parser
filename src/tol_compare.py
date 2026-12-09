# -*- coding: utf-8 -*-
"""公差语义等价比较器（主线 · 治 C① 的核心代码）。

依据《任务方向_方案.md》（现 `docs/99-archive/任务方向_方案.md`）§7.2：**废除字符串比较，改类型化比较**。
本文件是全项目里**唯一允许**判断"两个公差是否相等"的实现（DRY，治 D③）。

## 为什么存在

C① 的错误根源是：`repair` 把 `+0.6/-0`（非对称，下偏差=0）"补齐"成 `±0.6`（对称，下偏差=-0.6），
凭空造出语义。当时全部单测都是绿的——因为测试按"我自己假设对称"写的，缺一句
`assert not tol_eq("+0.6/-0", "±0.6")`。

## 三条硬规则（GB/T 1800.1-2020 修改采用 ISO 286-1:2010；GB/T 4458.5 尺寸公差注法）

1. **kind 不同即不等**：对称 / 非对称 / 代号 / 一般公差 四类不可互转，
   哪怕数值碰巧相同（`±0.6` 与 `+0.6/-0.6` 数值相等、写法不同，仍判不等→进人工，
   不静默合并。宁可多一个复核项，不可静默吃掉差异）。
2. **字母代号大小写敏感**：`H7 ≠ h7 ≠ H8`。
3. **下偏差缺失 ≠ 0**：`+0.6/-0` 与 `±0.6` 的差异就在 low（0 vs -0.6），
   任何"缺失按 0 补"都是编造。缺失对任何数值都不等。

## 使用约束

- 任何归一化/补齐逻辑，必须先过本函数反证（负向测试）。
- `repair.py` 中出现 `abs(` 或 `/ 2` 且目的是"对称化公差"的行，一票否决。
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Tol:
    """类型化公差。up/low 用字符串存 Decimal（防浮点），缺失用 None 表示。"""
    kind: str                       # symmetric | asymmetric | letter | general | none | unknown
    up: str = None                  # 上偏差（数值字符串）
    low: str = None                 # 下偏差（数值字符串）
    code: str = None                # kind=letter 时，如 "H7"，保留大小写
    gb_clause: str = None           # kind=general 时，如 "GB/T 1804-m"


# 单/双字母 + 等级数字：H7 / h7 / js6 / F8 / H10（js 是 GB/T 1800 的对称偏差代号）
_LETTER = re.compile(r"^([A-Za-z]{1,2})([0-9]{1,2})\s*$")
_GENERAL = re.compile(r"(GB\s*/\s*T\s*1804[^\s]*|未注[^\s]*公差)", re.I)
_SYM = re.compile(r"±\s*([0-9]+(?:\.[0-9]+)?)")
_ASYM = re.compile(r"\+\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*([+\-]?\s*[0-9]+(?:\.[0-9]+)?)")
_ONEPOS = re.compile(r"\+\s*([0-9]+(?:\.[0-9]+)?)\s*$")


def _d(s):
    """安全转 Decimal；失败返回 None（缺失与非法都不得当成 0）。"""
    if s is None:
        return None
    try:
        return Decimal(str(s).replace(" ", ""))
    except (InvalidOperation, ValueError):
        return None


def parse(text):
    """把公差标注文本解析成 Tol。解析不出的原样归 unknown，不猜。"""
    t = " ".join((text or "").split())
    if not t:
        return Tol("none")

    m = _LETTER.match(t)
    if m:
        # 字母代号必须带等级数字：H7 / h7 / js6 / F8。
        # 注意大小写敏感（H7 是孔、h7 是轴），原样保存不归一。
        return Tol("letter", code=t)

    m = _GENERAL.search(t)
    if m:
        return Tol("general", gb_clause=m.group(1))

    m = _SYM.search(t)
    if m:
        v = m.group(1)
        return Tol("symmetric", up=v, low="-%s" % v)

    m = _ASYM.search(t)
    if m:
        low = m.group(2).replace(" ", "")
        # "-0" 规范成 "0"（Decimal("-0")==0，字符串形态归一，避免下游又拿字符串比）
        low = "0" if _d(low) == 0 else low
        return Tol("asymmetric", up=m.group(1), low=low)

    m = _ONEPOS.search(t)
    if m:
        # 单正号：只知上偏差，下偏差不明（工程上多为叠写丢失）。low=None，不与任何值相等。
        return Tol("asymmetric", up=m.group(1), low=None)

    return Tol("unknown")


def tol_eq(a, b):
    """公差语义等价。参数可为 Tol 或字符串（内部 parse）。

    依据 GB/T 1800.1-2020。任何归一化前先过本函数反证。
    """
    ta = a if isinstance(a, Tol) else parse(a)
    tb = b if isinstance(b, Tol) else parse(b)

    if ta.kind != tb.kind:
        return False                     # 对称/非对称/代号/一般 四类不可互转
    if ta.kind == "letter":
        return ta.code == tb.code        # 大小写敏感：H7 ≠ h7 ≠ H8
    if ta.kind == "general":
        return (ta.gb_clause or "") == (tb.gb_clause or "")
    if ta.kind in ("symmetric", "asymmetric"):
        ua, ub = _d(ta.up), _d(tb.up)
        la, lb = _d(ta.low), _d(tb.low)
        # 缺失对任何数值都不等（含 None==None 也要 False：两边都缺失=都不确定，不可当相等）
        if ua is None or ub is None or la is None or lb is None:
            return False
        return ua == ub and la == lb
    if ta.kind == "none":
        return True                      # 两边都"无公差"视为等价
    return False                         # unknown 永不相等
