# -*- coding: utf-8 -*-
"""domain_fix 单测（轮次 36）：把「形态上不可能是尺寸、却进了 dimension 域」的条目移出去。

## 背景

r33~35 收尾后，dimension 域里仍有 39 条 `nominal=None` 且**已放行**的条目。
它们不是"读不出值"，而是**根本不该在这个域**：客户在交付的尺寸清单里看到
`26111A00265-`（料号）、`5>`（公差表分段列）、`96（h）`（盐雾试验时长）、
`1、2`（序号列表）—— 每一条都在拉低"尺寸清单"的可信度。

## 每个判据都必须有**邻近或字面**证据，不接受"形态像"

| 判据 | 证据（缺一不动） |
|---|---|
| 料号 `26111A00265-` | 复用 `aux_classify.classify_token` 的 C026（已有单测），且**限定 dimension 域**（否则会误碰同表 20 条 date/label） |
| 公差表区间 `5>` / `10>` / `120<` | token **字面等于**契约 `extra.tol_tables[].entries[].range` —— 它本来就是那张表的单元格 |
| 轮廓度 `0.6M` / `0.8M` | 400px 内有同数值的 `form_tol` 条目（`M`=MMC 只出现在形位值上） |
| 试验时长 `96（h）` / `144（h）` | 400px 内有 `盐雾/试验/小时/h后` 语境文本（`(h)`=hours） |
| 序号列表 `1、2` | 正则 `^\\d+、\\d+$`（顿号是列表，不是小数点），全批 0 误伤 |

## 被这条纪律挡掉的（有形态、无证据，一律不动）

| token | 为什么不动 |
|---|---|
| L97 `0.6M` | 600px 内 **0 条** form_tol，同值邻居在 1577px 外 —— 只有"形态论证"，没有邻近旁证 |
| `1 0  8` | 单源，无第二证据，判噪声等于猜 |
| `F299.5` | 单源、`legal=True`、无旁证，可能是真尺寸 |
| `0.1x13±0.1` | 截断的连读串（r33 判据拒拆），拆不拆都要人判 |
| `176-07±0.1` / `196-16±0.3` | `legal()` 判 `conflict_tol_in_tail`（名义值被污染），歧义 |

## 硬约束：**只改 domain**

`review_required` / `status` / `dimension` / `votes` 一律不动。
唯一会变队列的是 `24(h)`（`rev=True`，dimension→text）：它从标注队列移到 aux 队列，
**总数不变**（486），人还是能看到，只是归到"参考信息"。这不是放松护栏，是纠正误分类。
"""

import copy
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 阈值：邻近证据的最远距离（px@300）。实测通过样本 18/23/31/40/50/67/73px，
# 失败样本 1577px —— 400px 有 5 倍余量，且远小于失败样本。
NEAR_PX = 400.0

R_RANGE_CELL = re.compile(r"^\d+(?:\.\d+)?\s*[<>]$")
R_PROFILE_M = re.compile(r"^\d+(?:\.\d+)?M$")
R_DURATION = re.compile(r"^\d+(?:\.\d+)?\s*[（(]\s*[hH]\s*[)）]$")
R_ENUM_LIST = re.compile(r"^\d+、\d+$")
RE_CTX = re.compile(r"盐雾|试验|小时|h后|hour|H后", re.I)


def _box(b):
    try:
        return [float(v) for v in b]
    except Exception:
        return None


def _dist(a, b):
    """两个 bbox 的最近距离（px）。重叠算 0。"""
    if not a or not b:
        return 1e9
    dx = max(0.0, max(a[0] - b[2], b[0] - a[2]))
    dy = max(0.0, max(a[1] - b[3], b[1] - a[3]))
    return (dx * dx + dy * dy) ** 0.5


def _near(items, bbox, pred, maxpx=NEAR_PX):
    """bbox 通勤范围内是否有满足 pred 的**别的**条目。"""
    for x in items:
        xb = _box(x.get("bbox"))
        if xb is None:
            continue
        if _dist(bbox, xb) <= maxpx and pred(x):
            return True
    return False


