# -*- coding: utf-8 -*-
"""semantic_rules.py — 国标语义约束（显性化）+ 双通道「理性互补」确认。

2026-12-15 用户：
  · 「1.3  -0.1」缺上偏差 → 恰好 `1.3±0.1` 补完整（别人看漏了，你补上）
  · 「1.3 -0.1」和「1.3 -0.2」→ 打架（互斥），且都缺上偏差 —— 误差是上下成对出的
  · 把类似约束做成规则校验；把全部国标语义里的约束拉出来显性化

规则清单同源：docs/04-国标知识库/tables/semantic_constraints.json
"""
import re

_NUM = r"\d+(?:\.\d+)?"
_MINUS = r"[-\u2212]"


# ---------------- 偏差解析 ----------------
def parse_deviations(text):
    """抽出「名义 + 偏差」候选。

    返回 [{"nominal","upper","lower","raw","complete","symmetric"}]
      upper/lower 为 None 表示该侧缺失（如 `1.3 -0.1` 缺上偏差）。
    """
    t = text or ""
    out = []

    # ① 对称：1.3±0.1
    for m in re.finditer(r"(?<![\d.])(" + _NUM + r")\s*±\s*(" + _NUM + r")", t):
        v = float(m.group(2))
        out.append({"nominal": m.group(1), "upper": v, "lower": -v,
                    "raw": m.group(0), "complete": True, "symmetric": True})

    # ② 非对称成对：1.3+0.1-0.25  /  6+0.2 -0
    for m in re.finditer(r"(?<![\d.])(" + _NUM + r")\s*\+\s*(" + _NUM + r")\s*" + _MINUS + r"\s*(" + _NUM + r")", t):
        out.append({"nominal": m.group(1), "upper": float(m.group(2)), "lower": -float(m.group(3)),
                    "raw": m.group(0), "complete": True, "symmetric": False})

    # ②b 下偏差 0 不写负号：`3+2/0`（+2 在上、0 在下就是 0，不是 -0）
    for m in re.finditer(r"(?<![\d.])(" + _NUM + r")\s*\+\s*(" + _NUM + r")\s*/\s*(0(?:\.0+)?)(?![\d.])", t):
        out.append({"nominal": m.group(1), "upper": float(m.group(2)), "lower": 0.0,
                    "raw": m.group(0), "complete": True, "symmetric": False})

    # ③ 只有单侧：`1.3 -0.1`（缺上偏差）—— 排除 ② 的尾巴 / 紧跟 ± 的「数量前缀+尺寸」如 16-5±0.15
    _spans = []
    for d in out:
        i = t.find(d["raw"])
        if i >= 0:
            _spans.append((i, i + len(d["raw"])))
    for m in re.finditer(r"(?<![\d.])(" + _NUM + r")(\s*" + _MINUS + r"\s*" + _NUM + r")(?![\d.])(?!\s*[+\-]?\s*\d)", t):
        tail = t[m.end(): m.end() + 4]
        if re.match(r"\s*\+", tail) or tail.lstrip().startswith("±"):
            continue
        if any(a <= m.start() < b for a, b in _spans):
            continue
        raw = m.group(0)
        if raw.endswith("±") or any(d["raw"] in raw or raw in d["raw"] for d in out):
            continue
        out.append({"nominal": m.group(1), "upper": None,
                    "lower": -float(m.group(2).strip().replace(" ", "").replace("\u2212", "-")),
                    "raw": raw, "complete": False, "symmetric": False})
    # 去重（同 raw 只留一条）
    seen = set()
    uniq = []
    for d in out:
        if d["raw"] in seen:
            continue
        seen.add(d["raw"])
        uniq.append(d)
    return uniq


def check_tolerance_text(text):
    """校验文本里的偏差写法；返回问题列表（[{"rule","token","msg"}]）。"""
    probs = []
    devs = parse_deviations(text)
    for d in devs:
        if not d["complete"]:
            miss = "上偏差" if d["upper"] is None else "下偏差"
            probs.append({"rule": "C01_tol_pair", "token": d["raw"],
                          "msg": "「%s」缺%s —— 偏差上下成对出；对称应写 ±x，否则补全两个" % (d["raw"], miss)})
            continue
        if d["upper"] < d["lower"]:
            probs.append({"rule": "C03_tol_order", "token": d["raw"],
                          "msg": "上偏差 < 下偏差「%s」" % d["raw"]})
    # 同一名义 → 多组不同偏差 = 互斥
    bynom = {}
    for d in devs:
        bynom.setdefault(d["nominal"], set()).add((d["upper"], d["lower"]))
    for nom, s in bynom.items():
        if len(s) > 1:
            probs.append({"rule": "C16_tol_conflict", "token": nom,
                          "msg": "同一名义 %s 出现 %d 组不同偏差 → 互斥，不能互补" % (nom, len(s))})
    return probs


