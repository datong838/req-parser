# -*- coding: utf-8 -*-
"""MTEXT/TEXT 格式化码清洗器（bge-m3 打簇前置）。

为什么需要：DXF 的 MTEXT 内容带 AutoCAD 富文本控制码，例如
    {\\fSimSun|b0|i0|c134|p2;张家港市旭德铝制品有限公司}
    \\A1;{\\C3;4-6\\H0.7x;\\S+0.2/-0;\\H1.429x;*8}
同一句「制 图」在不同图里可能写成 \\U+FFCB\\U+FFCE... 或直接全角字符——
不清洗则 embedding 视为不同文本，打簇失效（同一标题栏被判不相似）。

清洗规则（保守：只去控制码，不改语义）：
  1. \\U+XXXX → 对应 Unicode 字符
  2. 去掉字体/颜色/高度/堆叠等控制序列：\\f...; \\F...; \\C...; \\H...; \\S...; \\A...; \\W...; \\Q...; \\T...; \\p...;
  3. 去掉花括号 { }
  4. 折叠空白（连续空白→单空格），去首尾
  5. 保留原文（clean 与 raw 双份，raw 用于 quote 逐字，clean 用于 embedding）

纪律：clean 只用于 embedding/聚类，**quote 溯源必须用 raw**（共享语义 §三 逐字可锚）。
"""
import re

_RE_UNICODE = re.compile(r"\\U\+([0-9A-Fa-f]{4})")
# \S+0.2/-0; 是**堆叠码**，内容 +0.2/-0 是公差值，必须先保留内容再处理其余控制码
_RE_STACK = re.compile(r"\\S([^;{}]*);")
_RE_CTRL = re.compile(r"\\[fFCHAWQTpP][^;{}]*;")
_RE_BRACE = re.compile(r"[{}]")
_RE_WS = re.compile(r"\s+")


def clean_mtext(raw):
    """返回 (clean, raw)。clean 供 embedding，raw 供逐字溯源。"""
    if not raw:
        return "", raw or ""
    s = _RE_UNICODE.sub(lambda m: chr(int(m.group(1), 16)), raw)
    # 堆叠码 \S上/下; → " 上/下 "（内容必须保留：那是公差/分数数值，不是格式）
    s = _RE_STACK.sub(lambda m: " %s " % m.group(1).replace("^", "/"), s)
    s = _RE_CTRL.sub("", s)
    s = _RE_BRACE.sub("", s)
    s = _RE_WS.sub(" ", s).strip()
    return s, raw


if __name__ == "__main__":
    cases = [
        r"{\fSimSun|b0|i0|c134|p2;张家港市旭德铝制品有限公司}",
        r"{\f\U+FFCB\U+FFCE\U+FFCC\U+FFA3\U+FFA4|b0|i0|c134|p2;制 图}",
        r"\A1;{\C3;4-6\H0.7x;\S+0.2/-0;\H1.429x;*8\H0.7x;\S+0.2/-0;}",
        "审 核",
        "F-KRD8341 E",
    ]
    for c in cases:
        cl, rw = clean_mtext(c)
        print("RAW  :", rw)
        print("CLEAN:", cl)
        print()
