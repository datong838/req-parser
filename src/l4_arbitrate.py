# -*- coding: utf-8 -*-
"""l4_arbitrate.py — L4 有界仲裁（只对"互证拿不定"的项说话，不改任何读数）。

边界（v2 §4.1 / 分层契约 §L4，写死在代码里）
--------------------------------------------
1. **只在被叫到时说话**：`SINGLE` / `CONFLICT` / `no_evidence` / `LOW_CONF` / `ASYM`，
   其余（AUTO_PASS / ACCEPT / 噪声）直接返回 `not_required`。
2. **有界**：候选值只能来自入参 `candidates`（或该项自身读数），
   **绝不生成新 token**——自由发挥就是把"读数"变成"编数"。
3. **不改读数**：本模块只输出"这条判什么 + 凭什么"，原始 token/bbox/置信原样保留。
4. **可追溯**：每条结论带原因码（`schema/reason_codes.json` C 段）+ 依据（谁投的票）。
5. **预裁决**：`accept` 不等于"已确认"，知识库（L5）可推翻——`provisional=True`。

裁决规则（顺序即优先级，全部确定性，无 LLM）
------------------------------------------
R1 全军覆没            → need_confirm / C003_L4_NO_DECISION
R2 与候选等值（归一）  → accept / C002_TWO_SOURCE_NO_ARB（两家同值但需仲裁的情形）
R3 仅差易混字符        → accept / C005_OCR_GAP_VALUE（0/O、1/l、5/S、8/B）
R4 一方是另一方的符号补全（φ48 vs 48） → accept 带符号者 / C005_OCR_GAP_VALUE
R5 其余多值            → need_confirm / C004_CONTRADICT
R6 单源                → need_confirm / C001_SINGLE_SOURCE
R7 非对称公差          → need_confirm / C009_OFFSET_AMBIGUOUS
R8 几何权威一致        → accept 该候选 / C013_GEOM_AUTHORITY_MATCH
R9 几何权威冲突        → need_confirm / C014_GEOM_AUTHORITY_CONFLICT
R10 粒度差异（子串）   → 文本取细粒度 / 数值取完整形 / C015_GRANULARITY_DIFF
R12 数值截断           → accept 完整那条 / C017_NUM_TRUNCATED

R8/R9 的几何值从 `geom` 入参来（由 geom_authority 从 STP 数模量测并绑定），
仍是**候选只来自入参**：L4 自己不去读文件、不量尺寸、不新增 token。
"""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import normalize  # noqa: E402

DEC_ACCEPT = "accept"
DEC_CONFIRM = "need_confirm"
DEC_SKIP = "not_required"

R_NO_DECISION = "C003_L4_NO_DECISION"
R_CONTRADICT = "C004_CONTRADICT"
R_SINGLE = "C001_SINGLE_SOURCE"
R_OCR_GAP = "C005_OCR_GAP_VALUE"
R_TWO_NO_ARB = "C002_TWO_SOURCE_NO_ARB"
R_OFFSET = "C009_OFFSET_AMBIGUOUS"
R_GEOM_MATCH = "C013_GEOM_AUTHORITY_MATCH"
R_GEOM_CONFLICT = "C014_GEOM_AUTHORITY_CONFLICT"
R_GRANULARITY = "C015_GRANULARITY_DIFF"
R_TRUNCATED = "C017_NUM_TRUNCATED"
R_GRAMMAR = "C020_GRAMMAR_FILTER"
R_GRAMMAR_BAD = "C019_GRAMMAR_ILLEGAL"

import annot_grammar as _AG  # noqa: E402

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _num(text):
    """从读数取首个数值（`∅4.2±0.1` → 4.2）。取不到 → None。"""
    m = _NUM_RE.search(normalize.normalize_symbols(text or ""))
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None

# SYMBOL_SUSPECT 必须在内：R4 就是为"数值一致、符号域不同"（`∅10` vs `10`）写的，
# 但它从不在触发集合里 → R4 从未执行过，17 条符号歧义白占人工（2026-12-07 实测）。
_TRIGGERS = ("SINGLE", "CONFLICT", "LOW_CONF", "ASYM_TOLERANCE",
             "SYMBOL_SUSPECT", "NO_EVIDENCE")
