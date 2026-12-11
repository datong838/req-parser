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

import math
import re
from typing import Any, Dict, List, Optional, Sequence

REASON_CODE = "C024_SEQ_INDEX_AUX"

_RE_SINGLE = re.compile(r"^[1-9]$")
# 对角分支的候选口径：**额外接受两位数**（12~17 这类）。
# 刻意与 col/row 分开 —— col/row 维持单数字（现有 12 条口径不变），
# 对角的判据更严（角度一致 + 间距均匀 + 无歧义），才敢吃两位数。
_RE_DIAG = re.compile(r"^[1-9]\d?$")

MIN_RUN = 3            # 连续序列最短长度：2 个连续数字太容易巧合
TOL_FACTOR = 1.5       # 列/行容差 = 1.5 × 字高
MIN_TOL = 12.0         # px@300 下限
MAX_SHORT_RATIO = 0.40  # 同簇字高相对差上限
GAP_FACTOR = 4.0       # 相邻间距 / 中位间距 上限（防跨视图误聚）

# ---- 对角/任意方向（2026-12-11 轮次 18）----
# 实测 G68 L-2 的 `12,13,14,15,16,17`：x、y 同时递增（约 22° 斜线），
# 值步长 1、间距 140~191px、cv=0.12。尺寸链不会正好连续递增 → 是编号。
DIAG_MAX_ANG = 15.0    # 相邻两步的角度差上限（度）
DIAG_MAX_CV = 0.5      # 间距变异系数上限（std/mean）
DIAG_STEP_K = 10.0     # 单步距离 ≤ 10 × 中位字高（12→13=191px≈8.5h，17→18=330px 被排除）
DIAG_AMBIG_K = 1.5     # 下一号有多个候选时，最近/次近 至少差这么多倍才算无歧义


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


def _diag_runs(group, med_short: float, used: set) -> List[Dict[str, Any]]:
    """对角 / 任意方向的连续编号（2026-12-11 轮次 18）。

    与 col/row 的区别：不要求 x 或 y 相同，只要求
      ① 值步长 1（贪心取最近的下一号）
      ② 相邻两步**角度一致**（差 ≤ DIAG_MAX_ANG）
      ③ 相邻间距**均匀**（cv ≤ DIAG_MAX_CV）
      ④ 下一号若有多个候选，最近的必须明显更近（否则算歧义，放弃）

    宁可漏抓：误抓一条真尺寸 = 把标注从交付里删掉。
    实际处置仍是「移 aux + 留痕」，不判废、不改 token、不丢条目（D-24）。
    """
    cand = [c for c in group if id(c["it"]) not in used and c["val"] > 0]
    if len(cand) < MIN_RUN:
        return []
    max_step = DIAG_STEP_K * (med_short or 20.0)
    by_val: Dict[int, List[Dict[str, Any]]] = {}
    for c in cand:
        by_val.setdefault(c["val"], []).append(c)

    def dist(a, b):
        return ((_cx(a["box"]) - _cx(b["box"])) ** 2
                + (_cy(a["box"]) - _cy(b["box"])) ** 2) ** 0.5

    out: List[Dict[str, Any]] = []
    taken: set = set()
    for start in sorted(cand, key=lambda z: z["val"]):
        if id(start) in taken:
            continue
        chain = [start]
        cur = start
        while True:
            nxt = [c for c in by_val.get(cur["val"] + 1, []) if id(c) not in taken]
            if not nxt:
                break
            best = min(nxt, key=lambda c: dist(cur, c))
            if dist(cur, best) > max_step:
                break
            chain.append(best)
            cur = best
        if len(chain) < MIN_RUN:
            continue

        # 必须**两个方向都有明显位移** —— 纯行/纯列留给 col/row 分支。
        # 不排除的话，同列（角度 90°）的 `10,11,12` 会被对角分支抓走，
        # 破坏既有「多位数不判」的口径（那三个可能是真尺寸 10mm/11mm/12mm）。
        _min_disp = 0.5 * (med_short or 20.0)
        if any(min(abs(_cx(b["box"]) - _cx(a["box"])),
                   abs(_cy(b["box"]) - _cy(a["box"]))) < _min_disp
               for a, b in zip(chain, chain[1:])):
            continue

        angs, dists = [], []
        for a, b in zip(chain, chain[1:]):
            dx = _cx(b["box"]) - _cx(a["box"])
            dy = _cy(b["box"]) - _cy(a["box"])
            angs.append(math.degrees(math.atan2(dy, dx)))
            dists.append(dist(a, b))
        if any(abs(x - y) > DIAG_MAX_ANG for x, y in zip(angs, angs[1:])):
            continue
        mean = sum(dists) / len(dists)
        cv = ((sum((d - mean) ** 2 for d in dists) / len(dists)) ** 0.5
              / (mean or 1.0))
        if cv > DIAG_MAX_CV:
            continue
        ambiguous = False
        for a, b in zip(chain, chain[1:]):
            peers = by_val.get(b["val"], [])
            if len(peers) > 1:
                ds = sorted(dist(a, p) for p in peers)
                if ds[1] < ds[0] * DIAG_AMBIG_K:
                    ambiguous = True
                    break
        if ambiguous:
            continue

        out.append({"page": chain[0]["page"], "axis": "diag",
                    "values": [c["val"] for c in chain],
                    "items": [c["it"] for c in chain],
                    "box_short": round(med_short, 1),
                    "angles": [round(x, 1) for x in angs],
                    "cv": round(cv, 2)})
        for c in chain:
            taken.add(id(c))
    return out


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

    # 对角分支的候选（口径更宽：额外允许两位数）。col/row 仍只用 _RE_SINGLE，
    # 这样现有 12 条的口径不变，只有判据更严的对角分支才吃 12~17 这类。
    diag_by_page: Dict[Any, List[Dict[str, Any]]] = {}
    for it in items or []:
        if (it.get("domain") or "") != "dimension":
            continue
        if not it.get("review_required"):
            continue
        tok = (it.get("token") or "").strip()
        if not _RE_DIAG.match(tok):
            continue
        if page is not None and it.get("page") not in (None, page):
            continue
        b = _box(it)
        if not b:
            continue
        diag_by_page.setdefault(it.get("page"), []).append(
            {"it": it, "box": b, "val": int(tok), "page": it.get("page")})

    if len(cands) < MIN_RUN and not any(
            len(v) >= MIN_RUN for v in diag_by_page.values()):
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

    # ---- 对角 / 任意方向（轮次 18）----
    # 与 col/row 分开放：col/row 的 med_short 只由单数字算，对角可能含两位数，
    # 所以按对角自己的候选重新取中位字高。
    for pg, dgroup in diag_by_page.items():
        if len(dgroup) < MIN_RUN:
            continue
        dmed = sorted(_height(c["box"]) for c in dgroup)[len(dgroup) // 2]
        used = {id(it) for g in out if g["page"] == pg for it in g["items"]}
        out.extend(_diag_runs(dgroup, dmed, used))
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