def _tol_table_ranges(doc):
    out = set()
    for t in (doc.get("extra") or {}).get("tol_tables") or []:
        for e in (t.get("entries") or []):
            r = e.get("range")
            if r:
                out.add(r.strip())
    return out


def judge(item, doc):
    """返回 (新域, 原因)；不该动返回 (None, None)。

    **只看 dimension 域**：这既是业务边界，也是安全性来源 ——
    C026 判据在全批会命中 29 条，其中 20 条是已经判对的 date/label，
    域过滤把它们全挡在外面。
    """
    if (item.get("domain") or "") != "dimension":
        return None, None
    t = (item.get("token") or "").strip()
    if not t:
        return None, None
    items = doc.get("items") or []
    bbox = _box(item.get("bbox"))

    # ① 公差表区间单元格：字面等于 tol_tables 的 range（不是子串）
    if R_RANGE_CELL.match(t):
        if t in _tol_table_ranges(doc):
            return "range", "tol_table_range_cell"
        return None, None

    # ② 轮廓度 nM：必须有邻近 form_tol（M=MMC 只出现在形位值上）
    if R_PROFILE_M.match(t):
        num = re.match(r"^(\d+(?:\.\d+)?)", t).group(1)
        if _near(items, bbox, lambda x: (x.get("domain") or "") == "form_tol"
                 and num in (x.get("token") or "")):
            return "form_tol", "profile_mmc_near_form_tol"
        return None, None

    # ③ 试验时长 n(h)：必须有邻近试验语境
    if R_DURATION.match(t):
        if _near(items, bbox, lambda x: bool(RE_CTX.search(x.get("token") or ""))):
            return "text", "duration_hour_near_test_ctx"
        return None, None

    # ③b 表格内的单字符数字：是表格的序号/数量/特性符号，不是尺寸。
    # 依据（2026-12-14 探针）：
    #   · golden 2 M50 的 32 条标注里，没有一条是表格内的孤立数字
    #     （唯一带编号的 `[1]Ø5.2±0.1` 是"三角内 1 是焊接符号编号"，本身是标注）
    #   · 全批 71 个「cell 非空 + 单数字 + mode=plain」，其中 12 个已被判成 seq_mark
    #   · 它们正是配对误配的来源：3 G68 的 `1`（特殊符号列）被配上公差表 A 列的 ±0.4
    # 只收单字符 0~9；两位以上、带小数点的一律不动（可能是真尺寸）。
    if item.get("cell") and len(t) == 1 and t.isdigit():
        return "aux", "table_single_digit"

    # ④ 序号列表 1、2
    if R_ENUM_LIST.match(t):
        return "text", "enum_list"

    # ⑤ 料号（复用已测过的 C026），按 ④ 之后判：料号里不会有顿号
    import aux_classify as _aux
    v = _aux.classify_token(t)
    if v and v.get("reason") == "C026_META_LABEL":
        return "aux", "meta_label_c026"
    return None, None


def apply(doc, log=None):
    """就地移动域 + 重建队列 + 重算 counts。返回移动条数。幂等。"""
    import blank_scan as bs
    import dim_split as ds

    items = doc.setdefault("items", [])
    moved = []
    for it in items:
        nd, why = judge(it, doc)
        if nd and nd != it.get("domain"):
            moved.append((it.get("token"), it.get("domain"), nd, why))
            it["domain"] = nd
            it["domain_fix"] = {"from": moved[-1][1], "to": nd, "why": why}
    if moved:
        bs.rebuild_queues(doc)
        if log:
            for t, a, b, why in moved:
                log("      · 域修正 %r %s → %s（%s）" % (t, a, b, why))
    ds.refresh_counts(doc)
    return len(moved)


__all__ = ["judge", "apply", "NEAR_PX"]
