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
# 形位框片段：数值 + 可选材料条件 + 基准字母串
#   分开写 `A B C`、`A BⓂ CⓂ`、连写 `ABCM`、带圈 `AⓁBⓂCⓁ` 均可
_LETSP = r"[A-ZⓂⓁⓇ](?:\s*[MLⓂⓁⓇ])?"
_RE_FRAMEISH = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*([MLRⓂⓁⓇ]?)\s*("
    + _LETSP + r"(?:\s*" + _LETSP + r"){0,5})(?![A-Za-zⓂⓁⓇ])")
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
    #   只在「像形位框」时查：要么 ≥2 个基准字母，要么有基准级材料条件（去空格后 M/L/R 跟在基准后）；
    #   只有 1 个孤立字母的 `10 A`、`0.5 C` 是普通「值+字母」片段，不是形位框，不查
    for m in _RE_FRAMEISH.finditer(t):
        seg = m.group(0)
        # 去空格后扫一遍：字母是基准，后随的 M/L/R 是上一基准的材料条件
        _flat = "".join((m.group(3) or "").split())
        _nd = 0
        _has_datum_mod = False
        for _ch in _flat:
            if _ch in "MLRⓂⓁⓇ":
                if _nd:
                    _has_datum_mod = True
                continue
            _nd += 1
        if _nd < 2 and not (_nd >= 1 and _has_datum_mod):
            continue
        try:
            fr = parse_frame_loose(seg)
        except Exception:
            fr = None
        if fr is None:
            out.append({"test": "T3_frame_unparsed", "token": seg,
                        "reason": "形如形位框（值+字母）但 parse_frame_loose 不认"})

    out += check_semantics(t)
    return out


# ---------------- 语义级断言（KB 读懂后判「不对劲」→ 回喂重读）--------------
# 2026-12-14 用户：VLM 负责看清，KB 负责读懂；KB 读着不对劲就让 VLM 重新读。

# 表面结构/粗糙度代号允许值：旧国标光洁度等级 1~14 + GB/T 1031 的 Ra 取值序列
_GRADE_OK = set(range(1, 15)) | {0.006, 0.008, 0.010, 0.012, 0.015, 0.018, 0.020,
                                  0.025, 0.032, 0.040, 0.050, 0.063, 0.080, 0.100,
                                  0.125, 0.160, 0.200, 0.250, 0.320, 0.400, 0.500,
                                  0.630, 0.800, 1.0, 1.25, 1.6, 2.0, 2.5, 3.2, 4.0,
                                  5.0, 6.3, 8.0, 10.0, 12.5, 16.0, 20.0, 25.0, 31.5,
                                  40.0, 50.0, 63.0, 80.0, 100.0}
_RE_SURF_NUM = re.compile(r"(?:三角形?|▽|⌵)[^\d]{0,16}?(\d+(?:\.\d+)?)")
_SHAPE_TOL = ("直线度", "平面度", "圆度", "圆柱度", "线轮廓度", "面轮廓度")


# ---------------- 表面结构（倒三角）数字的判据（2026-12-15 用户裁决）--------------
# R1 GB/T 131 / ISO 1302 要求写「参数代号+数值」(Ra 1.6)；裸数字倒三角(▽14)不是规范新标写法
#    → 不能默认当粗糙度等级（可能旧标或企业混标/序号）
# R2 同图同块同形 → 判据一致：只要有一个越界(>14 或 <1，如 ▽18) 就整组证伪
# R3 需同页 Ra/Rz 语境互证
# R4 松公差(±≥0.1) + 镜面级(≥12) → 工艺别扭 → 倾向不是真光洁度
_RE_BARE_TRI = re.compile(r"[▽◁△√]\s*(\d+(?:\.\d+)?)")
_RE_RA_PARAM = re.compile(r"Ra\s*\d|Rz\s*\d")


def surface_grade_verdict(text, same_drawing_texts=None):
    """倒三角里的数字能不能当「光洁度等级」——按用户裁决的四条判据。

    返回 {"is_grade": bool, "grades": [n], "reasons": [...], "suspect": "序号|旧标|不足"}
    same_drawing_texts: 同一图/页内其它单元的文本（用于 R2/R3 互证），可为 None。
    """
    t = text or ""
    grades = [float(m.group(1)) for m in _RE_BARE_TRI.finditer(t)]
    reasons = []
    if not grades:
        return {"is_grade": False, "grades": [], "reasons": ["无倒三角数字"], "suspect": None}
    others = same_drawing_texts or []
    all_g = grades[:]
    for o in others:
        all_g += [float(m.group(1)) for m in _RE_BARE_TRI.finditer(o or "")]
    over = [g for g in all_g if g > 14 or g < 1]
    has_ra = bool(_RE_RA_PARAM.search(t)) or any(_RE_RA_PARAM.search(o or "") for o in others)
    if over:
        reasons.append("R2 同图/同块有越界值 %s → 整组「数字=光洁度等级」证伪（当序号/块属性）" % over[:5])
        return {"is_grade": False, "grades": grades, "reasons": reasons, "suspect": "序号"}
    if not has_ra:
        reasons.append("R1/R3 裸数字倒三角（无 Ra/Rz 参数代号）→ 非规范新标写法，不能默认当光洁度等级；缺同页语境互证")
        return {"is_grade": False, "grades": grades, "reasons": reasons, "suspect": "旧标或序号（未证）"}
    reasons.append("R1/R3 有 Ra/Rz 语境互证 → 可作旧标光洁度等级")
    return {"is_grade": True, "grades": grades, "reasons": reasons, "suspect": None}


def check_semantics(text):
    """语义级断言（KB 的口径）：读出来的东西「按国标讲不通」→ 红。"""
    t = text or ""
    out = []
    for m in _RE_SURF_NUM.finditer(t):
        try:
            n = float(m.group(1))
        except Exception:
            continue
        if n not in _GRADE_OK:
            out.append({"test": "T5_surface_grade_invalid", "token": m.group(0).strip(),
                        "reason": "表面结构/粗糙度代号 %g 不在国标取值（旧等级 1~14 / Ra 序列）"
                                  "—— 疑似把邻近数字读进来了" % n})
    if "基准" in t:
        for w in _SHAPE_TOL:
            if w in t:
                out.append({"test": "T6_form_tol_with_datum", "token": w,
                            "reason": "%s 是形状公差，按 GB/T 1182 不得带基准 —— "
                                      "疑似把别的框/别的条目的基准串进来了" % w})
                break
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
