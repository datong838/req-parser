# -*- coding: utf-8 -*-
"""tol_conform.py — 尺寸公差与「公差带表」的合规自检（读数 → 判断的第一步）。

为什么要做（2026-12-03）
------------------------
契约里已经有两样东西：`570.9±0.3` 这样的**读数**，和 `>300~600 → ±0.4` 这样的**档位表**。
但没人把它们对起来。图纸上"尺寸落哪一档、该档允差是多少"是**可机检的**，
这是从"读到了"走到"这数对不对"的第一步。

判据（确定性，无模型）
----------------------
1. 判**对称公差**（`mode == "sym"`）与**双值不对称公差**（`mode == "asym"`，如 `+0.4/0`）：
   - 对称：读数允差 vs 该档允差集合（原判据不变）；
   - 不对称：上/下偏差**分别**比档（`|upper|`、`|lower|` 各自与最松那列比），
     任一侧松于标准就 `suspect` 并点名是哪一侧。不能拿"两侧平均"糊过去——
     `+0.4/0` 上限松、下限紧，平均下来没事，错的正是单边。
2. 单侧公差（`mode == "one"`，图上只读到 `+0.15`）下偏差缺失：**不猜、不判**，
   只记 `recorded_kinds.one_sided`；角度/形位（`45°±30′`、`⌖0.05`）同理只记
   `angle`/`form`——档位表是线性尺寸的默认公差，不是量角度/形位的尺。
3. 名义值落在哪一档 → 该档各列的允差集合；
4. 公差表是**未注公差的默认值**：图上显式标了 ±，就是"这次按我标的来"。
   所以 **等于某列** → `exact`；**严于最松那列** → `tighter`（正常，不算错）；
5. 只有 **松于最松那列**（比标准还松）才 `suspect`——那要么公差读错、要么图本身有问题；
6. 名义值超出所有档位 → `out_of_range`（只记录，不判错：表可能只覆盖常用段）。

> 首版把"不等于任何一列"一律判可疑，Blanc 页1 出了 21/29 可疑——全是**偏紧**的正常标注。
> 公差判读的方向性（紧=安全、松=危险）是这层的核心语义，不能只看"相等与否"。

纪律：本模块**只产生提示**，不改读数值、不改采信结论。提示进 `review_required` 由调用方决定。
"""
import re

import range_table

# 角度/形位只在**尺寸公差项**上记录，不进判定；技术要求里的"硬度≥12°"不是角度公差。
_TOL_DOMAINS = ("dimension", "tolerance")
# 形位符号：单一数据源=国标知识库（2026-12-14 起）。
# 原来这里硬编码 `⊥∥◎⌖▱⌒∠⊚⊕`，和 container_sym 的另一份**不一致**
# （这份有 ⊚ 没 ⏥○，那份有 ⏥□○ 没 ⊚）。知识库是 GB/T 1182 表1 的登记处。
_FORM_CHARS_FALLBACK = "⊥∥◎⌖▱⌒∠⊚⊕"


def _load_form_chars():
    chars = set(_FORM_CHARS_FALLBACK)
    try:
        from kb import get_kb
        from kb.semantic import _frame_symbols
        s = _frame_symbols(get_kb())
        if s:
            chars |= set(s)
    except Exception:
        pass
    return "".join(sorted(chars))


_FORM_CHARS = _load_form_chars()


def pick_table(range_tables, min_entries=3):
    """选一张可信的档位表：档数最多、且 ≥min_entries。

    同一张表常被两个区各读一遍（一份完整、一份被切断），拿档数多的那份；
    档数太少（1~2 档）的表不是"标准公差带"，拿它去判合规只会误报。
    """
    best, best_n = None, 0
    for rt in range_tables or []:
        n = int(rt.get("n") or len(rt.get("entries") or []))
        if n >= min_entries and n > best_n:
            best, best_n = rt, n
    return best


