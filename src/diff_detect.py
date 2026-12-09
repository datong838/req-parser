# -*- coding: utf-8 -*-
"""正误图差分检出（M9 · 审核差分）。

用途：同一零件的**正确版**与**错误版**图纸做对比，找出"哪一处被改坏了"。
这是工程图审核的真实场景（客户给标准图 + 待审图，或同一零件的两版）。

## 设计约束（全部有实测依据，2026-11-26）

1. **比例坐标配对，不用像素**
   T01 正确图是 A3（297×420mm）、错误图是 A4（210×297mm），差 √2 等比。
   实测：同文本对在比例坐标下的中位距离 **0.0005**（几乎重合），
   而像素坐标下同一处能差 855px。→ 必须用 0~1 相对坐标。

2. **严格比较，不做符号归一**
   `φ42 H7` vs `φ42 h7`（公差带等级）、`8×42×48×8 EQS` vs `□8×42×48×8 EQS`
   （花键符号改矩形）——**差异本身就是纠错点**。
   若沿用 three-vote 的宽松键（V/∅ 归一、大小写折叠）会把这些全吃掉。
   → 只做"空白归一"，其余原样比。

3. **印章杂字只降级、不丢弃**
   盖章区在两图上的 OCR 结果不同（`夏勇` vs `关`、`委务` vs `查委务`），
   会产生同位置、纯中文短串的"假差异"。标 SIGNAL_NOISE 排到最后，
   **仍然记录**（不丢弃原则，人工可一眼判掉）。

4. **布局不一致时 fail-closed**
   若大量项位置对不上（模拟"两张图根本不是同一零件"），
   差分结果不可信 → `reliable=False` + 原因，禁止下游当结论用。

## 输出信号分级（供人工优先排序）

    SIGNAL_SYMBOL  符号/字母大小写差异 → 最高价值（公差带、花键符号、直径符号）
    SIGNAL_NUMERIC 数值差异 → 高价值（尺寸改错）
    SIGNAL_TEXT    其他文本差异 → 中
    SIGNAL_NOISE   纯中文短串（≤3字）且两串均无数字 → 疑印章杂字，最低
"""

import re

# ---------- 常量（集中定义，禁止散落） ----------
# 位置配对容差：比例坐标下的中心距离。
# 实测（2026-11-26）：同文本对中位距离 0.0005，但 OCR 框中心抖动可达 0.013~0.018
# （文字框宽度差异会导致中心偏移）。初版 0.012 偏紧，会把同一条标注误判成
# "缺失 + 多出"（单元测试抓到）。取 0.02 ≈ 一个字高，明显小于相邻标注的典型
# 间距（>0.028），一对一贪心配对下误配风险可控。
PAIR_TOL = 0.02

# 文本锚定的宽容差：错误图可能把整组标注平移（实测 T01 左移 120px ≈ 0.048），
# 此时真配对的距离会超过 PAIR_TOL。用"文本相似度"兜住，而不是无限放宽距离。
TOL_WIDE = 0.07
# 文本相似度门槛（casefold 后 difflib 比值）。`φ42 H7` vs `φ42 h7` 实测 0.86。
SIM_MIN = 0.6
# 短于此长度的文本不参与文本锚定（单字符 `1`/`A` 相似度虚高，必须靠位置）
SHORT_TEXT = 3

# 纯中文短串的长度上限（印章竖排字多为 1~3 字）
SEAL_MAX_LEN = 3

# fail-closed：配对率低于此值判定两图布局不一致
MIN_PAIR_RATIO = 0.5

SIGNAL_SYMBOL = "SYMBOL"
SIGNAL_NUMERIC = "NUMERIC"
SIGNAL_TEXT = "TEXT"
SIGNAL_NOISE = "NOISE"
SIGNAL_VARIANT = "VARIANT"      # 疑 OCR 字形变体（非真实改动）

