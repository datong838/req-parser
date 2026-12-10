# -*- coding: utf-8 -*-
"""seq_marks.py — BOM 序号识别：同列/同行连续数字 → 移 aux（不判废、不丢弃）。

为什么有这个模块（2026-12-10 全批实测）
--------------------------------------
P5 的 `p4_sweep.F1` 用「bbox 短边 <22px」判废单数字，全批会判废 33 条。
逐条查 bbox 后发现：H67A `4/3/2/1`（x 中心 2773~2774，y 1890→1986）、
H66A三排 `4/3/2`、H66A二排 `4/3/2/1`、761 `4/2` 全是**同列或同行的递减序列**
—— 那是零件的 BOM 序号（引线标号），**既不是碎片，也不是尺寸**。

所以：
- 判"碎片"再丢弃 → 归因错，序号是结构信息，丢掉会少东西
- 正解是**域重判**：dimension → seq_mark，仍在 items、仍 review_required，
  但分流进 aux_queue（参考信息），不占"标注待人工"

纪律
----
- 只拣 `domain=dimension` 且 `review_required=True` 的单数字 `1..9`
- 三条确定性判据同时成立才动（宁漏不误杀）：
  ① 同页同列（x 中心接近）或同行（y 中心接近）
  ② 簇内 token 排序后存在**步长 1 的连续 run 且长度 >= 3**
  ③ 簇内字高（bbox 短边）相对差 <= 40%，相邻间距 <= 4×中位间距
- **不改 token、不改 review_required、不删条目**：只改 domain 并留 superseded_domain
- 原因码 C024_SEQ_INDEX_AUX（C023 已是 OCR 碎片，C022 已是聚焦符号单票）
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

REASON_CODE = "C024_SEQ_INDEX_AUX"

_RE_SINGLE = re.compile(r"^[1-9]$")

MIN_RUN = 3            # 连续序列最短长度：2 个连续数字太容易巧合
TOL_FACTOR = 1.5       # 列/行容差 = 1.5 × 字高
MIN_TOL = 12.0         # px@300 下限
MAX_SHORT_RATIO = 0.40  # 同簇字高相对差上限
GAP_FACTOR = 4.0       # 相邻间距 / 中位间距 上限（防跨视图误聚）


def _box(it: Dict[str, Any]) -> Optional[List[float]]:
    bb = it.get("bbox") or []
    if len(bb) != 4:
        return None
    try:
        x0, y0, x1, y1 = [float(v) for v in bb]
    except (TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _cx(b): return (b[0] + b[2]) / 2.0
def _cy(b): return (b[1] + b[3]) / 2.0
def _height(b): return b[3] - b[1]   # 字高用纵向尺寸：数字 1 天然窄，短边不可靠


def _clusters(cands, axis: str, tol: float):
    """沿 axis（'x'=同列 / 'y'=同行）按中心值聚类：中心差 <= tol 视为同一列/行。

    单链聚类（排序后比相邻），比 DBSCAN 可预测、无需依赖。
    """
    key = _cx if axis == "x" else _cy
    out: List[List[Dict[str, Any]]] = []
    for c in sorted(cands, key=lambda c: key(c["box"])):
        if out and key(c["box"]) - key(out[-1][-1]["box"]) <= tol:
            out[-1].append(c)
        else:
            out.append([c])
    return out


def _longest_run(cluster: List[Dict[str, Any]], axis: str):
    """簇内按另一轴排序，找最长「值步长 1」连续段。返回 (run_list, values) 或 None。"""
    key = _cy if axis == "x" else _cx
    seq = sorted(cluster, key=lambda c: key(c["box"]))
    # 同 y 的重复（同位置两条）先去重，保留第一条
    dedup, seen = [], set()
    for c in seq:
        k = (round(_cx(c["box"])), round(_cy(c["box"])), c["val"])
        if k in seen:
            continue
        seen.add(k)
        dedup.append(c)
    seq = dedup
    if len(seq) < MIN_RUN:
        return None

    best: List[Dict[str, Any]] = []
    cur: List[Dict[str, Any]] = []
    step = 0
    for c in seq:
        if not cur:
            cur = [c]
            step = 0
            continue
        d = c["val"] - cur[-1]["val"]
        if abs(d) == 1 and (step == 0 or d == step):
            # 方向必须一致：4→3→2→1 是递减序号，4→3→4 不是序列
            step = d
            cur.append(c)
        else:
            if len(cur) > len(best):
                best = cur
            cur = [c]
            step = 0
    if len(cur) > len(best):
        best = cur
    if len(best) < MIN_RUN:
        return None
    return best


def _geometry_ok(run: List[Dict[str, Any]], axis: str) -> bool:
    """字高一致 + 间距差别不悬殊：防把两个视图里的同 x 巧合聚成一列。"""
    shorts = [_height(c["box"]) for c in run]
    med = sorted(shorts)[len(shorts) // 2]
    if med <= 0:
        return False
    if max(abs(s - med) for s in shorts) / med > MAX_SHORT_RATIO:
        return False
    key = _cy if axis == "x" else _cx
    gaps = []
    vals = sorted((key(c["box"]) for c in run))
    for a, b in zip(vals, vals[1:]):
        d = b - a
        if d <= 0:
            return False
        gaps.append(d)
    if not gaps:
        return False
    med_gap = sorted(gaps)[len(gaps) // 2]
    return max(gaps) <= GAP_FACTOR * med_gap


def find_runs(items: Sequence[Dict[str, Any]],
              page: Optional[int] = None) -> List[Dict[str, Any]]:
    """找 BOM 序号带。返回 [{page, axis, values, items:[...]}]。"""
    cands: List[Dict[str, Any]] = []
    for it in items or []:
        if (it.get("domain") or "") != "dimension":
            continue
        if not it.get("review_required"):
            continue
        tok = (it.get("token") or "").strip()
        if not _RE_SINGLE.match(tok):
            continue
        if page is not None and it.get("page") not in (None, page):
            continue
        b = _box(it)
        if not b:
            continue
        cands.append({"it": it, "box": b, "val": int(tok), "page": it.get("page")})

    if len(cands) < MIN_RUN:
        return []

    by_page: Dict[Any, List[Dict[str, Any]]] = {}
    for c in cands:
        by_page.setdefault(c["page"], []).append(c)

    out: List[Dict[str, Any]] = []
    for pg, group in by_page.items():
        if len(group) < MIN_RUN:
            continue
        med_short = sorted(_height(c["box"]) for c in group)[len(group) // 2]
        tol = max(MIN_TOL, TOL_FACTOR * med_short)
        for axis in ("x", "y"):          # x=同列（竖排序号），y=同行（横排序号）
            for cl in _clusters(group, axis, tol):
                if len(cl) < MIN_RUN:
                    continue
                run = _longest_run(cl, axis)
                if not run or not _geometry_ok(run, axis):
                    continue
                out.append({
                    "page": pg, "axis": "col" if axis == "x" else "row",
                    "values": [c["val"] for c in run],
                    "items": [c["it"] for c in run],
                    "box_short": round(med_short, 1),
                })
    return out


def sweep(items: Sequence[Dict[str, Any]], page: Optional[int] = None,
          log=None) -> int:
    """把识别出的序号带移出标注队列（domain → seq_mark）。返回条数。"""
    n = 0
    seen = set()
    for grp in find_runs(items, page=page):
        vals = grp["values"]
        for it in grp["items"]:
            k = id(it)
            if k in seen:
                continue
            seen.add(k)
            it["superseded_domain"] = it.get("domain")
            it["domain"] = "seq_mark"
            it["role"] = "sequence_index"
            # kind 刻意写 unknown_sequence：2026-12-10 探针实测 12 条全在右下标题栏
            # （rx≈0.79, ry≈0.76~0.82），紧邻 `10、表面处理`/`11`/`12、测试要求`。
            # 是 BOM 零件号、修订行号还是检验项编号，本模块**不猜**，只保位置事实。
            it["seq_run"] = {"page": grp["page"], "axis": grp["axis"],
                             "values": vals, "n": len(vals),
                             "kind": "unknown_sequence"}
            it["resolved_by"] = "P6:SEQ_MARK_AUX"
            it["note"] = ((it.get("note") or "") +
                          "｜连续单数字带（%s %s 连续 %d 个）移参考队列，非尺寸非碎片"
                          % (grp["axis"], "/".join(str(v) for v in vals), len(vals))).strip("｜")
            l4 = dict(it.get("l4") or {})
            l4.update(decision="not_required", chosen=None, reason_code=REASON_CODE,
                      note="同%s连续单数字带 %s，归属未定（非尺寸），不占标注队列" % (
                          "列" if grp["axis"] == "col" else "行",
                          "→".join(str(v) for v in vals)),
                      provisional=True)
            it["l4"] = l4
            n += 1
        if log:
            log("[SEQ] %s %s 连续 %d 个 %s → aux" % (
                grp["page"], grp["axis"], len(vals), vals))
    return n


__all__ = ["find_runs", "sweep", "REASON_CODE", "MIN_RUN"]
