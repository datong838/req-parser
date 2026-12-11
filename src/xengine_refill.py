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
    if _weaker_than_reread(item.get("token") or "", reread_text):
        return False, "winner_weaker"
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
        # 见 blank_scan.PX_PER_PT 的说明：契约 bbox 是 page_px@300，
        # 换算系数恒为 300/72，**与页宽无关**（写 `3508/width` 在非 A3 图纸上会错）
        z = 300.0 / 72.0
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
            # 用条目自己的 page（多页 PDF 必须，否则裁到别的页上去）
            img, dark = render_crop(pdf_path, b, it.get("page") or page_no)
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


# ================================================================ 两家「真等价」合并
# 轮次 23 dry 探针发现：C004 里 6 条两家签名相同，但只有 4 条是真等价（写法差异）：
#   `3±0.1` vs `V3±0.1`        V 是焊接三角的误读（不符合「后接 Ø/[」规范）
#   `19±0.2` vs `V19±0.2`      同上
#   `6.3±0.1` vs `V6.3±0.1`    同上
#   `10.1±0.2` vs `26/10.1±0.2`  容器序号 26/ 只在 paddle 那侧
# 另 2 条（`8.2±0.1` vs `8.2 ±0.1x6.2±0.1`、`13±0.1x6.2=` vs `13 ±0.1x6.2±0.1`）
# **不是等价** —— 长的那侧多了 `x6.2±0.1`（连读），必须排除。

EQ_REASON_CODE = "C031_EQUIV_MERGE"
_EQ_MAX_LEN_DIFF = 3          # 文本长度差上限：超过就是「多读了内容」而不是写法差异
_RE_LEAD_WELD = re.compile(r"^[VWYvw y]\s*(?=[\d])")   # V/W/Y 前缀（后接数字才算误读）


def _normalize_eq(text):
    """剥掉「焊接符号误读前缀」与首尾空白，用于等价比较。"""
    t = (text or "").strip()
    t = _RE_LEAD_WELD.sub("", t)
    return re.sub(r"\s+", "", t)


def is_equiv_candidate(item):
    """两家票、签名相同、文本不同、且长度接近。返回 (bool, 原因)。"""
    if not item.get("review_required"):
        return False, "not_review"
    if ((item.get("l4") or {}).get("reason_code")) != "C004_CONTRADICT":
        return False, "not_c004"
    votes = item.get("votes") or {}
    if len(votes) != 2:
        return False, "not_two"
    texts = list(votes.values())
    sigs = [numeric_sig(t) for t in texts]
    if any(s is None for s in sigs):
        return False, "vote_illegal"
    if sigs[0] != sigs[1]:
        return False, "sig_diff"
    a, b = str(texts[0]).strip(), str(texts[1]).strip()
    if a == b:
        return False, "same_text"
    if abs(len(a) - len(b)) > _EQ_MAX_LEN_DIFF:
        return False, "len_far"          # 多读了内容（连读），不是写法差异
    na, nb = _normalize_eq(a), _normalize_eq(b)
    if na != nb and not (na.endswith(nb) or nb.endswith(na)):
        # 允许 `26/` 这种前缀：剥掉「数字+/」后再比
        na2 = re.sub(r"^\d+/", "", na)
        nb2 = re.sub(r"^\d+/", "", nb)
        if na2 != nb2:
            return False, "content_diff"
    return True, "ok"


