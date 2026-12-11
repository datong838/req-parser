# -*- coding: utf-8 -*-
"""xengine_refill — 单源跨引擎重读确认（2026-12-11 轮次 21）。

## 背景

111 条标注待人工里 **73 条是 C001 单源**（只有一家读到）。零成本路径已试尽
（形态判据 / 几何佐证 / 未注公差表 / 切区 / 序号判据 / 空白判废）。

轮次 15 试过"紧凑裁剪重读"，判了「三引擎读不出 2mm 小字」——**那个结论是错的**，
混了四个探针缺陷：自造 prompt / pad=30px 裁到邻居 / 契约 bbox 与聚类框对不上 /
**竖排没转正**。

轮次 21 用干净探针重测（`tmp/probe_xengine2.py`），结论：

| 引擎 | 29 条候选里的严格一致数 | 表现 |
|---|---:|---|
| **qwen_l2b** | **9**（加 kind 后 8）| 稳定，能读竖排转正后的紧凑裁剪 |
| hunyuan_l2 | 0 | 模板泄漏（`图片中的文本内容是：`）、`\\phi`/`\\triangle` 转义、幻觉 |

→ **重读引擎固定用 qwen_l2b**，不用 hunyuan。

## 判定（纯函数，单测不碰 GPU）

重读文本与原值做**数值签名**比较，四项全等才算确认：

    (kind, nominal, count, tol.mode, tol.sym, tol.up, tol.down)

**kind 必须进签名**：`Ø0.4` 与 `0.4` 的 nominal 都是 0.4，但前者是直径、后者是长度 ——
不带 kind 会把「丢了 Ø 符号」判成一致（实测就出现过一次）。
**count 必须进签名**：`10-3.5±0.1` 与 `3.5±0.1` 名义值和公差一样，但处数 10 vs 1。

## 出口

签名全等 → 给这条加一票（`votes[engine+"#reread"]`），status 改 `ACCEPT`，
reason_code `C029_XENGINE_CONFIRM`，`review_required=False`。
**原票不删、token 不改**（零丢弃 + 不覆盖原始读数）。

签名不等 → **不动**（只留 `reread_tried` 痕迹，便于日后审计）。
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REASON_CODE = "C029_XENGINE_CONFIRM"
ENGINE = "qwen_l2b"          # 探针实测：唯一能稳定读竖排紧凑裁剪的引擎
PAD_PX = 5                   # A9 口径
ZOOM = 3
VERT_RATIO = 2.2             # 高/宽 ≥ 此值先 rotate(-90) 转正（同 p2_hardspots 口径）
MIN_DARK = 0.01              # 裁剪图黑占比下限：低于此说明裁到空白，不浪费推理

# 候选形态：带公差 / 直径符号 / 小数（纯单双位数字不在此列 —— 那是另一条线）
_RE_SHAPE = re.compile(r"[±∅ØøφΦ]|\.\d")


def is_candidate(item):
    """是否值得重读。返回 (bool, 原因)。"""
    if not item.get("review_required"):
        return False, "not_review"
    if ((item.get("l4") or {}).get("reason_code")) != "C001_SINGLE_SOURCE":
        return False, "not_single"
    tok = (item.get("token") or "").strip()
    if not tok:
        return False, "empty"
    if not _RE_SHAPE.search(tok):
        return False, "not_dim_shape"
    if len(item.get("votes") or {}) != 1:
        return False, "multi_vote"
    b = item.get("bbox") or []
    if len(b) != 4:
        return False, "no_bbox"
    return True, "ok"


def numeric_sig(text):
    """数值签名。返回 None 表示解析不出/不合法（那就绝不能确认）。"""
    try:
        import annot_grammar as ag
        p = ag.parse((text or "").strip())
        if not ag.legal(p)[0]:
            return None
        tol = p.get("tol") or {}
        return (p.get("kind"), p.get("nominal"), p.get("count"),
                tol.get("mode"), tol.get("sym"), tol.get("up"), tol.get("down"))
    except Exception:                                    # noqa: BLE001
        return None


def apply_confirmation(item, reread_text, engine=ENGINE):
    """签名全等 → 加票升格。返回 (是否确认, 原因)。**不改 token、不删原票**。"""
    if not reread_text:
        return False, "empty_reread"
    a = numeric_sig(item.get("token") or "")
    b = numeric_sig(reread_text)
    if b is None:
        return False, "reread_illegal"
    if a is None:
        return False, "orig_illegal"
    if a != b:
        return False, "sig_diff"
    votes = dict(item.get("votes") or {})
    votes["%s#reread" % engine] = (reread_text or "").strip()
    item["votes"] = votes
    item["status"] = "ACCEPT"
    item["review_required"] = False
    item["resolved_by"] = "P9:XENGINE_CONFIRM"
    item["reread_from"] = {"engine": engine, "text": (reread_text or "").strip()}
    l4 = dict(item.get("l4") or {})
    l4.update(decision="accept", chosen=item.get("token"), reason_code=REASON_CODE,
              note="跨引擎重读确认：%s 读回 %r，数值签名（含 kind/count）与单源值全等"
                   % (engine, (reread_text or "").strip()),
              provisional=True)
    item["l4"] = l4
    return True, "confirmed"


def render_crop(pdf_path, bbox, page_no=1):
    """按 bbox 裁图并转正竖排。返回 (PIL.Image 或 None, 黑占比)。"""
    import numpy as np
    import pymupdf
    from PIL import Image

    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_no - 1]
        z = 3508.0 / page.rect.width if page.rect.width else 1.0
        x0, y0, x1, y1 = [float(v) for v in bbox]
        clip = pymupdf.Rect((x0 - PAD_PX) / z, (y0 - PAD_PX) / z,
                            (x1 + PAD_PX) / z, (y1 + PAD_PX) / z)
        clip = pymupdf.Rect(max(0, clip.x0), max(0, clip.y0),
                            min(page.rect.x1, clip.x1), min(page.rect.y1, clip.y1))
        if clip.width <= 0 or clip.height <= 0:
            return None, -1.0
        pm = page.get_pixmap(clip=clip, dpi=300 * ZOOM)
        img = Image.frombytes("RGB", (pm.width, pm.height), pm.samples)
        arr = np.array(img.convert("L"))
        dark = float((arr < 128).mean())
        h, w = arr.shape
        if h >= VERT_RATIO * max(1, w):
            img = img.rotate(-90, expand=True, fillcolor=(255, 255, 255))
        return img, dark
    finally:
        doc.close()


def run_confirm(items, pdf_path, page_no=1, engine=ENGINE, log=None, max_items=None):
    """对候选逐条重读 + 判定。返回 (确认数, 尝试数)。"""
    cands = [it for it in (items or []) if is_candidate(it)[0]]
    if max_items:
        cands = cands[:max_items]
    if not cands:
        return 0, 0
    try:
        import gpu_lease
        import engines as E
    except Exception as e:                               # noqa: BLE001
        if log:
            log("[XENGINE] 无 GPU 依赖：%s" % e)
        return 0, 0
    # qwen 的配置 prompt 是「描述整张工程图」，对裁剪小图不适用 →
    # 复用 hunyuan 那条通用 OCR 指令（同一指令换引擎，不是自造模板）
    prompt = E.ENGINES["hunyuan_l2"]["prompt"]
    n_ok = n_try = 0
    for it in cands:
        b = it.get("bbox")
        try:
            img, dark = render_crop(pdf_path, b, page_no)
        except Exception:                                # noqa: BLE001
            continue
        if img is None or dark < MIN_DARK:
            continue
        n_try += 1
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            img.save(tmp)
            out = gpu_lease.run_lease(engine, tmp, prompt=prompt)
            txt = (out.get("text") or "").strip().replace("\n", " ")
        except Exception as e:                           # noqa: BLE001
            txt = ""
            if log:
                log("[XENGINE] %r 重读失败：%s" % (it.get("token"), e))
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        ok, why = apply_confirmation(it, txt, engine=engine)
        if ok:
            n_ok += 1
            if log:
                log("[XENGINE] ✓ %r ← %r 确认升格" % (it.get("token"), txt[:30]))
        else:
            it["reread_tried"] = {"engine": engine, "text": txt[:60], "why": why}
    return n_ok, n_try


__all__ = ["is_candidate", "numeric_sig", "apply_confirmation",
           "render_crop", "run_confirm", "REASON_CODE", "ENGINE"]
