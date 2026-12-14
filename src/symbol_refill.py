# -*- coding: utf-8 -*-
"""symbol_refill.py — 符号丢失时的"聚焦重读"补读（不是改裁决，是补感知证据）。

## 用户 2026-12-08 定调的分工（写进代码，不靠嘴记）

口径纪律（D-16）：**按通道性质分工，不评价引擎好坏**。
符号丢失去查"喂图方式/链路逻辑"，不归咎于引擎能力。
下表"性质"列只写通道先天能吃/吃不到什么，不写"读不准/答错了"。

| 通道 | 角色 | 性质（为什么这么分工） |
|---|---|---|
| paddle_l1 | **仅佐证**：不投符号、数值不独立裁决 | 传统 OCR 读字通道；Ø 在 PDF 里是图形曲线、不在文本流，先天拿不到符号 |
| hunyuan_l2 | 数值主票 + 符号票 | 视觉模型，能看形状；紧凑裁剪即出 `∅6±0.1`（大 zone 喂图丢符号是链路问题，非引擎问题） |
| qwen_l2b | **符号补齐票**，不做数值裁决 | 通用视觉模型，紧凑裁剪稳定出 `φ6±0.1`，与 hunyuan 双票互证才采信 |
| teleocr_l3 | 结构/表格/版面（`vote_scope=structure`） | 文档结构化通道，职责是版面/表格，不进尺寸投票（不是"读不准"，是分工不同） |
| pdf_text | 文本层直读（非模型） | 整页 0 个 Ø——符号是矢量曲线不是文字，读字通道先天拿不到 |

## 为什么是"聚焦重读"而不是"旋转归一"

用户指示 A 路"旋转归一"，但 2026-12-08 的三引擎×五变体探针（tmp/probe_11/matrix.json）
给出的答案更精确：**根因不是朝向，是链路把整页切成 10 个大 zone 一次喂给 VLM**，
符号在密集区被吞。同一个 bbox 只做紧凑裁剪（pad=30、3x），**不旋转**，
hunyuan 就读出 `16 ∅6±0.1`、qwen 读出 `16 φ6±0.1`。
所以实现为：丢符号 → 按 bbox 聚焦重读 → 两视觉票互证。

## 触发条件（严格，避免满页乱补）

只有同时满足才补读：
1. domain ∈ {dimension, form_tol}，bbox 有效；
2. 交付 token **没有任何形状符号**（Ø/φ/Φ/R/□/⊕/◎/▱…）；
3. 且满足下列任一"可疑"证据：
   - bbox 明显竖排（h > 1.30×w），OCR 对旋转串的符号吞字率高；
   - 同处（中心距 ≤90px）另有条目 token 含形状符号；
   - 本条自己的 votes 里有引擎读到形状符号（说明符号确实存在，只是在选定读数里丢了）。

## 采信条件（更严，绝不凭空造符号）

- hunyuan_l2 与 qwen_l2b **都读出同一个形状符号**（归一后比较；Φ/φ/∅/⌀ 都算 Ø）；
- 两路读出的**名义数值**都与本条 `dimension.nominal` 一致；
- 交付 token 是简单形态 `数字[±公差]`（复杂形态含 `-`/`/`/字母的只记 pending 不自动改）。

单票命中 → 不自动改，只记 `symbol_refill_single` 供 review。
补完写 `superseded_token` + 完整原始读数，重算 dimension，可审计、可回滚。
"""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

PROMPT = "图中写了什么字和符号？照抄，一行写完。"

# 形状符号 → 归一码。注意 ± 不是形状符号，不参与。
SHAPE_MAP_BASE = {
    "Ø": "Ø", "ø": "Ø", "Φ": "Ø", "φ": "Ø", "∅": "Ø", "⌀": "Ø", "Ø": "Ø",
    "R": "R", "□": "□", "⊕": "⊕", "◎": "◎", "▱": "▱", "⌖": "⌖",
}


def _with_kb_shapes(m):
    """再加上国标知识库的形位符号（⏥ 平面度、⌭ 圆柱度、⏤ 直线度…）。

    原来只有 7 种形状 —— 丢 `⏥`/`⌭` 这类符号时 `_has_shape` 判不出来，
    聚焦重读不会触发。知识库是 GB/T 1182 表1 的登记处，补进来。
    """
    out = dict(m)
    try:
        from kb import get_kb
        from kb.semantic import _frame_symbols
        for ch in _frame_symbols(get_kb()):
            out.setdefault(ch, ch)
    except Exception:
        pass
    return out


