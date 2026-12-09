# -*- coding: utf-8 -*-
"""evidence — L3：多通道互证 → 票型 + 置信；给不出的，排进 L4 工单。

为什么单独一层
--------------
`crosscheck.fuse` 已经把"三票互证"的纪律踩实了（弃权≠反对、1 票不升格、
全无输出 fail-closed），但它作用在**OCR token** 上。契约的字段（dia/kind/tol）
同样需要互证，只是长期没接：`feature.status` 之前只由"有没有匹配圆"一个条件决定，
等于把单源当定论。

本模块把同一套票型语义下沉到**字段级**，并明确一件事：
**单源最多算线索，不算确认。**

票型与去向
----------
AUTO_PASS / ACCEPT  → 定论
SINGLE              → 1 票，进 L4（或人工）
CONFLICT            → ≥2 票不一致，进 L4 裁决（不挑一个信）
NO_EVIDENCE         → 0 票，进 L4

置信公式（可解释，不玄学）
--------------------------
    conf = agree / max(avail, 1)
    n <= 1     → conf = min(conf, 0.5)      单源上限 0.5
    n < avail  → conf *= 0.9                有通道弃权，打折
    agree != n → conf *= 0.5                有分歧，再打折

为什么单源上限 0.5：本项目实测——39 条 φ 的**数值**有两条独立证据
（CAD measurement + 标注文本），而**类型**只有一条（图内圆）。
所以数值能定论、类型必须待定。这不是拍脑袋，是数据决定的。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tol_compare as tc

VERDICTS = ("AUTO_PASS", "ACCEPT", "SINGLE", "CONFLICT", "NO_EVIDENCE")
SETTLED = ("AUTO_PASS", "ACCEPT")
NUM_TOL = 0.01          # 直径比较容差 mm（与 feature_extract 的 measurement 一致性判定同源）


def jsonable(v):
    """把 Tol 这类对象转成可序列化的字符串（工单要落 JSON）。

    不直接用 repr：工单是给人/给 L4 看的，`Tol(kind='letter', code='H7', ...)`
    这种串读起来费劲，且把内部字段名泄露进产物。
    """
    if isinstance(v, tc.Tol):
        if v.kind == "letter" and v.code:
            return v.code
        if v.kind == "asymmetric":
            return "%s/%s" % (v.up, v.low)
        if v.kind == "symmetric":
            return "±%s" % v.up
        if v.kind == "general":
            return v.gb_clause or "general"
        return v.kind or "unknown"
    return v


def _same(field, a, b):
    """同一字段两个读数是否"同一个值"。按字段类型选比较器。"""
    if field == "tol":
        try:
            ta = a if isinstance(a, tc.Tol) else tc.parse(a)
            tb = b if isinstance(b, tc.Tol) else tc.parse(b)
            return tc.tol_eq(ta, tb)
        except Exception:                # noqa: BLE001 —— 比较器崩了要当"不比"，不是"相等"
            return False
    if field in ("dia", "value") and isinstance(a, (int, float)) \
            and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= NUM_TOL
    return a == b


def tally(field, votes, avail=None):
    """→ {verdict, conf, n, agree, avail, value, why}

    `votes` = [(channel, value, ref)]；`avail` = 本图该字段**可用**的独立通道数
    （默认取 len(votes)，但调用方应尽量给真实可用数：有通道弃权时 avail > n）。
    """
    votes = [v for v in votes if v[1] is not None]
    n = len(votes)
    avail = max(int(avail if avail is not None else n), n, 1)

    if n == 0:
        return {"verdict": "NO_EVIDENCE", "conf": 0.0, "n": 0, "agree": 0,
                "avail": avail, "value": None,
                "why": "没有任何通道给出读数"}
    if n == 1:
        ch, val, _ref = votes[0]
        return {"verdict": "SINGLE", "conf": min(1.0 / avail, 0.5), "n": 1,
                "agree": 1, "avail": avail, "value": jsonable(val),
                "why": "只有 %s 一个通道（单源最多算线索，不算确认）" % ch}

    base = votes[0][1]
    agree = sum(1 for _c, v, _r in votes if _same(field, base, v))
    if agree == n:
        conf = agree / float(avail)
        if n < avail:
            conf *= 0.9
        verdict = "AUTO_PASS" if n >= avail else "ACCEPT"
        return {"verdict": verdict, "conf": round(conf, 4), "n": n, "agree": agree,
                "avail": avail, "value": jsonable(base),
                "why": "%d 个通道一致" % n}

    # 有分歧：不搞多数表决（2:1 时多数也可能是错的那个）
    vals = [{"channel": c, "value": jsonable(v), "ref": r} for c, v, r in votes]
    return {"verdict": "CONFLICT", "conf": 0.0, "n": n, "agree": agree,
            "avail": avail, "value": None,
            "why": "通道读数不一致：%s" % "；".join(
                "%s=%r" % (x["channel"], x["value"]) for x in vals),
            "votes": vals}


def feature_votes(feat):
    """从一条 feature 里抽各字段的票。→ {field: tally_result}

    通道说明（这是"独立"的定义，不是随便凑数）：
      dia:  cad_measurement ← DIMENSION 的 measurement（CAD 按真实几何算出来的）
            dim_text        ← 标注显示文本（作者打的字符）
            两者独立：作者可改文本（override），几何可改而文本没改——两种分裂都会被抓住
      kind: circle          ← 图内是否有直径匹配的圆（几何证据）
            dimtype         ← DXF dimtype 的 0x80 位（CAD 写文件时的类型声明）
            两票独立：一个看几何、一个看类型位。互证 → ACCEPT；互斥 →
            CONFLICT（如"类型位说直径但找不到圆"= 值得人看的分歧）
      tol:  dim_text        ← 标注尾部公差串（唯一来源）
    """
    out = {}
    ev = feat.get("_evidence") or {}

    dia_votes = []
    if ev.get("measurement") is not None:
        dia_votes.append(("cad_measurement", ev["measurement"], ev.get("dim_ref")))
    if ev.get("text_dia") is not None:
        dia_votes.append(("dim_text", ev["text_dia"], ev.get("dim_ref")))
    out["dia"] = tally("dia", dia_votes, avail=2)

    kind_votes = []
    if ev.get("circle_dia") is not None:
        kind_votes.append(("circle", "hole", ev.get("circle_ref")))
    # dimtype 票：CAD 的类型位（0x80=直径）。**只在"该图支持此位"时投**。
    #
    # 2026-11-26 实测出两种出图习惯：
    #   留出集（5 组）：60%+ 的 φ 标注带直径位 → 通道有效
    #   开发集（T01–T05）：39 条 φ 里 37 条是线性位（用 %%c 文本前缀表达直径，
    #   不设类型位）→ 通道在该图上**不可用**
    # 若强行投反对票，开发集 37 条全变假 CONFLICT。所以通道可用性由整图统计决定
    # （φ 标注的直径位占比 ≥ 阈值才启用），存 _evidence["dimtype_usable"]。
    if ev.get("dimtype_usable"):
        kind_votes.append(("dimtype", "hole" if ev.get("dimtype_dia") else "NOT-hole",
                           ev.get("dim_ref")))
    out["kind"] = tally("kind", kind_votes,
                        avail=2 if ev.get("dimtype_usable") else 1)

    tol_votes = []
    if ev.get("tol_raw"):
        tol_votes.append(("dim_text", ev["tol_raw"], ev.get("dim_ref")))
    out["tol"] = tally("tol", tol_votes, avail=1)
    return out


def l4_queue(feats, conf_min=0.9):
    """L3 定不了的，排成 L4 工单。→ [item]

    `item` 里必须写清"为什么升级"和"L4 该查什么"，否则 L4 拿到也做不了。
    """
    out = []
    for f in feats or []:
        votes = feature_votes(f)
        pending = []
        for field, r in votes.items():
            if r["verdict"] in SETTLED and r["conf"] >= conf_min:
                continue
            pending.append({
                "field": field,
                "verdict": r["verdict"],
                "conf": r["conf"],
                "n": r["n"],
                "value": r["value"],
                "why": r["why"],
                "ask": _ask(field, r),
            })
        if pending:
            out.append({
                "fid": f.get("fid"),
                "part_id": f.get("part_id"),
                "anchor": f.get("anchor"),
                "pending": pending,
            })
    return out


def _ask(field, r):
    """L4 该回答什么。写成"问题"而不是"字段名"，否则 L4 只会复述。"""
    if field == "kind":
        return ("这个 φ%s 的特征是内孔、外圆（轴径）还是螺纹大径？"
                "判断依据是图上哪一处几何/标注？"
                % (r.get("value") if r.get("value") is not None else "?"))
    if field == "tol":
        return "这条公差的配合性质与等级是什么？图上写作什么？"
    if field == "dia":
        return "这个直径的真实数值是多少？各通道读数为何不一致？"
    return "该字段应取什么值？依据是什么？"


def stats(queue, feats):
    """→ 汇总：多少字段定论、多少进 L4、按票型分布。"""
    from collections import Counter
    v = Counter()
    total_fields = 0
    for f in feats or []:
        for r in feature_votes(f).values():
            total_fields += 1
            v[r["verdict"]] += 1
    n_pending = sum(len(x["pending"]) for x in queue)
    return {"fields": total_fields,
            "settled": total_fields - n_pending,
            "to_l4": n_pending,
            "by_verdict": dict(v),
            "settled_rate": round((total_fields - n_pending) / float(total_fields), 4)
            if total_fields else 0.0}


def render(queue, st):
    L = ["L3 互证 → 置信（L4 工单）", "=" * 72]
    L.append("字段 %d ｜ 定论 %d ｜ 进 L4 %d ｜ 定论率 %.1f%%"
             % (st["fields"], st["settled"], st["to_l4"], st["settled_rate"] * 100))
    L.append("票型分布：%s" % "、".join("%s %d" % (k, v)
                                       for k, v in sorted(st["by_verdict"].items())))
    if queue:
        L.append("")
        L.append("进 L4 的原因（按字段聚合）：")
        from collections import Counter
        c = Counter(p["verdict"] for x in queue for p in x["pending"])
        for k, v in c.most_common():
            L.append("  · %-14s %d 条" % (k, v))
        L.append("")
        L.append("前 3 条工单样例：")
        for x in queue[:3]:
            for p in x["pending"]:
                L.append("  %s %s: [%s conf=%.2f] %s"
                         % (x["fid"], p["field"], p["verdict"], p["conf"],
                            p["ask"][:60]))
    return "\n".join(L)
