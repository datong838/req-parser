# -*- coding: utf-8 -*-
"""blank_scan — 读到「不存在的内容」的条目判废（2026-12-11 轮次 19）。

## 问题

45 条单/双位纯数字占着标注队列（占 113 条的 40%）。程序化渲染它们的 bbox 后实测：

| 需求 | token | 框内黑% | 扩 40px 后黑% |
|---|---|---:|---:|
| 10 L97 | `22` | **0.00%** | **0.00%** |
| 2 M50 | `23` | **0.00%** | **0.00%** |
| 3 G68 | `24` | **0.00%** | **0.00%** |
| 9 761外管 | `20` | **0.00%** | **0.00%** |

框内没有任何笔画、往外扩 40px 也没有 —— **那个位置图上本来就没东西**。
这不是「读得不准」，是「读到了不存在的内容」（幻觉或坐标严重错位）。

让它占人工队列是浪费：人打开图也找不到东西可核。

## 判据（三重空白，宁可漏判）

pos 外扩 `PADS` 三档都要近全白才判废：

    PADS = (0, 40, 80)      # px@300
    BLANK_MAX_DARK = 0.002  # 黑像素占比上限 0.2%

为什么三档：单看 bbox 空白可能是「框偏了、内容在旁边」；扩到 80px 还空白，
说明周边两三个字高的范围内都没有笔画 —— 那**不可能是这条标注的真实位置**。

## 只对「单/双位纯数字」做

范围刻意窄：
  · 这类条目占队列最多（40%），且它是「一串数字里掉出来的一个」时最可疑
  · 带公差/Ø 的完整标注极少完全空白，且误判代价大（丢交付），不碰

## 出口

`domain → other`（退回 aux 队列）+ status = OCR_NOISE + reason = C028_BLANK_REGION。
**留在 items 里**（零丢弃），`superseded_domain` 记原域。
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REASON_CODE = "C028_BLANK_REGION"
STATUS = "OCR_NOISE"

PADS = (0, 40, 80)          # 三档外扩（px@300）
BLANK_MAX_DARK = 0.002      # 黑像素占比 ≤ 0.2% 视为空白

_RE_PLAIN_NUM = re.compile(r"^[0-9]{1,2}$")


def _dark_ratio(page, bbox_px, pad_px, z, dpi=300):
    """bbox 外扩 pad 后的黑像素占比。返回 -1 表示框无效（越界/退化）。"""
    import pymupdf
    import numpy as np
    x0, y0, x1, y1 = bbox_px
    clip = pymupdf.Rect((x0 - pad_px) / z, (y0 - pad_px) / z,
                        (x1 + pad_px) / z, (y1 + pad_px) / z)
    clip = pymupdf.Rect(max(0, clip.x0), max(0, clip.y0),
                        min(page.rect.x1, clip.x1), min(page.rect.y1, clip.y1))
    if clip.width <= 0 or clip.height <= 0:
        return -1.0
    pm = page.get_pixmap(clip=clip, dpi=dpi)
    arr = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width, pm.n)
    g = arr[:, :, :3].mean(axis=2) if pm.n >= 3 else arr[:, :, 0]
    return float((g < 128).mean())


def is_blank_region(page, bbox_px, z, pads=PADS, max_dark=BLANK_MAX_DARK):
    """三档外扩都近全白 → True（那个位置真的没内容）。"""
    for pad in pads:
        r = _dark_ratio(page, bbox_px, pad, z)
        if r < 0:
            return False          # 框无效就别判，交人工
        if r > max_dark:
            return False
    return True


def sweep(items, pdf_path, page_no=1, log=None, only_review=True):
    """标废「读到空白区」的单/双位纯数字。返回条数。

    ## 多页（2026-12-12 轮次 27 修）

    旧实现 `page = doc[page_no - 1]` **固定用第 1 页**去裁所有条目的 bbox。
    L97/M50 是 2 页、761 是 4 页 —— 全批 2 条 C028 判废都落在 page=2：

    | 条目 | 用 page 1 判 | 用 page 2（正确）判 |
    |---|---|---|
    | M50 `23` | 黑 0.0% → 判废 | 黑 **40.3%** |
    | 761 `20` | 黑 0.0% → 判废 | 黑 **26.9%** |

    即**误判废 = 丢交付**。现在按 `it["page"]` 分组，每组取自己的页；
    `page_no` 只作为条目缺 `page` 字段时的兜底默认值。
    """
    import pymupdf

    cands = []
    for it in items or []:
        if only_review and not it.get("review_required"):
            continue
        # 幂等：已判过的跳过（契约后处理可能重复调用）
        if it.get("resolved_by") == "P8:BLANK_REGION":
            continue
        tok = (it.get("token") or "").strip()
        if not _RE_PLAIN_NUM.match(tok):
            continue
        b = it.get("bbox") or []
        if len(b) != 4:
            continue
        cands.append(it)
    if not cands:
        return 0

    doc = pymupdf.open(pdf_path)
    try:
        # 按条目自己的 page 分组（多页 PDF 必须这样，否则裁到别的页上去）
        by_page = {}
        for it in cands:
            pg = it.get("page") or page_no
            by_page.setdefault(int(pg), []).append(it)

        n = 0
        pages = {}
        for pg, group in by_page.items():
            if pg < 1 or pg > len(doc):
                if log:
                    log("[BLANK] 跳过 page=%s（PDF 只有 %d 页）" % (pg, len(doc)))
                continue
            if pg not in pages:
                pages[pg] = doc[pg - 1]
            page = pages[pg]
            z = PX_PER_PT
            for it in group:
                b = [float(v) for v in it["bbox"]]
                if not is_blank_region(page, b, z):
                    continue
                it["superseded_domain"] = it.get("domain")
                it["domain"] = "other"
                it["status"] = STATUS
                it["review_required"] = True      # 仍留痕，只是进 aux 不进标注队列
                l4 = dict(it.get("l4") or {})
                l4.update(decision="not_required", chosen=None, reason_code=REASON_CODE,
                          note="框内及外扩 80px 全无笔画（黑占比≤0.2%），该位置图上无内容；"
                               "判 OCR 幻觉/坐标错位，移参考队列",
                          provisional=True)
                it["l4"] = l4
                it["resolved_by"] = "P8:BLANK_REGION"
                n += 1
                if log:
                    log("[BLANK] %r @%s 三档空白 → aux" % (it.get("token"), [round(v) for v in b]))
        return n
    finally:
        doc.close()


ANNOT_DOMAINS = {"dimension", "form_tol", "tolerance", "datum", "range"}
# 复刻 output_contract 的口径：datum 域的基准字母（A / AB / A5）不进标注队列
_RE_DATUM_GLYPH = re.compile(r"^[A-Z]{1,2}\d?$")


def rebuild_queues(doc):
    """按 items 重算 review_queue / aux_queue。

    **改 items 的 domain 就必须调这个** —— 队列是链路生成的快照，
    不同步重建就会与 items 不一致（`queue_metrics` 立刻报 `queue_ok=False`）。
    口径与 `output_contract.build()` 完全一致（含 datum 基准字母的例外）。
    """
    items = doc.get("items") or []
    rv = [x for x in items if x.get("review_required")]
    review = []
    for x in rv:
        dom = x.get("domain") or ""
        if dom not in ANNOT_DOMAINS:
            continue
        if dom == "datum" and _RE_DATUM_GLYPH.match((x.get("token") or "").strip()):
            continue
        review.append(x)
    _rid = {id(x) for x in review}
    aux = [x for x in rv if id(x) not in _rid]
    doc["review_queue"] = review
    doc["aux_queue"] = aux
    return len(review), len(aux)


def sweep_contract(contract_path, pdf_path, page_no=1, log=None):
    """契约后处理：扫一遍 items，判废空白区读到的数字，并重建队列。

    返回 (判废条数, 标注队列数, aux 队列数)。判废 0 时不写文件。
    """
    import json
    with open(contract_path, encoding="utf-8") as f:
        doc = json.load(f)
    n = sweep(doc.get("items") or [], pdf_path, page_no=page_no, log=log)
    nr, na = rebuild_queues(doc)
    if n:
        with open(contract_path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
    return n, nr, na


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / max(1e-6, ua)


def fix_self_dup(doc):
    """`dup_of` 指向自己时，**按 bbox 找回真正的主**；找不到才清空并恢复占队列。

    ## 事故与两次修错

    `link_same_place` 写的是 `"#%d" % best`（列表索引），而 `crosscheck` 末尾有
    `items.sort()`，排序后索引全变 → 6 条 `dup_of` 指到自己
    （`I0087` 的 dup_of 是 `#87`），全部 `review_required=False` 被静默放行。

    ## 第一版修错了：清空 dup_of 导致 golden 掉分

    `golden_check` 的口径是「**`dup_of` 非空的条目不参与主条目竞争**」——
    这是有意设计（从条目只是同一处的污染读数）。
    第一版直接清空 `dup_of`，于是 `1030.1`（`10-3.5±0.1` 读坏的变体）从"从"
    变成了"主"，bbox 还更大，抢走了主条目 → M50 golden 从 32/32 掉到 30/32。

    ## 正解

    `dup_of` 自指的真实含义不是"没有主从关系"，而是"指向了错误的主"。
    所以按 **同页 + bbox 重叠 + 对方结构完整** 找回真正的主；
    确实找不到，才清空并恢复 `review_required=True`（宁可多一条待人工）。
    """
    import annot_grammar as ag

    items = doc.get("items") or []
    n_fixed = n_orphan = n_touched = 0
    for it in items:
        d, i = it.get("dup_of"), it.get("id")
        if not (d and i and d == i):
            continue
        n_touched += 1
        b = it.get("bbox") or []
        best, best_iou = None, 0.0
        if len(b) == 4:
            for cand in items:
                if cand is it:
                    continue
                if (cand.get("page") or 1) != (it.get("page") or 1):
                    continue          # 跨页 bbox 不可比
                if (cand.get("domain") or "") not in ("dimension", "form_tol"):
                    continue
                cb = cand.get("bbox") or []
                if len(cb) != 4:
                    continue
                iou = _iou(b, cb)
                if iou < 0.30 or iou <= best_iou:
                    continue
                p = ag.parse(cand.get("token") or "")
                if not ag.legal(p)[0] or not ag.has_structure(p):
                    continue
                best, best_iou = cand, iou
        if best is not None and best.get("id") != i:
            it["dup_of"] = best.get("id")
            # 从条目由主条目代表 → 不占队列（与原设计一致；golden 也会跳过 dup 条目）
            it["review_required"] = False
            n_fixed += 1
        else:
            it["dup_of"] = None
            if not it.get("review_required"):
                it["review_required"] = True
                n_orphan += 1

    # **只要动过任何一条就要重建队列**：单纯清空 dup_of 也会改 review_required，
    # 不重建就会让"rv=True 但不在队列里"的条目出现（queue_metrics 立刻报不自洽）。
    if n_touched:
        rebuild_queues(doc)
        q = doc.setdefault("quality", {})
        w = list(q.get("warnings") or [])
        w.append("dup_of_self_ref: relinked=%d orphaned=%d" % (n_fixed, n_orphan))
        q["warnings"] = w
        m = doc.setdefault("metrics", {})
        m["review_annotation"] = len(doc["review_queue"])
        m["review_aux"] = len(doc["aux_queue"])
    return n_fixed + n_orphan


def sweep_contract_full(contract_path, pdf_path, page_no=1, log=None):
    """契约后处理总入口：坏 dup 修复（含自指）→ 空白判废 → 重建队列 → 写回。

    返回 `(dup 修复数, 判废数)`。
    `fix_bad_dup` 是 `fix_self_dup` 的超集（自指也走它的统一路径），所以只调它，
    避免两道 rebuild_queues 重复跑。
    """
    import json
    with open(contract_path, encoding="utf-8") as f:
        doc = json.load(f)
    n_dup = fix_bad_dup(doc)
    n_blank = sweep(doc.get("items") or [], pdf_path, page_no=page_no, log=log)
    if n_dup or n_blank:
        rebuild_queues(doc)
        with open(contract_path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
    return n_dup, n_blank


# ================================================================ dup_of 坏指向
# 轮次 26：r25 只修了「自指」，没修「指向 bbox 完全不重叠的别处条目」。
# 实测全批 14 条 dup_of 里 8 条 IoU=0.0 —— 其中 4 条是标注域（dimension）且 rv=False，
# 全靠一条假 dup 静默放行（含 D-04 记过的 `5+0.3`：同处另有引擎读对 `9.5`）。
BAD_DUP_MIN_IOU = 0.30



def _box_valid(b):
    """有效框：4 个坐标、宽高都 > 1px。零框 `[0,0,0,0]` 不能当主。"""
    try:
        return len(b) == 4 and (float(b[2]) - float(b[0])) > 1.0 \
            and (float(b[3]) - float(b[1])) > 1.0
    except Exception:            # noqa: BLE001
        return False


def _dup_target_ok(it, tgt):
    """目标存在、同页、框有效、且与当前条目位置重叠。

    **必须同页**：不同页的 bbox 是各自页面的像素坐标，数值可比但语义不可比
    （2026-12-12 轮次 27 发现）。
    """
    if tgt is None or tgt is it:
        return False              # 自指也算坏 dup（交给统一修复路径）
    if (tgt.get("page") or 1) != (it.get("page") or 1):
        return False
    if not _box_valid(tgt.get("bbox") or []):
        return False
    return _iou(it.get("bbox") or [], tgt.get("bbox") or []) >= BAD_DUP_MIN_IOU


def fix_bad_dup(doc):
    """`dup_of` 指向无效目标时：按 bbox 找回真正的主；找不到就清空并恢复占队列。

    ## 为什么需要它（r25 只修了自指）

    `link_same_place` 的 dup 关系曾用列表索引，`crosscheck` 末尾 `items.sort()`
    之后索引错位 —— 既有「指向自己」（r25 已修），也有「指向了图纸另一头的条目」。
    后者更隐蔽：`dup_of` 非空 → `review_required=False` → **静默放行**。
    `golden_check` 也会跳过它（dup 条目不参与主条目竞争），所以指标和 golden 都看不见。

    ## 判据

    | 情况 | 处理 |
    |---|---|
    | 目标不存在 / 自指 / 零框 / IoU<0.30 | 视为坏 dup |
    | 附近有合法主（同页 + IoU≥0.30 + legal 且 has_structure）| 改指向它，仍不占队列 |
    | 找不到主 | 清空 dup_of；标注域恢复 `review_required=True`（宁可多一条待人工） |

    返回修复条数（改指向 + 孤儿恢复）。
    """
    import annot_grammar as ag

    items = doc.get("items") or []
    byid = {x.get("id"): x for x in items}
    n_fixed = n_orphan = n_touched = 0

    for it in items:
        tgt_id = it.get("dup_of")
        if not tgt_id:
            continue
        if _dup_target_ok(it, byid.get(tgt_id)):
            continue
        n_touched += 1

        best, best_iou = None, 0.0
        b = it.get("bbox") or []
        if _box_valid(b):
            for cand in items:
                if cand is it:
                    continue
                if (cand.get("page") or 1) != (it.get("page") or 1):
                    continue          # 跨页 bbox 不可比
                if (cand.get("domain") or "") not in ("dimension", "form_tol"):
                    continue
                cb = cand.get("bbox") or []
                if not _box_valid(cb):
                    continue
                iou = _iou(b, cb)
                if iou < BAD_DUP_MIN_IOU or iou <= best_iou:
                    continue
                p = ag.parse(cand.get("token") or "")
                if not ag.legal(p)[0] or not ag.has_structure(p):
                    continue
                best, best_iou = cand, iou

        if best is not None and best.get("id") != it.get("id"):
            it["dup_of"] = best.get("id")
            it["review_required"] = False
            n_fixed += 1
        else:
            it["dup_of"] = None
            if not it.get("review_required"):
                it["review_required"] = True
                n_orphan += 1

    if n_touched:
        rebuild_queues(doc)
        q = doc.setdefault("quality", {})
        w = list(q.get("warnings") or [])
        w.append("dup_of_bad_target: relinked=%d orphaned=%d" % (n_fixed, n_orphan))
        q["warnings"] = w
        m = doc.setdefault("metrics", {})
        m["review_annotation"] = len(doc["review_queue"])
        m["review_aux"] = len(doc["aux_queue"])
    return n_fixed + n_orphan


# 契约 bbox 是 `page_px@300`（链路用 `page.get_pixmap(dpi=300)` 渲染，pymupdf 内部按 dpi/72 缩放）。
# **不能写 `3508.0 / page.rect.width`** —— 那只在页面宽恰好 841.92pt（A3 横向）时等于 300/72；
# 换成 A4 纵向（595pt）会算出 5.89，所有 bbox 换算全错（2026-12-12 轮次 27 发现）。
PX_PER_PT = 300.0 / 72.0

__all__ = ["sweep", "sweep_contract", "sweep_contract_full", "fix_self_dup",
           "fix_bad_dup",
           "rebuild_queues", "is_blank_region", "REASON_CODE", "STATUS", "PADS",
           "BLANK_MAX_DARK"]