def check_prefix_value(text):
    """C07：⌀ / R / S⌀ / SR / □ 后必须跟数值（目视：⌀ 后面没数字=不完整）。"""
    t = text or ""
    probs = []
    for m in re.finditer(r"[⌀∅φΦ]\s*(?!\d)", t):
        probs.append({"rule": "C07_prefix_value", "token": m.group(0),
                      "msg": "「⌀」后没有数值（可能是 OCR 把 ⌀ 和数字拆开了）"})
    return probs


# ---------------- 双通道「理性互补」 ----------------
def _nums(s):
    return set(re.findall(r"\d+(?:\.\d+)?", s or ""))


def normalize_dev_text(text):
    """把各通道的偏差写法归一（LaTeX 上标 / `+/-` / 斜杠上下偏差 / 全角）。

    实测 hunyuan 会把偏差写成 `Φ 29.6^{+0.1}_{-0.25}`（LaTeX 上标）或 `21+/-0.5`，
    qwen 会写 `Φ29.6 +0.1 -0.25`、`10+0.1 -0.1` —— 字面不同、数字相同。
    """
    t = text or ""
    # LaTeX 上标/下标：29.6^{+0.1}_{-0.25} → 29.6+0.1-0.25
    # 下偏差 0 就是 0，不写负号：3^{+2}_{0} → 3+2/0（不产生 -0）
    def _sub_with_sign(m):
        sign = (m.group(1) or "").replace("\u2212", "-")
        num = m.group(2)
        if float(num) == 0 and sign != "+":
            return "/" + num
        return (sign or "-") + num

    t = re.sub(r"\^\s*\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"_\s*\{\s*([+\-\u2212]?)\s*(\d+(?:\.\d+)?)\s*\}", _sub_with_sign, t)
    t = re.sub(r"\^\s*([+\-\u2212]?\d+(?:\.\d+)?)", r"\1", t)
    t = re.sub(r"_\s*([+\-\u2212])?\s*(\d+(?:\.\d+)?)", _sub_with_sign, t)
    # 全角 → 半角（只换符号，不动中文）
    for a, b in (("＋", "+"), ("－", "-"), ("／", "/"), ("．", ".")):
        t = t.replace(a, b)
    # `+/-0.5` / `+ / - 0.5` → `±0.5`
    t = re.sub(r"\+\s*/\s*[-\u2212]\s*(?=\d)", "±", t)
    # 下偏差为 0：`+2/0`、`+2/-0`、`+2\0` 统一成 `+2/0`（0 就是 0，不写 -0；2026-12-16 G68 I0062）
    t = re.sub(r"([+\-\u2212]\s*\d+(?:\.\d+)?)\s*[/\\]\s*[+\-\u2212]?\s*(0(?:\.0+)?)(?![\d.])",
               lambda m: m.group(1) + "/" + m.group(2), t)
    # 上下偏差用 `/` 或 `\` 隔开（非零）：`+0.1/-0.25` → `+0.1-0.25`
    t = re.sub(r"([+\-\u2212]\s*\d+(?:\.\d+)?)\s*[/\\]\s*([+\-\u2212]\s*\d+(?:\.\d+)?)",
               r"\1\2", t)
    # 下偏差写成 `-0` 的也归回 `/0`（0 就是 0，不写 -0）
    t = re.sub(r"(\+\s*\d+(?:\.\d+)?)\s*-\s*(0(?:\.0+)?)(?![\d.])", r"\1/\2", t)
    # OCR 把叠写的上下偏差拆成空格（同一行）：`3+2 0`、`6 +0.1 0` → `3+2/0`（下偏差 0 保留 0）
    t = re.sub(r"(?<![\d.])(\d+(?:\.\d+)?)[ \t]*\+[ \t]*(\d+(?:\.\d+)?)[ \t]+(0(?:\.0+)?)(?![\d.])",
               r"\1+\2/\3", t)
    return t


def _extract_candidates(h):
    """从归一后的 hunyuan 文本里抽「名义+偏差」候选串（含单侧上偏差）。"""
    cands, spans = [], []
    pats = [
        r"(?<![\d.])(" + _NUM + r")\s*±\s*(" + _NUM + r")",
        r"(?<![\d.])(" + _NUM + r")\s*\+\s*(" + _NUM + r")\s*" + _MINUS + r"\s*(" + _NUM + r")",
        r"(?<![\d.])(" + _NUM + r")\s*\+\s*(" + _NUM + r")\s*/\s*(0(?:\.0+)?)(?![\d.])",
    ]
    for pat in pats:
        for m in re.finditer(pat, h):
            cands.append(m.group(0)); spans.append((m.start(), m.end()))
    # 单侧上偏差：`10+0.1` / `3+2`（下偏差没被读出/被截断）
    for m in re.finditer(r"(?<![\d.])(" + _NUM + r")\s*\+\s*(" + _NUM + r")(?![\d.])", h):
        if any(a <= m.start() < b or a < m.end() <= b for a, b in spans):
            continue
        # 排除范围后缀：`2 - 6 + 0.2` 里的 `6 + 0.2` 不是「6 的上偏差」
        if re.search(r"\d\s*" + _MINUS + r"\s*$", h[:m.start()]):
            continue
        cands.append(m.group(0)); spans.append((m.start(), m.end()))
    # 去重 + 去掉「被更长候选包住」的短候选（`10+0.1` ⊂ `10+0.1-0.1`）
    uniq = []
    for c in cands:
        if any(c != o and c in o for o in cands):
            continue
        if c not in uniq:
            uniq.append(c)
    return uniq


def _cand_sig(c):
    """候选串 → (nominal, upper, lower)；单侧上偏差 lower=None。"""
    s = (c or "").replace(" ", "")
    m = re.match(r"(?<![\d.])(\d+(?:\.\d+)?)\s*±\s*(\d+(?:\.\d+)?)", s)
    if m:
        v = float(m.group(2))
        return (m.group(1), v, -v)
    m = re.match(r"(?<![\d.])(\d+(?:\.\d+)?)\s*\+\s*(\d+(?:\.\d+)?)\s*" + _MINUS + r"\s*(\d+(?:\.\d+)?)", c or "")
    if m:
        return (m.group(1), float(m.group(2)), -float(m.group(3)))
    m = re.match(r"(?<![\d.])(\d+(?:\.\d+)?)\s*\+\s*(\d+(?:\.\d+)?)\s*/\s*0(?:\.0+)?", s)
    if m:
        return (m.group(1), float(m.group(2)), 0.0)
    m = re.match(r"(?<![\d.])(\d+(?:\.\d+)?)\s*\+\s*(\d+(?:\.\d+)?)", s)
    if m:
        return (m.group(1), float(m.group(2)), None)
    return None


def _norm_sym(t):
    t = (t or "").replace(" ", "").strip()
    for ch in "φΦ∅⌀ø":
        t = t.replace(ch, "Ø")
    return t


def _sub_ok(short, long_):
    """short 是否是 long_ 里的同一标注片段（否则就是小数吞并/串位，如 `5+0.3` ⊂ `9.5+0.3`）。"""
    if not short or not long_:
        return False
    i = long_.find(short)
    while i >= 0:
        j = i + len(short)
        # 右边界：后面不能紧跟数字/小数点（挡 `0.2` 误配 `0.25`、`15+0.3` 误配 `15+0.30`）
        if j >= len(long_) or not (long_[j].isdigit() or long_[j] == "."):
            pre = long_[:i]
            if not short[0].isdigit():
                return True                     # 以符号开头（`±0.2`/`Ø6±0.1`）→ 片段引用
            if (not pre) or (pre[-1] not in "0123456789."):
                return True                     # 前面是符号/分隔符/串首
            if re.fullmatch(r"\d{1,2}", pre):
                return True                     # 序号连读前缀（`796.2±0.5` = 7 + `96.2±0.5`）
        i = long_.find(short, i + 1)
    return False


def token_consistent(token, cand):
    """候选与契约 token 是否同一标注（防张冠李戴：不能用同单元的别的尺寸来"确认"）。

    真值来源：契约 token 是这一处的 OCR 原记录，候选是双通道读到的串。
    允许三种关系：
      · 一方是另一方片段（去空格/统一 ⌀ 后，带数字边界）：`3/8-∅5.8±0.2` ⊃ `5.8±0.2`、
        `78.5±0.1` = 序号 7 + `8.5±0.1`
      · token 的数字集合 ⊆ 候选（token 缺符号/缺下偏差，候选补全）：`5+0.15` ↔ `5±0.15`
      · 候选数字 ⊆ token 数字
    数字/片段都对不上 → 不是同一标注 → 不能拿它确认（如 token=`10` vs 候选=`5±0.15`、
    token=`5+0.3` vs 候选=`9.5+0.3`）。
    """
    if not token:
        return True                     # 未传 token：保持旧行为
    tn, cn = _norm_sym(token), _norm_sym(cand)
    if not tn or not cn:
        return False
    if _sub_ok(cn, tn) or _sub_ok(tn, cn):
        return True
    tns, cns = _nums(tn), _nums(cn)
    if tns and tns <= cns:
        return True
    if cns and cns <= tns:
        return True
    return False


def _covered(c, qn, qtext, hn):
    """候选的数字是否被 qwen 读到（含「连读前缀」拆分：`2732.7` = 27 + 32.7）。"""
    ns = _nums(c)
    if not ns:
        return False
    if ns <= qn:
        return True
    for n in ns - qn:
        ok = False
        for q in qn:
            if q != n and q.endswith(n) and len(q) > len(n):
                p = q[:-len(n)]
                # 前缀是序号（1~2 位）且 hunyuan 把它单独读出来了
                if re.fullmatch(r"\d{1,2}", p) and p in hn:
                    ok = True
                    break
        if not ok:
            return False
    return True


def cross_confirm(qwen_read, hunyuan_read, token=None):
    """双通道理性互补（KB 兜底判定）。

    数据方向：
      · qwen 描述式：读到「数字：1.3、0.1」—— 可能漏掉 ± 这类连接符号
      · hunyuan OCR 式：读到整串 `1.3±0.1`
    判定：
      · 候选（hunyuan 整串）与契约 token 同一标注（token_consistent）
        且候选数字 ⊆ qwen 读到的数字（含连读前缀拆分）→ **可互补**（一方看漏、另一方补全）
      · 同一名义出现不同候选偏差 → **互斥**（打架，不能互补）
      · 其它 → 不够（NEED_MORE）

    返回 {"status": "CONFIRMED"|"CONFLICT"|"NEED_MORE", "token": str|None, "candidates": [...], "why": str}
    """
    h = normalize_dev_text(hunyuan_read or "")
    qn = _nums(qwen_read)
    hn = _nums(h)
    cands = _extract_candidates(h)

    # 互斥检测：同名义不同偏差（单侧候选被同名义完整候选覆盖时不算打架）
    bynom = {}
    for c in cands:
        sig = _cand_sig(c)
        if sig:
            bynom.setdefault(sig[0], []).append((c, sig))
    for nom, arr in bynom.items():
        comp = {sig for _, sig in arr if sig[2] is not None}
        single = {sig[1] for _, sig in arr if sig[2] is None}
        conflict = len(comp) > 1
        if not conflict and comp:
            # 单侧上偏差候选被同名义完整候选覆盖 → 不算打架
            conflict = any(u not in {c[1] for c in comp} for u in single)
        elif not conflict and single:
            conflict = len(single) > 1
        if conflict:
            return {"status": "CONFLICT", "token": None, "candidates": cands,
                    "why": "同一名义 %s 有 %d 组不同偏差 → 互斥" % (nom, len(comp) + len(single))}

    # 互补：候选数字 ⊆ qwen 数字，且与 token 同一标注
    for c in cands:
        if not _covered(c, qn, qwen_read or "", hn):
            continue
        if not token_consistent(token, c):
            continue
        return {"status": "CONFIRMED", "token": c, "candidates": cands,
                "why": "hunyuan `%s` 的数字 %s ⊆ qwen 数字 → 一方看漏符号、另一方补全（互补）"
                       % (c, sorted(_nums(c)))}
    why = "候选数字不在 qwen 数字集合内（可能看漏了数，或读错）"
    if cands and token and not any(token_consistent(token, c) for c in cands):
        why = "hunyuan 候选与契约 token 不是同一标注（疑似张冠李戴）：候选 %s" % cands[:3]
    elif not cands and h.strip():
        why = "hunyuan 文本里抽不出偏差候选"
    return {"status": "NEED_MORE", "token": None, "candidates": cands, "why": why}


_DATUM_FORBIDDEN = set("EIJMOPLRF")


def check_constraints(text):
    """汇总基础约束校验（C01/C03/C07/C10/C11/C13/C16…）。"""
    t = text or ""
    probs = []
    probs += check_tolerance_text(t)
    probs += check_prefix_value(t)
    # C10/C11：基准字母（基准 A、BⓂ、CⓂ）
    for m in re.finditer(r"基准[,，、\s]*([A-Za-z](?:[ⓂⓁ]?[、,，/\s]*[A-Za-z]?[ⓂⓁ]?)*)", t):
        letters = re.findall(r"[A-Za-z]", m.group(1))
        for L in letters:
            if (not L.isupper()) or (L in _DATUM_FORBIDDEN):
                probs.append({"rule": "C10_datum_letter_set", "token": L,
                              "msg": "基准字母 %r 不合规（须大写，且不用 E/I/J/M/O/P/L/R/F）" % L})
        if len(letters) != len(set(letters)):
            probs.append({"rule": "C11_datum_no_dup", "token": m.group(0)[:20],
                          "msg": "同一框内基准字母重复"})
    # C13：数量前缀 n- 的 n 须为正整数
    for m in re.finditer(r"(?:^|[\s;])(0(?:\.\d+)?)\s*-\s*\d", t):
        probs.append({"rule": "C13_count_prefix", "token": m.group(0),
                      "msg": "数量前缀 %s 不是正整数" % m.group(0)})
    return probs


# ---------------- 常识/合理性怀疑（2026-12-15 用户：先怀疑→再确证→确证不了记疑点）--------------
# 例：761_I0150 两家都读成 `182-5.7±0.2` → 182 处不合常识 → 怀疑「▽18 序号 + 2-」连读
#     → 同图左缘序号列有 18 → 记疑点，不给「已完成」，反馈上游
_RE_COUNT_PREFIX = re.compile(r"(?<![\d.])(\d{2,})\s*-\s*(\d+(?:\.\d+)?)")
# S5 序号粘连：hunyuan 把「1 650.6±0.4」分开读（1 是倒三角序号），qwen 照抄粘成「1650.6±0.4」
#   —— qwen 名义 = hunyuan 相邻两数拼接（无分隔粘连）→ 必须警觉（2026-12-15 用户 I0059 指出）
_NUM_SPLIT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])")