# OCR 易混字符：只在**长度相同**时替换，避免把 φ48 和 480 判成同一读数
_CONFUSABLE = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1",
                             "S": "5", "s": "5", "B": "8", "Z": "2", "G": "6"})


def _key(t):
    return normalize.compare_key(t or "")


def _confusable_equal(a, b):
    if len(a) != len(b):
        return False
    return a.translate(_CONFUSABLE) == b.translate(_CONFUSABLE)


def _bare(t):
    """去掉前导符号（φ/R/M/Ø），用于"符号补全"判定。"""
    return (t or "").lstrip("φΦØø∅RrCcM")


def arbitrate(item, candidates=None, geom=None):
    """对单个互证项做有界仲裁。

    item: 互证输出项 {"token","status","bbox","page","sources","votes","conf"}
    candidates: 允许选择的候选读数列表（默认取 item 的 token + votes 里的读数）
    geom: 几何权威绑定结果（geom_authority.bind 给出）
          {"kind","value","src","matched","delta","tol","near"}
          给了就启用 R8/R9；不给等于没有数模，行为与旧版一致。
    返回 {"token","status_in","decision","chosen","reason_code","basis","provisional","note"}
    """
    status = item.get("status")
    token = item.get("token") or ""
    out = {"token": token, "status_in": status, "decision": DEC_SKIP,
           "chosen": None, "reason_code": None, "provisional": True,
           "basis": [], "note": ""}

    if status not in _TRIGGERS:
        out["note"] = "无需仲裁（%s）" % status
        return out

    # 候选池：入参 + 投票里出现过的读数；**不新增**
    pool = []
    for c in (candidates or []):
        if c and c not in pool:
            pool.append(c)
    for eng, v in (item.get("votes") or {}).items():
        t = v.get("text") if isinstance(v, dict) else v
        if t and t not in pool:
            pool.append(t)
    if token and token not in pool:
        pool.insert(0, token)
    out["candidates"] = list(pool)
    out["basis"] = [{"engine": e, "text": (v.get("text") if isinstance(v, dict) else v),
                     "bbox": item.get("bbox"), "page": item.get("page")}
                    for e, v in (item.get("votes") or {}).items()]

    # R1 全军覆没：没有任何读数可裁
    if not pool:
        out.update(decision=DEC_CONFIRM, reason_code=R_NO_DECISION,
                   note="无候选读数，fail-closed 转人工")
        return out

    # R2 归一后等值：两家其实读的是同一个数（φ48 与 Ø48），只差写法
    # 单源只有 1 个候选，不能走"写法差异"这条（那是两家读同一个数的场景）
    keys = {_key(p) for p in pool}
    if len(pool) >= 2 and len(keys) == 1:
        out.update(decision=DEC_ACCEPT, chosen=token or pool[0],
                   reason_code=R_TWO_NO_ARB,
                   note="候选归一后同值（%s），判为写法差异" % str(_key(pool[0])))
        return out

    # ---- R8/R9 几何权威（STP 数模量测，独立于 OCR/VLM 的第三方事实）----
    # 只在 geom_authority 按数值绑定成功的项上生效；绑定不到就没有"权威值"，
    # L4 不许自行去量、更不许把无关几何值硬套到这一项（否则就是编数）。
    # 非对称公差项不适用 R8：值对得上，公差写法（+0.6/-0 vs ±0.1）仍要人工判定。
    if geom and geom.get("value") is not None and status != "ASYM_TOLERANCE":
        gv = float(geom["value"])
        tol = float(geom.get("tol") or max(0.3, 0.0005 * abs(gv)))
        gsrc = geom.get("src") or "stp"
        if geom.get("ambiguous"):
            # 归属不唯一：多个几何特征都落在容差内（三层管 792.2/793.2 相距 1mm）。
            # 挑最像的那个是猜，不是裁决 → 交人工，并把候选几何值列清楚。
            cs = " / ".join("%g" % v for v in (geom.get("candidates") or []))
            out.update(decision=DEC_CONFIRM, reason_code=R_GEOM_CONFLICT,
                       note="几何归属不唯一：读数 %s 同时落在多个数模特征（%s）容差内，"
                            "需人工指定是哪一层/哪一段" % (geom.get("matched") or token, cs or "?"))
            return out
        if geom.get("near"):
            # R9：像同一特征但读数不一致 → 权威值与读数打架，必须人工
            if geom.get("out_of_band"):
                out.update(decision=DEC_CONFIRM, reason_code=R_GEOM_CONFLICT,
                           note="**几何与图纸不符**：数模量测 %g（%s）落在读数 %s 的公差带之外"
                                "（差 %.2f），需人工确认图纸与数模是否同版本"
                                % (gv, gsrc, token, abs((_num(token) or 0) - gv)))
                return out
            out.update(decision=DEC_CONFIRM, reason_code=R_GEOM_CONFLICT,
                       note="几何权威冲突：数模量测 %g（%s）与读数 %s 接近但不一致（差 %.2f，容差 %.2f），"
                            "公差/写法需人工判定" % (gv, gsrc, token, abs((_num(token) or 0) - gv), tol))
            return out
        # R8：候选里有一票落在几何容差内 → 那就是这一项的真值
        hit, hit_d = None, None
        for p in pool:
            v = _num(p)
            if v is None:
                continue
            d = abs(v - gv)
            if d <= tol and (hit_d is None or d < hit_d):
                hit, hit_d = p, d
        if hit is not None:
            rivals = [p for p in pool if p != hit]
            out.update(decision=DEC_ACCEPT, chosen=hit, reason_code=R_GEOM_MATCH,
                       note="几何权威佐证：%s 与数模量测 %g 一致（%s，差 %.2f）%s"
                            % (hit, gv, gsrc, hit_d,
                               ("；另有 %s 无几何对应" % " / ".join(rivals[:3])) if rivals else ""),
                       geom={"value": gv, "src": gsrc, "kind": geom.get("kind"),
                             "delta": round(hit_d, 3), "tol": tol})
            return out

    # R10 粒度差异：一票是另一票的子串，且都含汉字 → 同一内容被读成词/行两种粒度。
    # 用户 2026-12-07 裁决：取**细粒度**那条（更短、更精确），另一条记为粒度覆盖。
    # 只对含汉字的文本生效：数值不走这条（`8.7` ⊂ `8.7±0.1` 时取 8.7 会丢掉公差）。
    # R10-b 数值粒度：`8.7` ⊂ `8.7±0.1` → 取**更完整**的那条（带公差的那条信息更多）。
    # 用户 2026-12-07 裁决：数值上取超集，语义上取细粒度，两者方向相反，必须分开判。
    # 约束：两条首个数相等 + 短者是长者的前缀（防 `0.1` 这种"包含但不同特征"误取）。
    def _first_num(x):
        m = _NUM_RE.search(normalize.normalize_symbols(x or ""))
        return float(m.group(0)) if m else None
    numeric = [p for p in pool if p and not re.search(r"[\u4e00-\u9fff]", p)]
    if len(numeric) >= 2 and status != "ASYM_TOLERANCE":
        for a in sorted(numeric, key=len):
            for b in numeric:
                if a == b or len(a) < 2 or not b.startswith(a):
                    continue
                va, vb = _first_num(a), _first_num(b)
                if va is not None and va == vb:
                    out.update(decision=DEC_ACCEPT, chosen=b, reason_code=R_GRANULARITY,
                               note="数值粒度：%s 是 %s 的完整形式（含公差），按裁决取 %s"
                                    % (b, a, b))
                    return out

    # R10-c 非中文子串：形位公差基准框 `C` / `CM`、`B` / `BM` —— 短的只是被切断，
    # 长者（带材料条件修饰 M）才是完整写法，取长者。
    # 与中文方向相反：中文取细粒度（长的是多家字段粘在一起），拉丁取完整（短的是被切断）。
    _han = re.compile(r"[\u4e00-\u9fff]")
    latin = [p for p in pool if p and not _han.search(p) and re.search(r"[A-Za-z]", p)]
    if len(latin) >= 2:
        for a in sorted(latin, key=len):
            for b in latin:
                if a != b and a in b:
                    out.update(decision=DEC_ACCEPT, chosen=b, reason_code=R_GRANULARITY,
                               note="片段补全：%s 是 %s 被切断的形态，取完整者 %s" % (a, b, b))
                    return out

    textish = [p for p in pool if _han.search(p or "")]
    if len(textish) >= 2:
        for a in sorted(textish, key=len):
            for b in textish:
                # len>=1：单字片段（`版` / `绝` / `关`）也是同一条线的粒度差异，
                # 之前卡 len>=2 会把它们留成 CONFLICT 白占人工（H67A 实测 5 条）。
                if a != b and len(a) >= 1 and a in b:
                    out.update(decision=DEC_ACCEPT, chosen=a, reason_code=R_GRANULARITY,
                               note="粒度差异：%s 是 %s 的细粒度形式（同一内容），按裁决取 %s"
                                    % (a, b, a))
                    return out

    # R12 数值截断：`156.` / `156.8`、`8 + .1` 这类是**被切断**，不是另一个数。
    # 判据：短者是长者的前缀，且短者以 . ± + - 结尾（截断特征）。
    for a in sorted([p for p in pool if p], key=len):
        for b in pool:
            if a == b or len(a) < 3 or not b.startswith(a):
                continue
            # 后缀是分隔符即视为截断：`156.` 是 `156.8` 被切掉的形态（数值不等也成立）
            if a[-1] in ".±+-" and _first_num(a) is not None:
                out.update(decision=DEC_ACCEPT, chosen=b, reason_code=R_TRUNCATED,
                           note="数值截断：%s 是 %s 的残段（尾部被切），取完整者" % (a, b))
                return out

    # R3 易混字符：长度相同且仅差 0/O、1/l 这类
    same_len = [p for p in pool if len(p) == len(pool[0])]
    for i in range(len(same_len)):
        for j in range(i + 1, len(same_len)):
            if _confusable_equal(same_len[i], same_len[j]):
                out.update(decision=DEC_ACCEPT, chosen=same_len[i],
                           reason_code=R_OCR_GAP,
                           note="仅差易混字符（%s vs %s），按前者" % (same_len[i], same_len[j]))
                return out

    # R4 符号补全：φ48 与 48 —— 不带符号的那票是"符号丢失"，不是反对票。
    # 必须**选带符号那条**：老实现按 pool 顺序取第一个"去符号后能对上"的，
    # 结果常常选中裸值（实测 `∅10`/`10` 选了 `10`），把直径信息丢了。
    for p in pool:
        b = _bare(p)
        if b == p:
            continue                       # p 本身不带符号
        twin = [q for q in pool if q != p and _bare(q) == b]
        if twin:
            out.update(decision=DEC_ACCEPT, chosen=p, reason_code=R_OCR_GAP,
                       note="符号补全（%s vs %s）：取带符号方 %s，另一票视为符号丢失"
                            % (p, twin[0], p))
            return out

    # ---- R5-a 语法合法性筛选（2026-12-08 新增）----
    # 多值冲突里"挑一个信"是错的，但"按形态合法性淘汰污染"是确定的：
    # M50 实测 `8/4-7.2±0.1`（分数分子≥分母）与 `84-7.2±0.1`（tol 与尾巴矛盾）
    # 两条都非法，真值 `4-7.2±0.1` 根本不在候选里 → 不能硬选，但要淘汰这两条。
    # 反过来，若只有一条合法，就采信它：`105.2±0.1` vs `Ø5.2±0.1` → 后者。
    _lp = [(p, _AG.legal(_AG.parse(p))) for p in pool]
    _good = [p for p, (ok, _w) in _lp if ok]
    _bad = [(p, w) for p, (ok, w) in _lp if not ok]
    if _bad and len(_good) == 1:
        out.update(decision=DEC_ACCEPT, chosen=_good[0], reason_code=R_GRAMMAR,
                   note="语法裁决：%s 形态合法；%s 非法（%s）"
                        % (_good[0], "、".join(p for p, _ in _bad),
                           "、".join("%s=%s" % (p, w) for p, w in _bad)))
        return out

    # ---- R4-b 结构补全：数值与公差都相同，只差结构要素（Ø / 数量前缀）----
    # `2-02.4±0.1` 的 `0` 是 Ø 的误读（0/Ø 视觉易混）——数值对、结构丢，
    # 不是"两个不同的读数"。这与 R4（φ48 vs 48）同源，但 R4 用 `_bare` 比字符串，
    # 这里比**解析后的名义值+公差**，能覆盖前缀里的符号丢失（M50 p2 实测）。
    _pp = [(p, _AG.parse(p)) for p in pool]
    for p, pp in _pp:
        if not pp["ok"] or pp["nominal"] is None:
            continue
        for q, qp in _pp:
            if q == p or not qp["ok"] or qp["nominal"] is None:
                continue
            same_val = abs(pp["nominal"] - qp["nominal"]) < 1e-9
            same_tol = (pp["tol"] == qp["tol"])
            if same_val and same_tol and _AG._richness(pp) > _AG._richness(qp):
                out.update(decision=DEC_ACCEPT, chosen=p, reason_code=R_OCR_GAP,
                           note="结构补全（%s vs %s）：名义值与公差一致，取结构完整方 %s"
                                % (p, q, p))
                return out

    # R7 非对称公差：上偏差可读、下偏差未知，不许猜
    if status == "ASYM_TOLERANCE":
        out.update(decision=DEC_CONFIRM, reason_code=R_OFFSET,
                   note="单侧公差（%s）：下偏差需人工确认" % token)
        return out

    # R6 单源
    if status == "SINGLE":
        _ok1, _why1 = _AG.legal(_AG.parse(token or ""))
        _note = "仅单源读到（%s），不得升格为 AUTO_PASS" % token
        if not _ok1:
            # 单源 + 形态非法 = 几乎肯定是容器编号/相邻字符污染（`176-07±0.1`）。
            # 仍然转人工（不能凭"非法"就丢掉一个读数），但把病因写清楚，
            # 人一眼就知道该去看图上的三角里写了什么。
            _note += "；**形态非法（%s）** → 疑为焊接符号编号/相邻字符拼入，图上值需人工核对" % _why1
            out.update(decision=DEC_CONFIRM, reason_code=R_SINGLE, note=_note,
                       grammar_illegal=_why1)
            return out
        out.update(decision=DEC_CONFIRM, reason_code=R_SINGLE, note=_note)
        return out

    # R5 其余多值冲突
    _bad_txt = ""
    if _bad:
        _bad_txt = "；其中 %s 形态非法（%s）" % (
            "、".join(p for p, _ in _bad), "、".join(w for _, w in _bad))
    out.update(decision=DEC_CONFIRM, reason_code=R_CONTRADICT,
               note="多值不一致（%s），不挑一个信%s" % (" / ".join(pool[:4]), _bad_txt))
    return out


def arbitrate_items(items, candidates_by_item=None, geom_by_item=None):
    """批量仲裁：返回 {"decisions","stats","unresolved"}。

    candidates_by_item: {item_index: [候选...]}，没给的项从自身 votes 取。
    geom_by_item:       {item_index: geom_binding}，来自 STP 量测绑定（见 geom_authority）。
    """
    decisions = []
    for i, it in enumerate(items):
        cands = (candidates_by_item or {}).get(i)
        g = (geom_by_item or {}).get(i)
        d = arbitrate(it, candidates=cands, geom=g)
        d["index"] = i
        decisions.append(d)

    stats = {DEC_ACCEPT: 0, DEC_CONFIRM: 0, DEC_SKIP: 0}
    for d in decisions:
        stats[d["decision"]] = stats.get(d["decision"], 0) + 1
    unresolved = [d for d in decisions if d["decision"] == DEC_CONFIRM]
    return {"decisions": decisions, "stats": stats, "unresolved": unresolved,
            "note": "accept 为预裁决（provisional），KB 侧可推翻；need_confirm 必须人工"}