_SIGNAL_RANK = {SIGNAL_SYMBOL: 0, SIGNAL_NUMERIC: 1, SIGNAL_TEXT: 2,
                SIGNAL_VARIANT: 3, SIGNAL_NOISE: 4}

_CJK_RE = re.compile(r"^[\u3400-\u4dbf\u4e00-\u9fff]+$")

# OCR 常把分隔符/度符号读成不同形式（实测：`30°` 被读成 `30/0` 与 `300`）。
# 这些字符的增删**不代表图纸改动**，只代表识别不稳。
_DELIM_CHARS = set("°。∘.,\\/;:|_-'` ")


def _norm_space(text):
    """只做空白归一（连续空白折叠）。**不做符号/大小写归一**——那是纠错点本身。"""
    return " ".join((text or "").split())


def _center(b):
    return ((float(b[0]) + float(b[2])) / 2.0, (float(b[1]) + float(b[3])) / 2.0)


def _rel(t, w, h):
    """token 中心的相对坐标（0~1）。w/h <= 0 时退化为 (0,0) 并由调用方判不可靠。"""
    if not w or not h:
        return (0.0, 0.0)
    cx, cy = _center(t.get("bbox") or [0, 0, 0, 0])
    return (cx / float(w), cy / float(h))


def _is_seal_like(a, b):
    """两串是否都像印章杂字：纯中文、长度 ≤ SEAL_MAX_LEN、均不含数字/字母。"""
    sa, sb = _norm_space(a), _norm_space(b)
    if not sa or not sb:
        return False
    if len(sa) > SEAL_MAX_LEN or len(sb) > SEAL_MAX_LEN:
        return False
    return bool(_CJK_RE.match(sa)) and bool(_CJK_RE.match(sb))


def _has_digit(s):
    return any(ch.isdigit() for ch in (s or ""))


def _digit_multiset(s):
    """数字字符的多重集合（用于判断"数值本身是否变了"）。"""
    from collections import Counter
    return Counter(ch for ch in (s or "") if ch.isdigit())


def _strip_delims(s):
    return "".join(ch for ch in s if ch not in _DELIM_CHARS)


def classify_signal(ok_text, ng_text):
    """给一对差异分级（决定人工处理优先级，不决定是否记录）。

    判据顺序很重要（2026-11-26 单元测试 + 肉眼核对抓到两次）：
      1) `φ42 H7` vs `φ42 h7` 含数字，但数字部分相同、只差大小写
         → 公差带等级错误（SYMBOL），不能因为"含数字"判成数值错误
      2) `30°` 被 OCR 读成 `30/0` 与 `300`（两图实际相同，肉眼核对确认）
         → 只差分隔符/度符号 → VARIANT（疑字形变体，低置信，不占人工重点）
    """
    a, b = _norm_space(ok_text), _norm_space(ng_text)
    if _is_seal_like(a, b):
        return SIGNAL_NOISE
    # 1) 只差大小写 → 代号/公差带等级（H7 vs h7）
    if a.casefold() == b.casefold():
        return SIGNAL_SYMBOL
    # 2) 只差分隔符/度符号 → OCR 字形变体（`30/0` vs `300`）
    if _strip_delims(a).casefold() == _strip_delims(b).casefold():
        return SIGNAL_VARIANT
    # 3) 数字本身变了 → 尺寸数值错误
    if _digit_multiset(a) != _digit_multiset(b):
        return SIGNAL_NUMERIC
    # 4) 数字相同、符号/字母不同
    sym = set("φ∅Øø□±×°RrHh") | set("+-/")
    if (set(a) & sym) != (set(b) & sym):
        return SIGNAL_SYMBOL
    return SIGNAL_TEXT