SHAPE_MAP = _with_kb_shapes(SHAPE_MAP_BASE)
SHAPE_CHARS = "".join(SHAPE_MAP)
_RE_SIMPLE = re.compile(r"^\d+(?:\.\d+)?\s*(?:±\s*\d+(?:\.\d+)?)?$")
_RE_NUM = re.compile(r"\d+(?:\.\d+)?")

RC_OK = "C021_FOCUS_SYMBOL_REFILL"
RC_SINGLE = "C022_FOCUS_SYMBOL_SINGLE"

# ─────────────────────────────────────────────────────────────────────────
# 符号丢失的根因归因（2026-12-08 用户定调：这是链路代码逻辑问题，不是引擎问题）
#
# 证据：scripts/probe_zone.py 三引擎×五变体，同一 bbox 紧凑裁剪（pad30/3x、
# 不旋转）hunyuan 读 `∅6±0.1`、qwen 读 `φ6±0.1`，两个视觉引擎都能出符号。
# 但主链路把整页切成十几个大 zone 一次喂 VLM，符号在密集区被吞，选定读数
# 就丢了 Ø。所以"丢符号"是**我方喂图方式造成的可修缺陷**，不是模型能力边界。
#
# 凡是 suspect() 判出符号丢失，都把这条根因写进契约的 root_cause 字段——
# 让"发现没了符号"这件事在输出里可追溯，而不是只在文档里口头解释。
ROOT_CAUSE = (
    "感知层喂图过密（链路把整页切成多个大 zone 一次喂 VLM，符号在密集区被吞）；"
    "非引擎能力问题——同一 bbox 紧凑裁剪不旋转 hunyuan/qwen 均能读出符号。"
)
ROOT_CAUSE_CODE = "ZONE_FEED_TOO_DENSE"


def _has_shape(s):
    return bool(s) and any(c in SHAPE_CHARS for c in s)


def _shape_of(text):
    """从 VLM 原文里取形状符号（归一）。多符号时取第一个。"""
    for c in (text or ""):
        if c in SHAPE_MAP:
            return SHAPE_MAP[c]
    return None


def _nums(text):
    out = []
    for m in _RE_NUM.finditer(text or ""):
        try:
            out.append(float(m.group(0)))
        except ValueError:
            pass
    return out


def _center(it):
    b = it.get("bbox") or [0, 0, 0, 0]
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def suspect(it, items, radius=90.0, ar_min=1.30):
    """判"疑似符号在选定读数里丢了"。只返回 True/证据字典。"""
    if (it.get("domain") or "") not in ("dimension", "form_tol"):
        return None
    tok = it.get("token") or ""
    if _has_shape(tok) or not tok:
        return None
    b = it.get("bbox") or [0, 0, 0, 0]
    w, h = b[2] - b[0], b[3] - b[1]
    if w <= 0 or h <= 0 or w > 2000 or h > 2000:
        return None

    why = []
    if h > w * ar_min:
        why.append("竖排 h/w=%.2f" % (h / max(w, 1.0)))
    cx, cy = _center(it)
    for o in items:
        if o is it:
            continue
        if _has_shape(o.get("token") or ""):
            ox, oy = _center(o)
            if abs(cx - ox) <= radius and abs(cy - oy) <= radius:
                why.append("同处有带符号读数 %r" % (o["token"])[:18])
                break
    for _eng, v in (it.get("votes") or {}).items():
        if _has_shape(v):
            why.append("vote %s 读到符号 %r" % (_eng, v[:18]))
            break
    if not why:
        return None
    # 用户要求：发现符号丢失时，把根因（链路喂图过密，非引擎问题）记进输出。
    return {"why": "；".join(why), "bbox": b,
            "root_cause": ROOT_CAUSE, "root_cause_code": ROOT_CAUSE_CODE}