def pair_tolerances(items, max_gap_k=3.0):
    """把"单独的 ±0.2"配回它左边那个尺寸（图纸里公差常被切成独立 token）。

    实测 Blanc 页1：`310.2` 的 bbox 是 [1166,303,1298,346]，`±0.2` 是 [1315,309,1403,340]
    —— 同一行、紧贴右侧（间隙 17px），却没有 `sym` 形态可检，因为公差根本不在同一个 token 里。

    配对规则（严格，宁可少配）：
      · 同页；竖直重叠 ≥ 较矮那个箱高的 50%；
      · 公差在尺寸**右侧**，间隙 0 ≤ gap ≤ 3×尺寸字高；
      · 一对一，取间隙最小者。
    """
    out = []
    used = set()
    # 形位公差框（`⊕0.8` / `⌖0.05`）的数值**不是线性尺寸公差**：它左边紧邻的
    # ⊕/⌖/⊥… 就是证据。实测 M50 p1：`±0.8` 左侧 14px 处是 `⊕`，被配给了左边
    # 80px 的尺寸 `6`，判出一条假 suspect（`6` 落在 6~15 档、该档最松 ±0.5）。
    form_boxes = []
    for it in (items or []):
        b = it.get("bbox") or [0, 0, 0, 0]
        if list(b[:4]) == [0, 0, 0, 0]:
            continue
        if any(ch in _FORM_CHARS for ch in (it.get("token") or "")):
            form_boxes.append(b)

    def _is_form_tol(tb):
        h = max(1.0, tb[3] - tb[1])
        for fb in form_boxes:
            gap = tb[0] - fb[2]
            if not (-2 * h <= gap <= 2 * h):
                continue
            ov = min(tb[3], fb[3]) - max(tb[1], fb[1])
            if ov > 0.5 * min(h, max(1.0, fb[3] - fb[1])):
                return True
        return False

    tols = [i for i in (items or []) if i.get("domain") == "tolerance"]
    dims = [i for i in (items or [])
            if (i.get("dimension") or {}).get("mode") == "plain"
            and (i.get("dimension") or {}).get("nominal") not in (None, "")]
    for t in tols:
        tb = t.get("bbox") or [0, 0, 0, 0]
        if list(tb[:4]) == [0, 0, 0, 0]:
            continue
        if _is_form_tol(tb):
            continue                    # 形位公差的数值，不配给尺寸
        best, best_gap = None, None
        for d in dims:
            if d.get("id") in used or d.get("page") != t.get("page"):
                continue
            db = d.get("bbox") or [0, 0, 0, 0]
            if db == [0.0, 0.0, 0.0, 0.0]:
                continue
            h_t, h_d = tb[3] - tb[1], db[3] - db[1]
            ov = min(tb[3], db[3]) - max(tb[1], db[1])
            if h_t <= 0 or h_d <= 0 or ov / min(h_t, h_d) < 0.5:
                continue
            gap = tb[0] - db[2]
            if gap < -h_d or gap > max_gap_k * h_d:
                continue
            if best_gap is None or gap < best_gap:
                best, best_gap = d, gap
        if best is None:
            continue
        used.add(best.get("id"))
        out.append({"dim": best, "tol_token": t.get("token"), "gap": round(best_gap, 1),
                    "tol": _tol_value(t.get("token"))})
    return [p for p in out if p["tol"] is not None]


def _tol_value(text):
    """`±0.2` → 0.2；`+0.2/-0.2` → 0.2；不是对称公差返回 None。"""
    t = (text or "").replace(" ", "")
    m = re.match(r"^[±]\s*(\d+(?:\.\d+)?)$", t)
    if m:
        return float(m.group(1))
    m = re.match(r"^\+(\d+(?:\.\d+)?)[/-]-(\d+(?:\.\d+)?)$", t)
    if m and abs(float(m.group(1)) - float(m.group(2))) < 1e-9:
        return float(m.group(1))
    return None


def _sym_tol(dim):
    """对称公差 → float（`+0.3`/`-0.3` 取绝对值）；不可用时返回 None。"""
    if not dim or dim.get("mode") != "sym":
        return None
    up, low = dim.get("upper"), dim.get("lower")
    try:
        u = abs(float(str(up).lstrip("+")))
        if low is not None:
            l = abs(float(str(low)))
            if abs(u - l) > 1e-9:      # 上下不等就不是对称，别硬算
                return None
        return u
    except (TypeError, ValueError):
        return None


def _num(value):
    """`"+0.4"` / `"-0.2"` / `"0"` → 偏差绝对值；不可解析返回 None。"""
    try:
        return abs(float(str(value).replace(" ", "").lstrip("+")))
    except (TypeError, ValueError):
        return None


