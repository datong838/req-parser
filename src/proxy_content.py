# -*- coding: utf-8 -*-
"""代理对象内容差分（M13 · 形位公差框 / 花键 / 倒角 / 基准字母）。

补的是"图元属性都相同、但代理对象**里面装的内容**不同"这一类差异。
此前 `dxf_diff` 只按 layer/bbox 比代理实体，看到的是"两边各有一个代理"，
看不到"框里的符号从平面度变成了圆度"。

## 实测依据（2026-11-26，`CAD图纸集_T01-T05.dxf`）

T01 两版（框架1 正确 / 框架5 待审）：

| 对象 | 正确版 | 待审版 |
|---|---|---|
| 形位公差框（7 段文本） | `j i 0.02 m 0.015 A A` | `j **r** 0.02 m 0.015 A A` |
| 新增公差框 | — | `r 0.02 B`、`h 0.025 C`、`b 0.05 B` |

第一格的 `i → r` 就是真值 **T01-6「该形状为平面，与圆形无关」**
（字库里 `i` 是平面度、`r` 是圆度；本模块只报码位变化，含义映射需字库，见能力边界）。

## 为什么不能按"最近位置"硬配

早前用 25mm 容差 + 纯距离贪心，把公差框和旁边的 `Ra 3.2` 配到了一起
（框架1 有 8 个代理、框架5 有 11 个，数量不等，先到先得必然错配）。
本模块的配对是**三段式**，内容键先行：

1. 内容完全相同的 → 配对（只可能"位置变了"）
2. 数值集合相同的 → 配对（差异在字母/符号码位上）
3. 同类、纯数值个数相同、位置在容差内 → 配对（数值本身变了）

每一段内再按距离贪心，且**跨类绝不配对**（公差框不会和粗糙度符号配）。

## 两条硬约束

1. **只报数据事实，不解释含义**：`i→r` 是确定的码位变化；"这代表平面改成圆"
   需要字库映射，本模块不猜（自检清单盲区 12/29）。
2. **配不上的一律显式列出**，按类聚合成一行，不静默丢弃（盲区 15）。
"""

import math
import re

import constants as C

# 纯数值（含小数）与单字母：形位公差框的最小构成
_NUM = re.compile(r"^[0-9]+(?:[.][0-9]+)?$")
_LETTER = re.compile(r"^[A-Za-z]$")
_ROUGH = re.compile(r"^\s*(?:Ra|Rz|R)\s*([0-9]+(?:[.][0-9]+)?)\s*$", re.I)
_TAPER = re.compile(r"^\s*([0-9]+(?:[.][0-9]+)?)\s*[:：]\s*([0-9]+(?:[.][0-9]+)?)\s*$")


def clean_text(s):
    """去掉私有区字符与控制符（CAD 字体常用 U+E000~U+F8FF 存符号，会干扰匹配）。"""
    if not s:
        return ""
    out = []
    for ch in str(s):
        o = ord(ch)
        if 0xE000 <= o <= 0xF8FF or o < 0x20 or o == 0x7F:
            continue
        out.append(ch)
    return " ".join("".join(out).split())


def _cmp_text(s):
    """比较用归一：私有区字符折叠为 □（同一符号不同码位视为相同），其余保留原样。

    **不能用 clean_text 比较**：那会把"一侧有符号、另一侧没有"也抹平，
    实测 T05 花键标注 `6*□9 EQS` vs `6*□ EQS` 的差异正好靠保留 □ 才看得出。
    """
    if not s:
        return ""
    out = []
    for ch in str(s):
        o = ord(ch)
        if 0xE000 <= o <= 0xF8FF:
            if not out or out[-1] != "\u25a1":
                out.append("\u25a1")
            continue
        if o < 0x20 or o == 0x7F:
            continue
        out.append(ch)
    return " ".join("".join(out).split())


def classify(texts):
    """按清理后的文本集合判定代理类型。

    返回 "roughness" | "taper" | "gdt_frame" | "datum" | "chamfer" | "spline" | "other"
    """
    ts = [clean_text(t) for t in texts]
    ts = [t for t in ts if t]
    if not ts:
        return "other"
    if len(ts) == 1:
        t = ts[0]
        if _ROUGH.match(t):
            return "roughness"
        if _TAPER.match(t):
            return "taper"
        if _LETTER.match(t):
            return "datum"
        if re.match(r"^[Cc]\s*[0-9]+(?:[.][0-9]+)?$", t):
            return "chamfer"
        return "other"
    # 花键/齿轮标注优先：含 * / EQS / GB/T 的调用说明不是形位公差框
    # （实测 T05 `6*□9 EQS / v / □18 / x / 2` 会被"数字+单字母"规则误判成公差框）
    if any("*" in t or "EQS" in t.upper() or "GB/T" in t.upper() for t in ts):
        return "spline"
    has_num = any(_NUM.match(t) for t in ts)
    has_letter = any(_LETTER.match(t) for t in ts)
    if has_num and has_letter:
        return "gdt_frame"
    return "other"


