# -*- coding: utf-8 -*-
"""read_checks.py — 识图 harness 的「可执行断言」（读完之后能测红）。

2026-12-14 用户提的：给 VLM 一个识图流程 —— 读图 → 诊断 → 测试 → 不一致就变红 → 重看。

这里只放**纯函数**（不碰 GPU、不碰 IO）：输入一段 VLM 读数 → 输出 failures 列表。
`vision_harness.py` 拿 failures 去拼「回喂重看」的 prompt。

断言（每条都有实测依据）：
  T1 count_implausible  `38-∅5.8` → 「38 处直径 5.8 的孔」不合常理
     （批次2 实测最大处数 30；annot_grammar 的上限取 50）
  T2 dim_unparseable    带符号/公差的尺寸必须能被 annot_grammar 解析
  T3 frame_unparsed     形如 `0.6M ABCM` 的形位框片段，parse_frame_loose 必须认得
  T4 cross_mismatch     两份读数（两引擎/两分辨率）的数值签名不一致 → 红
"""
import re
import sys

from annot_grammar import parse as ag_parse
from kb.semantic import parse_frame_loose

MAX_COUNT_HARD = 50      # annot_grammar 的上限（超过 → 一定不是处数）
MAX_COUNT_SOFT = 30      # 批次2 实测最大处数（30 以上 → 可疑，warn）

_RE_COUNT_PREFIX = re.compile(r"(?<!\d)(\d+)\s*[-xX×]\s*[⌀∅φΦØ]\s*\d")
_RE_FRAMEISH = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*([MLR]?)\s*([A-Z](?:\s*[MLR])?(?:\s+[A-Z](?:\s*[MLR])?)*)")
_RE_DIMISH = re.compile(
    r"[⌀∅φΦØ]?\s*\d+(?:\.\d+)?(?:\s*[±]\s*\d+(?:\.\d+)?|\s*\+\s*\d+(?:\.\d+)?\s*[/^]?\s*-?\s*\d+(?:\.\d+)?)?")


def _sig(text):
    """数值签名（与 xengine_refill.numeric_sig 同口径，简化）。"""
    try:
        p = ag_parse((text or "").strip())
        if not p or not p.get("ok"):
            return None
        t = p.get("tol") or {}
        return (p.get("kind"), p.get("nominal"), p.get("count"),
                t.get("mode"), t.get("sym"), t.get("up"), t.get("down"))
    except Exception:
        return None


def check_reading(text):
    """单段读数的断言。返回 failures: [{"test","token","reason"}]。"""
    t = (text or "").strip()
    out = []
    if not t:
        return out

    # T1 处数不合理
    for m in _RE_COUNT_PREFIX.finditer(t):
        n = int(m.group(1))
        if n > MAX_COUNT_HARD:
            out.append({"test": "T1_count_implausible", "token": m.group(0),
                        "reason": "%d 处 > %d，不可能是处数（疑似把「▽3」和「8-」粘成 38）"
                                  % (n, MAX_COUNT_HARD)})
        elif n > MAX_COUNT_SOFT:
            out.append({"test": "T1_count_warn", "token": m.group(0),
                        "reason": "%d 处 > 批次2 实测最大值 %d，可疑" % (n, MAX_COUNT_SOFT)})

    # T2 带符号/公差的尺寸必须可解析
    for m in _RE_DIMISH.finditer(t):
        tok = m.group(0).strip()
        if not re.search(r"[±+]", tok):
            continue
        try:
            p = ag_parse(tok)
        except Exception:
            p = None
        if not p or not p.get("ok"):
            out.append({"test": "T2_dim_unparseable", "token": tok,
                        "reason": "带公差的片段 annot_grammar 解析失败"})

    # T3 形位框片段必须能被 loose 解析
    #   只在「像形位框」时查（数字+可选M+字母串，且不是普通说明文本）
    for m in _RE_FRAMEISH.finditer(t):
        seg = m.group(0)
        letters = re.findall(r"[A-Z]", m.group(3) or "")
        if len(letters) < 1:
            continue
        try:
            fr = parse_frame_loose(seg)
        except Exception:
            fr = None
        if fr is None:
            out.append({"test": "T3_frame_unparsed", "token": seg,
                        "reason": "形如形位框（值+字母）但 parse_frame_loose 不认"})
    return out


def check_cross(text_a, text_b):
    """两份读数的交叉一致性：同口径签名应有交集（或的一方不一致）。"""
    out = []
    sa = _sig(text_a or "")
    sb = _sig(text_b or "")
    if sa and sb and sa != sb:
        out.append({"test": "T4_cross_mismatch", "token": "%r vs %r" % (text_a, text_b),
                    "reason": "两份读数数值签名不一致"})
    return out