def apply_equivalent_merge(item):
    """两家写法等价 → 取「信息更全」的那侧（有容器序号优先，无 V 前缀优先），放行。"""
    votes = dict(item.get("votes") or {})
    texts = {k: str(v).strip() for k, v in votes.items()}
    # 打分：含容器序号 +1，无焊接误读前缀 +1
    def score(t):
        sc = 0
        if re.match(r"^\d+/", t):
            sc += 1
        if not _RE_LEAD_WELD.match(t):
            sc += 1
        return sc
    best = max(texts.items(), key=lambda kv: (score(kv[1]), len(kv[1])))
    win_txt = best[1]
    if numeric_sig(win_txt) is None:
        return False, "winner_illegal"
    item["token"] = win_txt
    item["status"] = "ACCEPT"
    item["review_required"] = False
    item["resolved_by"] = "P11:EQUIV_MERGE"
    item["equiv_merge"] = {"chosen": win_txt, "from": texts}
    l4 = dict(item.get("l4") or {})
    l4.update(decision="accept", chosen=win_txt, reason_code=EQ_REASON_CODE,
              note="两家写法等价（数值签名全等、长度差≤%d），取信息更全的一侧 %r"
                   % (_EQ_MAX_LEN_DIFF, win_txt),
              provisional=True)
    item["l4"] = l4
    return True, "merged"


def run_equiv_merge(items, log=None):
    """对「两家真等价」条目直接合并（零 GPU）。返回合并条数。"""
    n = 0
    for it in items or []:
        ok, why = is_equiv_candidate(it)
        if not ok:
            continue
        ok2, why2 = apply_equivalent_merge(it)
        if ok2:
            n += 1
            if log:
                log("[EQUIV] ✓ %r 合并（%s）" % (it.get("token"), why2))
    return n


__all__ = ["is_candidate", "numeric_sig", "apply_confirmation",
           "render_crop", "run_confirm", "REASON_CODE", "ENGINE",
           "is_offset_candidate", "apply_offset_majority", "run_offset_majority",
           "OFFSET_REASON_CODE", "is_equiv_candidate", "apply_equivalent_merge",
           "run_equiv_merge", "EQ_REASON_CODE"]


# ================================================================ C009 第三票多数决
# 2026-12-11 轮次 22：C009 单侧公差 11 条里有 7 条是**两家票的 `±` 与 `+` 之争**
# （`12 ±0.1` vs `12 +0.1`）。轮次 12 判"需人看"，但探针实测 qwen 做第三票能裁决其中 4 条。
# 刻意**独立于上面的单源确认**：不动 is_candidate，避免改变已上线行为。

OFFSET_REASON_CODE = "C030_OFFSET_MAJORITY"

# 公差/直径符号：用来判"胜出值是不是比第三票更弱"
_RE_TOL_SYM = re.compile(r"[±∅ØøφΦ]")


def _weaker_than_reread(win_txt, reread_text):
    """胜出值是否比第三票"信息更少"。

    2026-12-12 实测事故（轮次 22 全批）：`5+0.15` 的两家票是 `5`（hunyuan，漏公差）
    与 `5+0.15`（paddle），qwen 第三票读出 `5 5±0.15`。`numeric_sig` 只吃开头，
    `5` 与 `5 5±0.15` 的签名都是「nominal=5, 无公差」→ 判 hunyuan 胜出 → **token 变成 `5`，丢了公差**。

    判据：第三票里**出现了**公差/直径符号，而胜出值里**没有** → 说明第三票读到的信息
    比胜出值多，此时取胜出值就是丢信息，不许裁决。
    """
    return bool(_RE_TOL_SYM.search(reread_text or "")) and not bool(
        _RE_TOL_SYM.search(win_txt or ""))


OFFSET_REASONS = ("C009_OFFSET_AMBIGUOUS",)


def is_offset_candidate(item, reasons=None):
    """两家票争议（C009 单侧公差 / C004 一般冲突）+ 两端签名不同。返回 (bool, 原因)。

    2026-12-12 轮次 23：探针实测 C004 的 21 条里第三票可裁决 7 条（`38.7±0.2`、
    `44.6±0.1`、`24-35±0.2`、`6.8±0.1`…），与 C009 同一套判据完全适用 ——
    所以把 reason 从写死 C009 改成可传参，默认行为不变。
    """
    _rs = OFFSET_REASONS if reasons is None else tuple(reasons)
    if not item.get("review_required"):
        return False, "not_review"
    _rc = ((item.get("l4") or {}).get("reason_code"))
    if _rc not in _rs:
        return False, "not_c009" if "C009_OFFSET_AMBIGUOUS" in _rs else "not_reason"
    votes = item.get("votes") or {}
    if len(votes) != 2:
        return False, "not_two"
    sigs = [numeric_sig(t) for t in votes.values()]
    if any(s is None for s in sigs):
        return False, "vote_illegal"
    if sigs[0] == sigs[1]:
        return False, "same_sig"          # 两家只是写法不同，不该是冲突
    b = item.get("bbox") or []
    if len(b) != 4:
        return False, "no_bbox"
    return True, "ok"