def _nums(texts):
    return tuple(sorted(clean_text(t) for t in texts if _NUM.match(clean_text(t))))


def _letters(texts):
    return tuple(sorted(clean_text(t) for t in texts if _LETTER.match(clean_text(t))))


def content_key(rec):
    """配对资格键：**只含"不该变"的部分**。

    公差框的键只取数值（0.02/0.015）——字母码位恰恰是要比较的内容，
    放进键里会让"符号改了"变成"配不上 → 增删"，丢掉"改成了什么"。
    """
    ts = rec["texts"]
    if rec["kind"] == "gdt_frame":
        return ("gdt", _nums(ts))
    if rec["kind"] == "datum":
        return ("datum", _letters(ts))
    if rec["kind"] == "roughness":
        m = _ROUGH.match(clean_text(ts[0])) if ts else None
        return ("roughness", m.group(1) if m else "")
    if rec["kind"] == "taper":
        m = _TAPER.match(clean_text(ts[0])) if ts else None
        return ("taper", "%s:%s" % (m.group(1), m.group(2)) if m else "")
    return (rec["kind"], tuple(sorted(clean_text(t) for t in ts)))


def extract(entities, doc):
    """抽取全部可解码代理对象。`doc` 必传（文本编码随 DXF 版本变，见 symbol_probe）。"""
    from ezdxf.proxygraphic import ProxyGraphic
    from ezdxf import bbox

    recs, skipped = [], {}
    for e in entities:
        try:
            if e.dxftype() != "ACAD_PROXY_ENTITY":
                continue
        except Exception:
            continue

        def _skip(reason):
            skipped[reason] = skipped.get(reason, 0) + 1

        data = getattr(e, "proxy_graphic", None)
        if not data:
            _skip("no_proxy_graphic")
            continue
        try:
            vs = list(ProxyGraphic(data, doc).virtual_entities())
        except Exception:
            _skip("decode_error")
            continue

        texts, n_poly, n_hatch, hmax = [], 0, 0, 0.0
        for v in vs:
            t = v.dxftype()
            if t == "TEXT":
                texts.append(v.dxf.text)
                try:
                    hmax = max(hmax, float(v.dxf.get("height", 0) or 0))
                except Exception:
                    pass
            elif t == "POLYLINE":
                n_poly += 1
            elif t == "HATCH":
                n_hatch += 1
        if not texts:
            _skip("no_text")
            continue

        try:
            bb = bbox.extents([e])
            center = (bb.center.x, bb.center.y) if bb.has_data else (0.0, 0.0)
        except Exception:
            center = (0.0, 0.0)

        rec = {
            "handle": str(e.dxf.get("handle", "")),
            "layer": e.dxf.get("layer", ""),
            "center": center,
            "texts": texts,
            "n_poly": n_poly,
            "n_hatch": n_hatch,
            "height": hmax,
        }
        rec["kind"] = classify(texts)
        rec["key"] = content_key(rec)
        recs.append(rec)
    return recs, skipped


def _norm(rec, origin):
    return (rec["center"][0] - origin[0], rec["center"][1] - origin[1])


def _dist(a, b, ao, bo):
    ax, ay = _norm(a, ao)
    bx, by = _norm(b, bo)
    return math.hypot(ax - bx, ay - by)


def _greedy(items, tol):
    """items: [(dist, i, j)] → 一对一配对，距离升序，确定性。

    `tol` 可为 None：此时不做距离上限，仅靠调用方已按内容键筛选过的候选
    （候选已按"高度折算容差"过滤）。
    """
    items = sorted(items)
    ua, ub, pairs = set(), set(), []
    for d, i, j in items:
        if i in ua or j in ub or (tol is not None and d > tol):
            continue
        ua.add(i)
        ub.add(j)
        pairs.append((i, j))
    return pairs