def make_crops(items, page_png, outdir, pad=30, scale=3.0):
    """返回 [(index, png_path)] + 目录。紧凑裁剪 + 3x（**不旋转**，探针证明无需）。"""
    import cv2
    import numpy as np
    gray = cv2.imdecode(np.fromfile(page_png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return []
    H, W = gray.shape
    os.makedirs(outdir, exist_ok=True)
    out = []
    for i, it in enumerate(items):
        ev = it.get("_refill_evidence")
        if not ev:
            continue
        b = ev["bbox"]
        x0, y0 = max(0, int(b[0]) - pad), max(0, int(b[1]) - pad)
        x1, y1 = min(W, int(b[2]) + pad), min(H, int(b[3]) + pad)
        c = gray[y0:y1, x0:x1]
        if c.size == 0:
            continue
        c = cv2.resize(c, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        p = os.path.join(outdir, "i%04d.png" % i)
        ok, buf = cv2.imencode(".png", c)
        if ok:
            buf.tofile(p)
            out.append((i, p))
    return out


def _agree_nominal(it, text):
    """VLM 读数里必须能找到本条名义值，否则不认（防张冠李戴）。"""
    nom = (it.get("dimension") or {}).get("nominal")
    try:
        nomf = float(nom)
    except (TypeError, ValueError):
        # 没有 nominal 时退回从 token 头抓
        m = _RE_NUM.search(it.get("token") or "")
        if not m:
            return False
        nomf = float(m.group(0))
    return any(abs(v - nomf) < 1e-6 for v in _nums(text))


def refill(items, page_png, page_no, out_dir,
           engines=("hunyuan_l2", "qwen_l2b"), pad=30, scale=3.0):
    """就地补符号。返回统计字典。"""
    stat = {"suspect": 0, "read": 0, "filled": 0, "single": 0,
            "detail": [], "engines": list(engines)}

    for it in items:
        ev = suspect(it, items)
        if ev:
            it["_refill_evidence"] = ev
            stat["suspect"] += 1
    if not stat["suspect"]:
        return stat

    crops = make_crops(items, page_png, os.path.join(out_dir, "refill"),
                       pad=pad, scale=scale)
    if not crops:
        return stat
    stat["read"] = len(crops)

    votes = {e: {} for e in engines}
    import gpu_lease
    for eng in engines:
        try:
            outs = gpu_lease.run_batch(eng, [{"image": p, "prompt": PROMPT,
                                              "max_tokens": 160} for _i, p in crops])
        except Exception as ex:
            stat["detail"].append({"engine_error": eng, "error": str(ex)})
            continue
        for (i, _p), o in zip(crops, outs):
            votes[eng][i] = {"text": (o.get("text") or "").strip().replace("\n", " "),
                             "finish": o.get("finish_reason"),
                             "shape": _shape_of(o.get("text") or ""),
                             "nom_ok": _agree_nominal(items[i], o.get("text") or "")}

    for i, _p in crops:
        it = items[i]
        raw = {e: votes[e].get(i) for e in engines if votes[e].get(i)}
        if len(raw) < 2:
            continue
        good = {e: r for e, r in raw.items() if r["shape"] and r["nom_ok"]}
        shapes = sorted({r["shape"] for r in good.values()})
        old = it.get("token")
        if len(shapes) == 1 and len(good) == len(engines) and _RE_SIMPLE.match(old or ""):
            sym = shapes[0]
            new = sym + old
            it["symbol_refill"] = {
                "symbol": sym, "superseded_token": old, "reason_code": RC_OK,
                "why": it["_refill_evidence"]["why"], "votes": raw,
                "root_cause": ROOT_CAUSE, "root_cause_code": ROOT_CAUSE_CODE,
            }
            it["superseded_token"] = old
            it["token"] = new
            it["votes"] = dict(it.get("votes") or {},
                               **{e + ":focus": r["text"] for e, r in raw.items()})
            it["sources"] = list(it.get("sources") or []) + [e + ":focus" for e in raw]
            it["note"] = ((it.get("note") or "") +
                          "｜聚焦符号补读：%s → %s（%s 双票互证）"
                          % (old, new, "/".join(sorted(raw)))).strip("｜")
            try:
                import output_contract
                it["dimension"] = output_contract.parse_dimension(new)
            except Exception:
                pass
            stat["filled"] += 1
            stat["detail"].append({"id": it.get("id"), "old": old, "new": new,
                                   "why": it["_refill_evidence"]["why"],
                                   "root_cause_code": ROOT_CAUSE_CODE,
                                   "votes": raw})
        elif good:
            # 单票命中：不自动改，留痕送人工
            it["symbol_refill_single"] = {
                "shapes": shapes, "reason_code": RC_SINGLE,
                "why": it["_refill_evidence"]["why"], "votes": raw,
                "root_cause": ROOT_CAUSE, "root_cause_code": ROOT_CAUSE_CODE,
            }
            stat["single"] += 1

    for it in items:
        it.pop("_refill_evidence", None)
    return stat



# ---------------------------------------------------------------- B1/B2 单源补第二票

_RE_SIZE_LIKE = (
    r"^\d$"                       # 单数字 2 / 8
    r"|^[+\-]?[\d.]+$"            # 纯数字 10 / 0.2
    r"|[±Øφ∅Φ⌀]"                 # 带公差/直径 405±0.15
)


def _is_size_like(t):
    import re
    return bool(re.search(_RE_SIZE_LIKE, (t or "").strip()))


def refill_single_source(items, page_png, page_no, out_dir,
                         engines=("hunyuan_l2", "qwen_l2b"), pad=30, scale=3.0,
                         annot_domains=("dimension", "tolerance", "form_tol", "range")):
    """单源标注 → 紧凑裁剪 → 双引擎重读 → compare_key 完全一致 → 升 ACCEPT。

    采信（同时满足）：
      1. 两个引擎都读出非空
      2. 两家 compare_key 相等（完全一致，不是包含）
      3. 该 compare_key 与契约 token 相等
      → status=ACCEPT、review_required=False、写 superseded_token 留痕

    其余一律不动（保持 SINGLE），只在 note/字段里留痕，供人工/复盘：
      - 单票读到   → refill_single_dissent（shapes 里只有一家）
      - 两家不一致 → refill_single_dissent（真冲突，有价值）
      - 都读不到   → refill_single_no_read（确实只有一家能读）

    返回统计 dict。
    """
    import normalize

    stat = {"cand": 0, "crops": 0, "accept": 0,
            "dissent": 0, "no_read": 0, "detail": []}

    cand = []
    for it in items:
        if it.get("status") != "SINGLE":
            continue
        _dom = it.get("domain")
        if not _dom:
            try:
                from crosscheck import domain_of as _domof
                _dom = _domof(it.get("token") or "")
            except Exception:
                _dom = ""
        if _dom not in annot_domains:
            continue
        tok = (it.get("token") or "").strip()
        if not _is_size_like(tok):
            continue                       # 文字/字母重读无意义
        b = it.get("bbox") or [0, 0, 0, 0]
        if not (b[2] > b[0] and b[3] > b[1]):
            continue
        it["_refill_evidence"] = {"bbox": b, "why": "single_source"}
        cand.append(it)
    stat["cand"] = len(cand)
    if not cand:
        return stat

    crops = make_crops(cand, page_png, os.path.join(out_dir, "refill_single"),
                       pad=pad, scale=scale)
    if not crops:
        return stat
    stat["crops"] = len(crops)

    # cand 的索引和 make_crops 的 i 是同一套（make_crops 用 items 的 enumerate）
    idx2item = {i: it for i, it in enumerate(cand)}
    votes = {e: {} for e in engines}
    import gpu_lease
    for eng in engines:
        try:
            outs = gpu_lease.run_batch(eng, [{"image": p, "prompt": PROMPT,
                                              "max_tokens": 160} for _i, p in crops])
        except Exception as ex:
            stat["detail"].append({"engine_error": eng, "error": str(ex)})
            continue
        for (i, _p), o in zip(crops, outs):
            votes[eng][i] = (o.get("text") or "").strip().replace("\n", " ")

    for i, _p in crops:
        it = idx2item.get(i)
        if it is None:
            continue
        tok = (it.get("token") or "").strip()
        key = normalize.compare_key(tok)
        raw = {e: votes[e].get(i, "") for e in engines}
        got = {e: t for e, t in raw.items() if t}

        if len(got) < len(engines):
            it["refill_single_no_read"] = {"votes": raw, "why": "不足两家读出"}
            stat["no_read"] += 1
            continue

        keys = {e: normalize.compare_key(t) for e, t in got.items()}
        if len(set(keys.values())) == 1 and list(keys.values())[0] == key:
            it["superseded_token"] = tok
            it["status"] = "ACCEPT"
            it["review_required"] = False
            it["resolved_by"] = "B1_SINGLE_SOURCE_DUAL_VOTE"
            it["sources"] = list(it.get("sources") or []) + [e + ":focus" for e in got]
            it["votes"] = dict(it.get("votes") or {},
                               **{e + ":focus": t for e, t in got.items()})
            it["note"] = ((it.get("note") or "")
                          + "｜单源双票补证：%s 两家聚焦重读一致（%s）"
                          % (tok, "/".join(sorted(got)))).strip("｜")
            stat["accept"] += 1
            stat["detail"].append({"token": tok, "action": "accept", "votes": got})
        else:
            it["refill_single_dissent"] = {"votes": raw, "contract_key": key,
                                           "engine_keys": keys}
            it["note"] = ((it.get("note") or "")
                          + "｜单源双票不一致：%s（%s）" % (tok, raw)).strip("｜")
            stat["dissent"] += 1
            stat["detail"].append({"token": tok, "action": "dissent", "votes": got})
    return stat