def _asym_bounds(dim):
    """双值不对称公差 → (|upper|, |lower|)；任一偏差缺失返回 None（不补、不猜）。"""
    if not dim or dim.get("mode") != "asym":
        return None
    if dim.get("upper") is None or dim.get("lower") is None:
        return None
    up, low = _num(dim.get("upper")), _num(dim.get("lower"))
    if up is None or low is None:
        return None
    return up, low


def _record_only(it, dim):
    """角度/形位只记录、不进判定 → 种类字符串；不属于这两类返回 None。

    只在 `dimension`/`tolerance` 域的项上识别：技术要求里的"韦伯硬度≥12°"
    是文字条款，不是角度公差，记进来只会让计数变成噪声。
    """
    if (it.get("domain") not in _TOL_DOMAINS):
        return None
    token = it.get("token") or ""
    if "°" in token:
        return "angle"
    if any(ch in token for ch in _FORM_CHARS):
        return "form"
    return None


def check(items, range_tables, min_entries=3, pair=True):
    """items × 档位表 → 合规计数与可疑清单。

    返回 {checked, exact, tighter, suspect, out_of_range, asym,
          recorded, recorded_kinds, suspects, table[, reason]}。

    不变量（`foundation_check` 公差自检块与单测都钉住）：
      `checked == exact + tighter + suspect + out_of_range`；
      `recorded == sum(recorded_kinds.values())`；`asym <= checked`。

    `pair=True` 时把"独立的 ±0.2"配回左侧尺寸（图纸常见形态），
    否则只有 token 自带 `±` 的尺寸会被检——实测那样只能捡到 4/100。
    """
    recorded = {}
    cands = []

    def _record(kind):
        recorded[kind] = recorded.get(kind, 0) + 1

    for it in items or []:
        dim = it.get("dimension") or {}
        kind = _record_only(it, dim)
        if kind:
            _record(kind)
            continue
        mode = dim.get("mode")
        nom = dim.get("nominal")
        if mode == "one":
            # 图上只读到上偏差，下偏差缺失：不猜下偏差，也就不判合规
            _record("one_sided")
            continue
        if mode in ("sym", "asym") and nom not in (None, ""):
            if mode == "sym":
                tol = _sym_tol(dim)
                if tol is not None:
                    cands.append((it, nom, "sym", tol, None))
            else:
                bounds = _asym_bounds(dim)
                if bounds is not None:
                    cands.append((it, nom, "asym", bounds, None))
        # plain / range / none 不是公差标注，既不判也不记
    if pair:
        for p in pair_tolerances(items):
            d = p["dim"]
            cands.append((d, (d.get("dimension") or {}).get("nominal"), "sym",
                          p["tol"], "paired:%s" % p["tol_token"]))

    tab = pick_table(range_tables, min_entries)
    out = {"checked": 0, "exact": 0, "tighter": 0, "suspect": 0, "out_of_range": 0,
           "asym": 0, "recorded": sum(recorded.values()),
           "recorded_kinds": recorded, "suspects": [],
           "table": (tab or {}).get("zones")}
    if not tab:
        out["reason"] = "无可用档位表（≥%d 档）" % min_entries
        return out

    # 只有 1 列的表：**能判"更紧"，不能判"更松"**。
    # 标准公差表是多档精度的（同一区间几列不同允差）。只读到 1 列时，
    # 那个值可能是最紧列（H67A 只读到 `>0~6 ±0.08`，于是 `5.2±0.1` 被误判"比标准松"，
    # 而它其实落在真实表第二列 ±0.14 之内）；也可能是最松列（单测里 `±0.4` 一列，
    # `±0.2` 确实更紧）。所以：更紧 = 安全，照判；更松 = 无法区分误读还是真松，
    # 只记录不判错（记 `above_thin_col`）。
    ncols = max((len(e.get("tolerances") or []) for e in tab["entries"]), default=0)
    thin = ncols < 2
    if thin:
        out["table_thin"] = ncols
        out["reason"] = ("档位表只有 %d 列：只判『更紧』，『更松』只记录"
                         "（单列无法区分它是标准的最紧列还是最松列）" % ncols)

    def _allowed(entry):
        cols = tab.get("columns") or []
        return [{"col": cols[i] if i < len(cols) else "col%d" % (i + 1),
                 "raw": t["raw"]} for i, t in enumerate(entry["tolerances"])]

    for it, nom, kind, val, src in cands:
        try:
            nominal = float(str(nom).lstrip("φΦØø∅"))
        except (TypeError, ValueError):
            continue
        out["checked"] += 1
        entry = range_table.lookup(tab["entries"], nominal)
        if entry is None:
            out["out_of_range"] += 1
            # 2026-12-09：只记计数没法排查（"3 条 out_of_range" 看不出是哪三条、超哪张表）。
            # 明细只增不改判定：哪条 token、什么名义值、表覆盖到哪。
            _rngs = [(e.get("lo"), e.get("hi")) for e in (tab.get("entries") or [])]
            out.setdefault("out_of_range_detail", []).append({
                "id": it.get("id"), "token": it.get("token"), "nominal": nominal,
                "table_zones": tab.get("zones"),
                "table_span": [min((r[0] for r in _rngs if r[0] is not None), default=None),
                               max((r[1] for r in _rngs if r[1] is not None), default=None)],
                "note": "名义值 %g 不在表覆盖范围 %s" % (
                    nominal, (tab.get("zones") or ["?"])[0]),
            })
            continue
        # 表里可能有无法解析的格：`+0-0.6`（不对称，parse_tol 只认 ±N）、
        # 或整项为 None。直接 max() 会抛 TypeError（实测 3 G68 / 6 H66A二排，3/99 格）。
        # 处理：跳过无值项并**如实计数**，不让它静默消失，也不替它编一个值。
        allowed = [t["value"] for t in (entry.get("tolerances") or [])
                   if isinstance(t, dict) and t.get("value") is not None]
        if not allowed:
            recorded["unparsed_cell"] = recorded.get("unparsed_cell", 0) + 1
            continue
        loosest = max(allowed)

        if kind == "sym":
            tol = val
            if any(abs(tol - v) < 1e-9 for v in allowed):
                out["exact"] += 1
                continue
            if tol < loosest:
                out["tighter"] += 1    # 显式标了更紧的公差：合法
                continue
            if thin:
                # 薄表（1 列）：更松的只记录，不判可疑（见上方注释）
                recorded["above_thin_col"] = recorded.get("above_thin_col", 0) + 1
                continue
            out["suspect"] += 1
            out["suspects"].append({
                "id": it.get("id"), "token": it.get("token"), "nominal": nominal,
                "bbox": it.get("bbox"),
                "tol": tol, "range": entry["range"], "tol_src": src,
                "allowed": _allowed(entry),
                "note": "%g 落在 %s 档，该档最松 ±%g，读数却是 ±%g（比标准松）"
                        % (nominal, entry["range"], loosest, tol),
            })
            continue

        # 不对称：上、下偏差分别比档；只有两侧都严于等于该档最松值才算通过
        up, low = val
        out["asym"] += 1
        if (any(abs(up - v) < 1e-9 for v in allowed)
                and any(abs(low - v) < 1e-9 for v in allowed)):
            out["exact"] += 1
            continue
        loose = [side for side, dev in (("upper", up), ("lower", low))
                 if dev > loosest]
        if not loose:
            out["tighter"] += 1
            continue
        out["suspect"] += 1
        side_txt = "、".join("上偏差 +%g" % up if s == "upper" else "下偏差 -%g" % low
                            for s in loose)
        out["suspects"].append({
            "id": it.get("id"), "token": it.get("token"), "nominal": nominal,
            "bbox": it.get("bbox"),
            "tol": up, "tol_lower": low, "sides": loose,
            "range": entry["range"], "tol_src": src,
            "allowed": _allowed(entry),
            "note": "%g 落在 %s 档，该档最松 ±%g，%s 比标准松"
                    % (nominal, entry["range"], loosest, side_txt),
        })
    # 薄表的"更松只记录"是在循环里累加的，回填到 out 上保持不变量
    # recorded == sum(recorded_kinds.values())
    out["recorded_kinds"] = recorded
    out["recorded"] = sum(recorded.values())
    return out
