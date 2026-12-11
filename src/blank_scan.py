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
    """标废「读到空白区」的单/双位纯数字。返回条数。"""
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
        page = doc[page_no - 1]
        z = 3508.0 / page.rect.width if page.rect.width else 1.0
        n = 0
        for it in cands:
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


__all__ = ["sweep", "sweep_contract", "rebuild_queues", "is_blank_region",
           "REASON_CODE", "STATUS", "PADS", "BLANK_MAX_DARK"]