def pair_by_position(ok_tokens, ng_tokens, ok_size, ng_size, tol=PAIR_TOL,
                     tol_wide=TOL_WIDE):
    """两阶段一对一配对：先文本锚定，再纯距离。

    为什么不能只用距离（2026-11-26 实测踩坑）：
        T01 错误图把 `φ48 H10` 和 `φ42 H7` 这一组标注**整体左移了 120px**，
        于是 `φ48 H10`(正确) 与 `φ42 h7`(错误) 相距仅 0.018，
        而真正的配对 `φ42 H7`↔`φ42 h7` 相距 0.048。
        纯距离贪心会把前者配掉，导致**真纠错点被错配掩盖**（报成"φ48 H10→φ42 h7"）。

    阶段 A（文本锚定）：在较宽距离内（tol_wide），文本相似度 ≥ SIM_MIN 的候选
        按（相似度降序，距离升序）贪心配对。只对 len ≥ SHORT_TEXT 的文本生效——
        单字符（`1`/`A`/`M`）相似度天然虚高，必须靠位置。
    阶段 B（纯距离）：剩余项在 tol 内按距离贪心配对。
    阶段 C：剩余 → missing / extra。

    返回 (pairs, unpaired_ok, unpaired_ng)；pairs 为 [(ok_tok, ng_tok, dist)]。
    """
    from difflib import SequenceMatcher

    ow, oh = ok_size
    nw, nh = ng_size
    points = []
    for i, o in enumerate(ok_tokens):
        ox, oy = _rel(o, ow, oh)
        for j, n in enumerate(ng_tokens):
            nx, ny = _rel(n, nw, nh)
            d = ((ox - nx) ** 2 + (oy - ny) ** 2) ** 0.5
            if d <= tol_wide:
                a = _norm_space(o.get("text", "")).casefold()
                b = _norm_space(n.get("text", "")).casefold()
                sim = (SequenceMatcher(None, a, b).ratio()
                       if (len(a) >= SHORT_TEXT and len(b) >= SHORT_TEXT) else 0.0)
                points.append((d, -sim, i, j, sim))

    used_o, used_n, pairs = set(), set(), []

    # 阶段 A：文本锚定（相似度优先，其次距离）
    cand_a = [p for p in points if p[4] >= SIM_MIN and p[0] <= tol_wide]
    cand_a.sort(key=lambda t: (round(t[1], 6), round(t[0], 9), t[2], t[3]))
    for d, _nsim, i, j, _sim in cand_a:
        if i in used_o or j in used_n:
            continue
        used_o.add(i)
        used_n.add(j)
        pairs.append((ok_tokens[i], ng_tokens[j], d))

    # 阶段 B：纯距离（严格容差）
    cand_b = [p for p in points if p[0] <= tol]
    cand_b.sort(key=lambda t: (round(t[0], 9), t[2], t[3]))
    for d, _nsim, i, j, _sim in cand_b:
        if i in used_o or j in used_n:
            continue
        used_o.add(i)
        used_n.add(j)
        pairs.append((ok_tokens[i], ng_tokens[j], d))

    un_ok = [t for i, t in enumerate(ok_tokens) if i not in used_o]
    un_ng = [t for j, t in enumerate(ng_tokens) if j not in used_n]
    return pairs, un_ok, un_ng