def _pair(a_recs, b_recs, a_origin, b_origin, tol=None):
    """三段式配对，返回 (pairs, only_a, only_b)。容差默认按文本高度折算。"""
    pairs = []
    used_a, used_b = set(), set()

    def _run(pred):
        cand = []
        for i, a in enumerate(a_recs):
            if i in used_a:
                continue
            for j, b in enumerate(b_recs):
                if j in used_b or a["kind"] != b["kind"] or not pred(a, b):
                    continue
                cand.append((round(_dist(a, b, a_origin, b_origin), 3), i, j))
        for i, j in _greedy(cand, tol):
            used_a.add(i)
            used_b.add(j)
            pairs.append((a_recs[i], b_recs[j]))

    # 段1：内容完全相同（含字母），只可能位置不同
    _run(lambda a, b: a["key"] == b["key"]
         and tuple(sorted(map(clean_text, a["texts"])))
         == tuple(sorted(map(clean_text, b["texts"]))))
    # 段2：配对键相同（数值集合相同）→ 差异在字母码位
    _run(lambda a, b: a["key"] == b["key"])
    # 段3：同类 + 纯数值个数相同 → 数值本身变了
    _run(lambda a, b: len(_nums(a["texts"])) == len(_nums(b["texts"])))

    only_a = [r for i, r in enumerate(a_recs) if i not in used_a]
    only_b = [r for j, r in enumerate(b_recs) if j not in used_b]
    return pairs, only_a, only_b


_KIND_CN = {
    "gdt_frame": "形位公差框", "datum": "基准字母", "chamfer": "倒角标注",
    "spline": "花键标注", "roughness": "粗糙度符号", "taper": "锥度符号",
    "other": "其它代理对象",
}


def _multi_diff(a_texts, b_texts):
    """多重集差：返回 (仅A有, 仅B有)，顺序确定。"""
    from collections import Counter
    ca = Counter(_cmp_text(t) for t in a_texts)
    cb = Counter(_cmp_text(t) for t in b_texts)
    only_a = sorted((ca - cb).elements())
    only_b = sorted((cb - ca).elements())
    return only_a, only_b


def diff_proxies(a_recs, b_recs, a_origin, b_origin, tol=None, kinds=None):
    """双版代理内容差分。

    返回 {"pairs": n, "findings": [...], "only_a": [...], "only_b": [...]}
    发现分两种：`内容变化`（配对上了但内容不同）、`仅一侧有`（按类聚合）。
    """
    if kinds is not None:
        kinds = set(kinds)
        a_recs = [r for r in a_recs if r["kind"] in kinds]
        b_recs = [r for r in b_recs if r["kind"] in kinds]
    pairs, only_a, only_b = _pair(a_recs, b_recs, a_origin, b_origin, tol)

    findings = []
    for a, b in pairs:
        oa, ob = _multi_diff(a["texts"], b["texts"])
        if not oa and not ob:
            continue
        x, y = b["center"]
        if len(oa) == 1 and len(ob) == 1:
            parts = ["%r → %r" % (oa[0], ob[0])]
        else:
            parts = []
            if oa:
                parts.append("去掉 %s" % "、".join(repr(t) for t in oa))
            if ob:
                parts.append("新增 %s" % "、".join(repr(t) for t in ob))
        findings.append({
            "check": "代理内容差分", "level": "diff", "kind": a["kind"],
            "handles": (a["handle"], b["handle"]),
            "pos": (round(x, 1), round(y, 1)),
            "removed": oa, "added": ob,
            "text": "%s @(%.1f,%.1f) 内容变化：%s（符号码位含义需字库解释）"
                    % (_KIND_CN.get(a["kind"], a["kind"]), x, y, "；".join(parts)),
        })

    def _group(recs, which):
        out = []
        by_kind = {}
        for r in recs:
            by_kind.setdefault(r["kind"], []).append(r)
        for kind in sorted(by_kind):
            # 按 handle 排序：输出不随"实体在文件里的先后顺序"变化（确定性）
            rs = sorted(by_kind[kind], key=lambda r: r["handle"])
            sample = []
            for r in rs[:3]:
                t = " ".join(clean_text(x) for x in r["texts"]) or "(空)"
                sample.append("%s@(%.1f,%.1f)" % (t, r["center"][0], r["center"][1]))
            out.append({
                "check": "代理内容差分", "level": "diff", "kind": kind,
                "text": "仅%s有 %d 个%s：%s%s"
                        % (which, len(rs), _KIND_CN.get(kind, kind),
                           "、".join(sample), " 等" if len(rs) > 3 else ""),
            })
        return out

    findings += _group(only_a, "前一版")
    findings += _group(only_b, "后一版")
    return {"pairs": len(pairs), "findings": findings,
            "only_a": only_a, "only_b": only_b}


def summarize(recs, skipped=None):
    by_kind = {}
    for r in recs:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    return {"n": len(recs), "by_kind": by_kind, "skipped": dict(skipped or {})}