def apply_offset_majority(item, reread_text, engine=ENGINE):
    """第三票与**恰好一家**签名全等 → 2:1 取该家写法并放行。

    严格条件（任何一条不满足就不动）：
      · 第三票必须解析合法
      · 第三票只能与**一家**一致（与两家都一致 = 两家本就等价，交原逻辑；与零家一致 = 无多数）
      · 胜出那家的写法必须自己能解析出值（不是半截串）
    **不改原票**，新增 `votes[engine+"#tiebreak"]`，`chosen` 记胜出值。
    """
    if not reread_text:
        return False, "empty_reread"
    sig_r = numeric_sig(reread_text)
    if sig_r is None:
        return False, "reread_illegal"
    votes = dict(item.get("votes") or {})
    matches = [eng for eng, txt in votes.items() if numeric_sig(txt) == sig_r]
    if len(matches) != 1:
        return False, "no_clear_majority"
    winner = matches[0]
    win_txt = (votes[winner] or "").strip()
    if numeric_sig(win_txt) is None:
        return False, "winner_illegal"
    if _weaker_than_reread(win_txt, reread_text):
        return False, "winner_weaker"
    votes["%s#tiebreak" % engine] = (reread_text or "").strip()
    item["votes"] = votes
    item["token"] = win_txt                     # 取胜出写法（原票仍在 votes 里可查）
    item["status"] = "ACCEPT"
    item["review_required"] = False
    item["resolved_by"] = "P10:OFFSET_MAJORITY"
    item["tiebreak"] = {"engine": engine, "text": (reread_text or "").strip(),
                        "winner": winner, "reason": "2:1 majority on tolerance mode"}
    l4 = dict(item.get("l4") or {})
    l4.update(decision="accept", chosen=win_txt, reason_code=OFFSET_REASON_CODE,
              note="单侧/对称公差争议：%s 第三票读回 %r，与 %s 签名一致 → 2:1 取 %r"
                   % (engine, (reread_text or "").strip(), winner, win_txt),
              provisional=True)
    item["l4"] = l4
    return True, "majority"


def run_offset_majority(items, pdf_path, page_no=1, engine=ENGINE, log=None,
                        reasons=None):
    """对两家票争议（C009 / C004）跑第三票。返回 (裁决数, 尝试数)。"""
    cands = [it for it in (items or []) if is_offset_candidate(it, reasons=reasons)[0]]
    if not cands:
        return 0, 0
    try:
        import gpu_lease
        import engines as E
    except Exception:                                    # noqa: BLE001
        return 0, 0
    prompt = E.ENGINES["hunyuan_l2"]["prompt"]
    n_ok = n_try = 0
    for it in cands:
        try:
            img, dark = render_crop(pdf_path, it.get("bbox"), it.get("page") or page_no)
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
                log("[OFFSET] %r 第三票失败：%s" % (it.get("token"), e))
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        ok, why = apply_offset_majority(it, txt, engine=engine)
        if ok:
            n_ok += 1
            if log:
                log("[OFFSET] ✓ %r ← %r 多数决 %s" % (it.get("token"), txt[:26],
                                                    it["tiebreak"]["winner"]))
        else:
            it["offset_tried"] = {"engine": engine, "text": txt[:60], "why": why}
    return n_ok, n_try