def diff(ok_tokens, ng_tokens, ok_size, ng_size, tol=PAIR_TOL):
    """对比正确图与待审图的 token 集。

    参数：
        ok_tokens / ng_tokens: [{"text","bbox",...}]（顺序无关，内部排序保证确定性）
        ok_size / ng_size:     (width, height)，来自渲染图实际像素

    返回：
        {"changed": [...], "missing": [...], "extra": [...],
         "page": {...}, "stats": {...}}

    - changed: 位置对上了但值不同（含符号大小写差异）
    - missing: 正确图有、待审图没有（漏标注）
    - extra:   待审图多出来的（多加的标注/错误尺寸链）
    """
    ok_size = tuple(ok_size or (0, 0))
    ng_size = tuple(ng_size or (0, 0))
    size_mismatch = bool(ok_size[0] and ng_size[0] and ok_size != ng_size)

    page = {
        "ok_size": list(ok_size),
        "ng_size": list(ng_size),
        "size_mismatch": size_mismatch,
        "note": ("两图页面尺寸不同（可能纸型不同），已按比例坐标对齐"
                 if size_mismatch else "两图页面尺寸相同"),
    }

    pairs, un_ok, un_ng = pair_by_position(ok_tokens, ng_tokens, ok_size, ng_size, tol)

    changed = []
    for o, n, d in pairs:
        a, b = _norm_space(o.get("text", "")), _norm_space(n.get("text", ""))
        if a == b:
            continue
        sig = classify_signal(a, b)
        # 置信度：短标注（<3 字符）在密集区极易与相邻标注错配，证据弱
        if min(len(a), len(b)) < SHORT_TEXT:
            conf_level = "low"
            note = "短标注（≤2 字符），位置相近但内容不同，可能是相邻标注错配，需人工确认"
        elif sig == SIGNAL_VARIANT:
            conf_level = "low"
            note = "仅差分隔符/度符号，疑 OCR 字形变体（实测 `30°` 被读成 `30/0` 与 `300`），非图纸改动"
        elif sig == SIGNAL_NOISE:
            conf_level = "low"
            note = "疑为印章/杂字变化（位置相同、纯中文短串），建议忽略"
        elif sig == SIGNAL_SYMBOL:
            conf_level = "high"
            note = "同位置、仅符号/大小写不同（典型：公差带等级、直径符号）"
        else:
            conf_level = "medium"
            note = "同位置读数不同"
        changed.append({
            "signal": sig,
            "signal_rank": _SIGNAL_RANK[sig],
            "confidence": conf_level,
            "ok_text": o.get("text", ""),
            "ng_text": n.get("text", ""),
            "ok_bbox": list(o.get("bbox") or [0, 0, 0, 0]),
            "ng_bbox": list(n.get("bbox") or [0, 0, 0, 0]),
            "dist": round(d, 6),
            "conf": o.get("conf"),
            "note": note,
        })

    missing = []
    for t in un_ok:
        sig = classify_signal(t.get("text", ""), "")
        missing.append({
            "signal": sig,
            "signal_rank": _SIGNAL_RANK[sig],
            "text": t.get("text", ""),
            "ok_bbox": list(t.get("bbox") or [0, 0, 0, 0]),
            "conf": t.get("conf"),
            "note": "正确图有此标注，待审图未读到（可能是漏标/被删）",
        })

    extra = []
    for t in un_ng:
        sig = classify_signal("", t.get("text", ""))
        extra.append({
            "signal": sig,
            "signal_rank": _SIGNAL_RANK[sig],
            "text": t.get("text", ""),
            "ng_bbox": list(t.get("bbox") or [0, 0, 0, 0]),
            "conf": t.get("conf"),
            "note": "待审图多出的标注（可能是多加尺寸/尺寸链封闭）",
        })

    # 排序：信号优先级 → y → x（保证人工看到的顺序稳定）
    _CONF_RANK = {"high": 0, "medium": 1, "low": 2}

    def _k_ok(it):
        return (_CONF_RANK.get(it.get("confidence"), 1), it["signal_rank"],
                round(it["ok_bbox"][1], 1), round(it["ok_bbox"][0], 1),
                it.get("ok_text") or it.get("text", ""))

    def _k_ng(it):
        return (it["signal_rank"], round(it["ng_bbox"][1], 1), round(it["ng_bbox"][0], 1),
                it.get("ng_text") or it.get("text", ""))

    changed.sort(key=_k_ok)
    missing.sort(key=_k_ok)
    extra.sort(key=_k_ng)

    n_ok, n_ng = len(ok_tokens), len(ng_tokens)
    matched = len(pairs)
    base = max(n_ok, n_ng) or 1
    pair_ratio = matched / float(base)

    # fail-closed：布局严重不一致 / 任一方为空 → 差分不可信
    reliable, reason = True, ""
    if n_ok == 0 and n_ng == 0:
        reliable, reason = False, "两图均未读出任何文字，差分无意义"
    elif n_ok == 0 or n_ng == 0:
        reliable, reason = False, ("一方未读出任何文字（正确图 %d 条 / 待审图 %d 条），"
                                   "无法判断差异真伪" % (n_ok, n_ng))
    elif pair_ratio < MIN_PAIR_RATIO:
        reliable, reason = False, (
            "两图布局不一致（配对率 %.0f%% < %.0f%%），可能不是同一零件或版式被重排，"
            "差分结果不可作为结论" % (pair_ratio * 100, MIN_PAIR_RATIO * 100))

    stats = {
        "n_ok": n_ok,
        "n_ng": n_ng,
        "matched": matched,
        "pair_ratio": round(pair_ratio, 4),
        "changed": len(changed),
        "missing": len(missing),
        "extra": len(extra),
        "noise": sum(1 for c in changed if c["signal"] == SIGNAL_NOISE),
        "high_conf": sum(1 for c in changed if c.get("confidence") == "high"),
        "low_conf": sum(1 for c in changed if c.get("confidence") == "low"),
        "symbol": sum(1 for c in changed if c["signal"] == SIGNAL_SYMBOL),
        "numeric": sum(1 for c in changed if c["signal"] == SIGNAL_NUMERIC),
        "empty": (n_ok == 0 and n_ng == 0),
        "reliable": reliable,
        "unreliable_reason": reason,
        "tol": tol,
    }
    return {"changed": changed, "missing": missing, "extra": extra,
            "page": page, "stats": stats}