def sanity_suspects(text, ref_text=None):
    """常识/合理性怀疑（多维度「反常识」触发；2026-12-15 用户：先怀疑→从多方面比对→确证）。

    S1 数量前缀 n 过百（182 处…）→ 疑似序号连读
    S2 偏差 ≥ 名义（公差比尺寸还大）→ 反常识
    S3 同串两数相差 ≥ 8 倍（疑似错位/连读）
    S4 跨通道：逐字读数里出现「描述式读数数字 ×~10」的数 → 疑似连读（如 19.2 → 182）
    返回 [{"rule","token","msg"}]
    """
    t = text or ""
    out = []
    for m in _RE_COUNT_PREFIX.finditer(t):
        n = int(m.group(1))
        if n >= 100:
            out.append({"rule": "S1_count_implausible", "token": m.group(0),
                        "msg": "数量前缀 %d 超出常识（疑似「序号 %d + %s-」连读）"
                               % (n, n // 10 if n < 1000 else n, m.group(2))})
    # S2 偏差 ≥ 名义：1.3±2.0 / 5±5.7 这类
    for m in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)\s*±\s*(\d+(?:\.\d+)?)", t):
        if float(m.group(2)) >= float(m.group(1)) and float(m.group(1)) > 0:
            out.append({"rule": "S2_tol_ge_nominal", "token": m.group(0),
                        "msg": "偏差 %s ≥ 名义 %s（公差比尺寸大）反常识" % (m.group(2), m.group(1))})
    # S4 跨通道：逐字读数多出一个大数（≥50）而描述式没有 → 疑似连读（如 19.2 → 182）
    if ref_text:
        ref = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", ref_text)]
        refs = set(ref)
        for x in set(float(v) for v in re.findall(r"\d+(?:\.\d+)?", t) if float(v) >= 50):
            if x in refs:
                continue
            near = [r for r in ref if r > 0 and 5 <= x / r <= 20]
            if near:
                out.append({"rule": "S4_cross_channel_big", "token": "%g (vs %g)" % (x, near[0]),
                            "msg": "逐字读数多出大数 %g（描述式无，约 %g×%g）→ 疑似序号连读/拼接"
                                   % (x, round(x / near[0], 1), near[0])})
    # S5 序号粘连（跨通道形态学，2026-12-15 用户 I0059 指出）：
    #   hunyuan（OCR 式）把序号和尺寸**分开**读：`1 650.6±0.4`；qwen 照抄**粘**死：`1650.6±0.4`。
    #   → 逐字读数里出现「另一通道相邻两数（空白分隔）的直接拼接」→ 必须警觉。
    #   两通道给了不同答案本身就是警报；这里把它落成可执行断言，交给确证阶段比对。
    #   （hunyuan 里若也有粘连形态 → 是两家都连读，归 S1 管，这里不重复触发）
    if ref_text:
        for m in re.finditer(r"(?<![\d.])(\d{1,3})(\s+)(\d+(?:\.\d+)?)(?![\d.])", ref_text):
            a, b = m.group(1), m.group(3)
            if a == b:
                continue
            glued = a + b
            if re.search(r"(?<![\d.])" + re.escape(glued) + r"(?![\d.])", t) \
                    and not re.search(r"(?<![\d.])" + re.escape(glued) + r"(?![\d.])", ref_text):
                out.append({"rule": "S5_seq_glued", "token": glued, "seq": a, "value": b,
                            "msg": "逐字读数 %s 疑似把另一通道分开读的 `%s %s`（序号+数值）粘连了"
                                   % (glued, a, b)})
    # 去重（同 rule+token 只留一个）
    seen, uniq = set(), []
    for x in out:
        k = (x["rule"], x["token"])
        if k in seen:
            continue
        seen.add(k); uniq.append(x)
    return uniq


# ---------------- 确证（2026-12-15 用户：先怀疑→多方面比对→确证 / 证伪 / 确证不了记疑点）--------------
# 怀疑只表示「不合常识」，不能直接定罪，也不能直接放行 —— 必须再比对：
#   ① 跨通道分离：别的通道把连读的大数拆开读到（hunyuan `24 5 - 6.5` / `9 10-3.5`）
#   ② 图形符号：描述式读到 三角形/方框/带圈 内的数字 = 疑似序号（且不是"没有数字"）
#   ③ 同图条目（旁证）：同图其它条目有拆开后的标注（`5-6.5+0.3` / `10-3.5±0.1`）或该序号
#   ④ 公差表：读数落在「未注公差表」里 → S2 是跨行/跨单元格误拼（证伪）
# 结论三档：CONFIRMED_MERGE（确证序号连读，给出修正 fix）/ REFUTED_TABLE（证伪）/
#          UNRESOLVED（确证不了 → 记疑点，反馈上游 L5）
_TOL_TABLE_MARK = re.compile(
    r"STANDARD\s+TOLERANCE|TOLERANCE\s+LIMITS|UNLESS\s+OTHER(?:WISE)?\s+SPECIFIED", re.I)


def _snip(txt, needle, width=18):
    i = (txt or "").find(needle)
    if i < 0:
        return (txt or "")[:width * 2]
    return txt[max(0, i - width // 2): i + len(needle) + width].replace("\n", " / ")


def _split_count(digits):
    """把连读的大数（182/245/910）拆成 (序号 P, 数量 C) 候选；C 须 1..99 正整数。"""
    out = []
    for i in range(1, len(digits)):
        p, c = digits[:i], digits[i:]
        if not p or not c or p.startswith("0") or c.startswith("0"):
            continue
        if 1 <= int(c) <= 99 and 1 <= int(p) <= 999:
            out.append((p, c))
    return out


def _sym_has_number(text, p):
    """描述式里「三角形/方框/带圈…内有数字 P」→ 返回该行（排除「没有数字」句）。"""
    for seg in re.split(r"[\n；;。]", text or ""):
        if not re.search(r"三角形|方框|带圈|圆圈|圆框|椭圆|六边形", seg):
            continue
        if re.search(r"没有数字|无数字|内部没有|：没有|没有$", seg):
            continue
        if re.search(r"(?<!\d)%s(?!\d)" % re.escape(p), seg):
            return seg.strip()
    return None


def _confirm_s1(sus, readings, orig_token=None, same_drawing=None):
    """S1（数量前缀 ≥100）确证。返回 dict(sus, status, fix, evidence, side_evidence, note)。"""
    r = dict(sus)
    tok = sus.get("token") or ""
    m = re.match(r"(\d{3,})\s*-\s*", tok)
    if not m:
        r.update(status="UNRESOLVED", evidence=[], side_evidence=[], fix=None,
                 note="无法拆分数前缀")
        return r
    digits, rest = m.group(1), tok[m.end(1):]          # 245 | "-6.5"
    ev, side = [], []
    picked = None                                     # (p, c, fix_token)
    for p, c in _split_count(digits):
        fixed = c + rest                              # "5-6.5" / "10-3.5" / "2-5.7"
        cur = []
        # ① 跨通道分离（该通道自己若就是连读原文，不算分离）
        for ch, txt in (readings or {}).items():
            if not txt or tok in (txt or ""):
                continue
            if re.search(r"(?<!\d)%s\s+%s\s*-" % (re.escape(p), re.escape(c)), txt):
                cur.append("跨通道分离：%s 读到 `%s` 与 `%s-` 分开（`%s`）"
                           % (ch, p, c, _snip(txt, "%s %s" % (p, c))))
        # ② 图形符号内数字 = 疑似序号
        for ch, txt in (readings or {}).items():
            seg = _sym_has_number(txt, p)
            if seg:
                cur.append("图形符号：%s 读到 `%s`" % (ch, seg[:40]))
                break
        if cur and picked is None:
            picked = (p, c, fixed, list(dict.fromkeys(cur)))
    # ③ 同图条目 + 原记录（只作旁证，不单独定案）
    side = []
    if same_drawing:
        for p0, c0 in _split_count(digits):
            fixed0 = c0 + rest
            if len(fixed0) < 4:
                continue
            hits = []
            for it in same_drawing:
                t = (it.get("token") or "").replace(" ", "")
                if not t:
                    continue
                if fixed0 in t and t != fixed0:
                    hits.append("同图条目 %s 读到 `%s`（拆开后的标注：`%s`）" % (it.get("id"), t, fixed0))
                elif t == p0:
                    hits.append("同图条目 %s token=`%s`（序号 %s 有该号）" % (it.get("id"), t, p0))
            if any("拆开后的标注" in h for h in hits):
                side.extend(hits)
    if picked:
        p, c, fixed, cur = picked
        if orig_token and orig_token.replace(" ", "").startswith(fixed):
            side.append("原记录 token `%s` 与修正后 `%s` 一致" % (orig_token, fixed))
        side = list(dict.fromkeys(side))
        r.update(status="CONFIRMED_MERGE", fix={"from": tok, "to": fixed, "seq": p, "count": c},
                 evidence=list(dict.fromkeys(cur + side)), side_evidence=side,
                 note="确证：`%s` = 序号 %s + `%s`（连读）" % (tok, p, c + rest))
    else:
        side = list(dict.fromkeys(side))
        note = "确证不了：各通道均连读，图形符号未读到序号"
        r.update(status="UNRESOLVED", fix=None, evidence=[], side_evidence=side,
                 note=note + ("；旁证：" + "；".join(side[:2]) if side else ""))
    return r


def _confirm_s2(sus, readings, orig_token=None, same_drawing=None):
    """S2（公差 ≥ 名义）确证：先看是不是落在「未注公差表」里（跨行误拼 → 证伪）。"""
    r = dict(sus)
    ev = []
    for ch, txt in (readings or {}).items():
        if not txt:
            continue
        m = _TOL_TABLE_MARK.search(txt)
        if m:
            ev.append("公差表语境：%s 读到「%s」" % (ch, m.group(0)))
    hy = (readings or {}).get("hunyuan") or ""
    nums = re.findall(r"\d+(?:\.\d+)?", sus.get("token") or "")
    if hy and len(nums) >= 2:
        a, b = nums[0], nums[1]
        pa = [mm.start() for mm in re.finditer(r"±\s*%s(?!\d)" % re.escape(a), hy)]
        pb = [mm.start() for mm in re.finditer(r"±\s*%s(?!\d)" % re.escape(b), hy)]
        for ia in pa:
            for ib in pb:
                seg = hy[min(ia, ib):max(ia, ib)]
                if ("\n" in seg or "|" in seg) and abs(ia - ib) > 0:
                    ev.append("表格分格：hunyuan 里 `±%s` 与 `±%s` 隔着行/单元格" % (a, b))
                    break
            else:
                continue
            break
    cp = (readings or {}).get("copy") or ""
    if re.search(r"^\s*\d+\s*>\s*±", cp.strip()) or re.search(r"\d+\s*>\s*±", cp):
        ev.append("照抄式串含范围前缀（`%s`）" % _snip(cp, ">", 20))
    ev = list(dict.fromkeys(ev))
    if ev:
        r.update(status="REFUTED_TABLE", fix=None, evidence=ev, side_evidence=[],
                 note="证伪：S2 命中「未注公差表」跨行/跨单元格，不是同一尺寸的公差对")
    else:
        r.update(status="UNRESOLVED", fix=None, evidence=[], side_evidence=[],
                 note="确证不了：无法证明是表格跨行或真实尺寸公差")
    return r


def _confirm_s5(sus, readings, orig_token=None, same_drawing=None):
    """S5（序号粘连）确证：另一通道分开读 `1 650.6±0.4`，本通道照抄粘成 `1650.6±0.4`。

    证据（≥2 条独立证据才 CONFIRMED，否则记疑点——防「另一通道错拆真数值」误伤）：
      ① 跨通道分离（S5 触发形态的重述，留档）
      ② 图形符号内数字 = 序号（描述式「三角形内有数字 1」）
      ③ 描述式数字集合含 value、不含 glued（粘连只发生在照抄阶段）
      ④ 原记录 token = 序号本身，或其数字 ⊆ value（同一标注）——旁证
      ⑤ 同图条目 —— 旁证
    """
    r = dict(sus)
    glued = str(sus.get("token") or "")
    seq = str(sus.get("seq") or "")
    val = str(sus.get("value") or "")
    ev, side = [], []
    if not (glued and seq and val):
        r.update(status="UNRESOLVED", fix=None, evidence=[], side_evidence=[],
                 note="S5 字段不全")
        return r
    for ch, txt in (readings or {}).items():
        if not txt:
            continue
        if re.search(r"(?<![\d.])%s\s+%s(?![\d.])" % (re.escape(seq), re.escape(val)), txt):
            ev.append("跨通道分离：%s 读到 `%s %s`（序号与数值分开）" % (ch, seq, val))
    for ch, txt in (readings or {}).items():
        seg = _sym_has_number(txt, seq)
        if seg:
            ev.append("图形符号：%s 读到 `%s`（%s 是符号内序号）" % (ch, seg[:40], seq))
            break
    desc = (readings or {}).get("describe") or ""
    dn = set(re.findall(r"\d+(?:\.\d+)?", desc))
    if val in dn and glued not in dn:
        ev.append("描述式数字 %s 含 `%s` 不含 `%s` → 粘连只发生在照抄阶段" % (sorted(dn)[:6], val, glued))
    if orig_token:
        ot = str(orig_token).replace(" ", "")
        tn = set(re.findall(r"\d+(?:\.\d+)?", ot))
        vn = set(re.findall(r"\d+(?:\.\d+)?", val))
        if ot == seq:
            side.append("原记录 token `%s` 即该序号" % ot)
        elif tn and tn <= vn:
            side.append("原记录 token `%s` 的数字 ⊆ `%s`（同一标注）" % (ot, val))
    if same_drawing:
        for it in same_drawing:
            t = (it.get("token") or "").replace(" ", "")
            if not t:
                continue
            if t == seq:
                side.append("同图条目 %s token=`%s`（序号 %s 有该号）" % (it.get("id"), t, seq))
            elif val in t:
                side.append("同图条目 %s token=`%s` 含 `%s`" % (it.get("id"), t, val))
    if len(ev) >= 2:
        r.update(status="CONFIRMED_MERGE", fix={"from": glued, "to": val, "seq": seq},
                 evidence=ev, side_evidence=side,
                 note="确证：`%s` = 序号 %s + `%s`（照抄粘连；另一通道分开读）" % (glued, seq, val))
    else:
        r.update(status="UNRESOLVED", fix=None, evidence=ev, side_evidence=side,
                 note="确证不了：仅有跨通道形态相似，无符号/描述式/token 独立旁证 → 记疑点")
    return r


def confirm_suspects(suspects, readings, orig_token=None, same_drawing=None):
    """对 sanity_suspects 的每条怀疑做「确证」（多方面比对）。

    readings: {"describe":…, "copy":…, "rot":…, "hunyuan":…}
    same_drawing: [{"id","token","status"}, …]（同图其它条目，旁证）
    返回新列表，每条带 status = CONFIRMED_MERGE | REFUTED_TABLE | UNRESOLVED。
    """
    out = []
    for s in suspects or []:
        if s.get("rule", "").startswith("S1"):
            out.append(_confirm_s1(s, readings, orig_token, same_drawing))
        elif s.get("rule", "").startswith("S2"):
            out.append(_confirm_s2(s, readings, orig_token, same_drawing))
        elif s.get("rule", "").startswith("S5"):
            out.append(_confirm_s5(s, readings, orig_token, same_drawing))
        else:
            x = dict(s); x.update(status="UNRESOLVED", fix=None, evidence=[],
                                  side_evidence=[], note="无确证规则")
            out.append(x)
    return out


def frame_confirm(token, readings):
    """形位框确认：某通道读到的「数值 + 基准字母串」与契约 token 一致 → 确认是形位框。

    适用：token 是形位公差框的值/基准（如 `Ø0.4`、`0.2M AM`），VLM 读出来是
    `⊕ ∅0.4 A BⓂ CⓂ` / `⊕ 0.2Ⓜ AⓂ`。判据（三样都对上才认）：
      · 框值 == token 的数字（`Ø0.4` ↔ 0.4）
      · token 里的基准字母 ⊆ 框里读到的基准字母
      · token 带材料条件 M/L 时，框里确有该材料条件（公差值或基准上的 Ⓜ）
    返回 {"src","value","mods","datums","raw"} 或 None。
    """
    from kb.semantic import parse_frame_loose
    t = _norm_sym(token)
    tn = _nums(t)
    if not tn:
        return None
    tletters = re.findall(r"[A-Z]", t)
    tdat = {x for x in tletters if x not in ("M", "L")}
    tmods = {x for x in tletters if x in ("M", "L")}
    for src, txt in (readings or {}).items():
        if not txt:
            continue
        try:
            fr = parse_frame_loose(txt)
        except Exception:
            fr = None
        if not fr:
            continue
        try:
            if float(fr.get("value")) not in {float(x) for x in tn}:
                continue
        except Exception:
            continue
        dletters = {d.get("letter") for d in fr.get("datums") or []}
        fmods = {d.get("mod") for d in fr.get("datums") or [] if d.get("mod")}
        if not tdat <= dletters:
            continue
        if tmods and not (tmods & fmods):
            continue
        return {"src": src, "value": fr.get("value"), "mods": sorted(fmods),
                "datums": [(d.get("letter"), d.get("mod")) for d in fr.get("datums") or []],
                "raw": (fr.get("raw") or "").replace("\n", " ")[:80]}
    return None


def analyze(qwen_read, hunyuan_read):
    """汇总：偏差写法问题 + 互补判定。"""
    probs = check_tolerance_text(hunyuan_read) + check_tolerance_text(qwen_read)
    cc = cross_confirm(qwen_read, hunyuan_read)
    return {"cross": cc, "problems": probs}