def report_lines(result, max_per_bucket=12):
    """把差分结果转成人类可读的几行（供 CLI / 日志）。"""
    st = result["stats"]
    out = []
    if not st["reliable"]:
        out.append("⚠ 差分不可信：%s" % st["unreliable_reason"])
    out.append("配对 %d/%d（%.0f%%）| 改动 %d（高置信 %d / 低置信 %d）| 缺失 %d | 多出 %d | 疑印章 %d"
               % (st["matched"], max(st["n_ok"], st["n_ng"]), st["pair_ratio"] * 100,
                  st["changed"], st.get("high_conf", 0), st.get("low_conf", 0),
                  st["missing"], st["extra"], st["noise"]))
    for label, bucket, kf in (
            ("改动", result["changed"], "ok_bbox"),
            ("缺失", result["missing"], "ok_bbox"),
            ("多出", result["extra"], "ng_bbox")):
        if not bucket:
            continue
        out.append("  【%s】" % label)
        for it in bucket[:max_per_bucket]:
            lvl = it.get("confidence") or ""
            tag = "[%s%s]" % (it["signal"], ("·" + lvl) if lvl else "")
            if label == "改动":
                out.append("    %s %r → %r  @%s" % (
                    tag, it["ok_text"], it["ng_text"],
                    [round(v) for v in it["ok_bbox"]]))
            else:
                out.append("    %s %r  @%s" % (
                    tag, it["text"], [round(v) for v in it[kf]]))
        if len(bucket) > max_per_bucket:
            out.append("    …另 %d 项" % (len(bucket) - max_per_bucket))
    return out


def main():
    import json
    import os
    import subprocess
    import sys

    if len(sys.argv) < 3:
        print(__doc__)
        print("用法: python src/diff_detect.py <正确图.png> <待审图.png>")
        return 0

    def l1(png):
        out = subprocess.run([sys.executable,
                              os.path.join(os.path.dirname(__file__), "ocr_l1.py"),
                              png, "--json"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace")
        for line in reversed(out.stdout.splitlines()):
            if line.strip().startswith("{"):
                return json.loads(line)["tokens"]
        raise RuntimeError("L1 无 JSON 输出: %s" % out.stderr[-300:])

    from PIL import Image
    a, b = sys.argv[1], sys.argv[2]
    ok, ng = l1(a), l1(b)
    r = diff(ok, ng, Image.open(a).size, Image.open(b).size)
    for ln in report_lines(r):
        print(ln)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
