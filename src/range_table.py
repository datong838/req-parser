# -*- coding: utf-8 -*-
"""range_table.py — 「区间表」（公差带 / RANGE 表）识别与还原。

为什么单独一层（2026-12-03 实测）
----------------------------------
工程图标题栏旁边几乎必有一张 `RANGE → TOLERANCE` 表：

    RANGE      TOLERANCE(mm)
               √      A      B
    >0~6      ±0.08  ±0.08  ±0.14
    6~30      ±0.1   ±0.2   ...

它是**尺寸判读的依据**（`570.9±0.3` 是否合规要看 570.9 落在哪一档），但契约里它只是一堆
散 token。Blanc 页1 的这张表被 OTSL 切成两块（`bottom#1` 只有 `>0~6` 一行、`bottom#2` 从
`6~30` 起），还在 `title` 区被横着读了一遍（`6 / 30 / ~120 / 0~300`）。

本模块**只做几何还原，不做公差裁决**：
  - 认「区间格 + 允差格」的行/列关系；
  - 输出结构化条目（区间上下界、是否开区间、各列允差）；
  - 认不出就 `ok=False` 并给原因，**绝不猜档位**。

纪律：数值一律保留原文本 + 解析值两份；区间开闭（`>0~6` 的 `>`）必须显式记录，
否则 `0` 会被当成闭区间端点，与图纸语义差一档。
"""
import re

_RANGE = re.compile(r"^\s*([>≥<＜]?)\s*(\d+(?:\.\d+)?)\s*[~～\-–]\s*([>≥<＜]?)\s*(\d+(?:\.\d+)?)\s*$")
_TOL = re.compile(r"^\s*([±+\-]?)\s*(\d+(?:\.\d+)?)\s*$")


def parse_range(text):
    """`>0~6` → {lo:0, hi:6, lo_open:True, hi_open:False, raw}；不是区间返回 None。"""
    m = _RANGE.match(text or "")
    if not m:
        return None
    lo, hi = float(m.group(2)), float(m.group(4))
    if hi <= lo:
        return None
    return {"raw": (text or "").strip(),
            "lo": lo, "hi": hi,
            "lo_open": m.group(1) in (">", "≥"),
            "hi_open": m.group(3) in ("<", "＜")}


_RE_HALF = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([><])\s*$")


def parse_half(text):
    """单边区间：`10>` → 上界 10；`120<` → 下界 120。**open 一律留 None**。

    2026-12-10 轮次 7 实测：G68 未注公差表的首末档就是 `10>`(y2112) / `120<`(y2313)，
    `parse_range` 都认不出，导致表只有 4 档、首末两档的公差行配不上。

    为什么 open 不预设：符号本身只说明"边界是 N"，含不含 N 要靠**档位连续性**推——
      后接 `11~30`（lo=11=N+1）→ 含 N（open=False）
      后接 `10~30`（lo=10=N）  → 不含 N（open=True）
    预设默认值 = 猜，会与实际档位重叠或留缝。推不出来就保持 None。
    """
    m = _RE_HALF.match(text or "")
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    op = m.group(2)
    return {"raw": (text or "").strip(),
            "half": "upper" if op == ">" else "lower",
            "bound": v, "open": None}


def parse_tol(text):
    """`±0.08` → {sign:"±", value:0.08, raw}；不像允差返回 None。

    允许无符号小数（表格里 `0.2` 就是 ±0.2 的简写），但**数值必须小**（<5）——
    否则 `300` 这种尺寸会被当成允差（实测公差表右侧常与标题栏粘连）。
    """
    m = _TOL.match(text or "")
    if not m:
        return None
    v = float(m.group(2))
    if m.group(1) == "" and v >= 5:
        return None
    if v >= 20:
        return None
    return {"sign": m.group(1) or "", "value": v, "raw": (text or "").strip()}


def _pair_sequence(texts, min_rows=3, tol_max=6):
    """有序 token 流 → 档位表（不依赖 OTSL 二维格）。

    为什么需要：L3 的区间与允差**都读到了**，但没被识别成表格（L97/M50/G68/H67A
    四份契约里 `tol_conform` 都报"无可用档位表"），因为 `parse()` 只吃 OTSL 的
    二维 grid，而这张表常被切成 `bottom#1`/`bottom#2` 两块、或被 OTSL 当纯文本输出。

    依据（L97 p1 实测 L3 输出顺序）：每个区间后紧跟同行的允差，
    档与档之间只夹着签名行（`Material:...`、`Drawn By:...`）：

        48 RANGE / 49 A / 50 √ / 52 5> / 53 ±0.05 / 54 ±0.1
        56 6~15  / 57 ±0.07 / 58 ±0.2  / 59 ±0.5
        62 16~60 / 63 ±0.1  / 64 ±0.3  / 65 ±0.7
        ...

    所以配对规则是"区间开新档、后续允差归入当前档、其它 token 跳过"，
    再用"允差个数取众数"过滤掉把尺寸公差混进来的档。
    """
    entries = []
    cur = None
    for s in texts:
        rng = parse_range(s)
        if rng:
            cur = {"range": rng["raw"], "lo": rng["lo"], "hi": rng["hi"],
                   "lo_open": rng["lo_open"], "hi_open": rng["hi_open"],
                   "tolerances": []}
            entries.append(cur)
            continue
        # 单边档：`5>`（首档 <=5）/ `1000>`（末档 >=1000）。
        # 2026-12-14 修：parse_half 早就写了（12-10 轮次7 为 G68 加的），这里却只调
        # parse_range，导致 `5>` 不成档 -> lo/hi 全 None -> lookup 匹配不到 <=5 的尺寸
        # -> M50 的 5 条小尺寸（2.4/3.5/5.2/5.5）全被记成 out_of_range。
        # 首档上界含 N（下一档从 N+1 起），末档下界含 N，故 open 取 False。
        half = parse_half(s)
        if half:
            if half["half"] == "upper":
                lo, hi, lo_open, hi_open = 0.0, half["bound"], True, False
            else:
                lo, hi, lo_open, hi_open = half["bound"], 1e9, False, True
            cur = {"range": half["raw"], "lo": lo, "hi": hi,
                   "lo_open": lo_open, "hi_open": hi_open, "tolerances": []}
            entries.append(cur)
            continue
        tol = parse_tol(s)
        if tol and cur is not None and 0 < tol["value"] <= tol_max:
            # 无符号**整数**不是允差：公差表里 `0.2` 是 ±0.2 的简写，但 `1`/`2`/`0`
            # 是序号/数量/特性符号（实测 H67A 的 `1` 混进 `>30~120` 档、
            # M50 的 `0`/`1`/`2` 混成第 4 列，直接把档数判成不足 3 档）。
            if tol["sign"] == "" and "." not in tol["raw"]:
                continue
            cur["tolerances"].append({"raw": tol["raw"], "sign": tol["sign"] or "±",
                                      "value": tol["value"]})
    # 允差列数取众数：不同档的列数应一致，不一致的档说明配错了（混进尺寸公差）
    if not entries:
        return {"ok": False, "reason": "序列里没有区间 token", "entries": [], "hits": 0}
    counts = {}
    for e in entries:
        counts[len(e["tolerances"])] = counts.get(len(e["tolerances"]), 0) + 1
    mode = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
    kept = [e for e in entries if len(e["tolerances"]) == mode and mode >= 1]
    if len(kept) < min_rows:
        return {"ok": False, "reason": "配出 %d 档（允差列数众数 %d），不足 %d"
                % (len(kept), mode, min_rows),
                "entries": kept, "hits": len(kept)}
    kept.sort(key=lambda e: e["lo"])
    return {"ok": True, "orientation": "token_sequence", "entries": kept,
            "columns": ["col%d" % (i + 1) for i in range(mode)],
            "hits": len(kept), "reason": "%d 档（按 token 顺序配对）" % len(kept)}


def parse_from_tokens(tokens, min_rows=3):
    """按 L3 的区（zone）分组做顺序配对，取档数最多的一组。

    必须按区分组：同一页里 `notes` 区的技术要求也含 `±0.1` 这类数值，
    跨区拼会把技术要求里的数字配进公差表。
    """
    groups = {}
    for t in tokens or []:
        zone = ((t.get("region") or {}).get("zone") or "?")
        base = zone.split("#")[0]
        s = (t.get("text") or "").strip()
        if s:
            groups.setdefault(base, []).append(s)
    best = None
    for base, texts in groups.items():
        r = _pair_sequence(texts, min_rows=min_rows)
        if not r.get("ok"):
            continue
        r["zone"] = base
        if best is None or r["hits"] > best["hits"]:
            best = r
    if best is None:
        return {"ok": False, "reason": "任何区都没配出 ≥%d 档" % min_rows,
                "entries": [], "hits": 0}
    return best


def _rows_of(grid):
    return [[(c or "").strip() for c in row] for row in (grid or [])]


def parse(grid, min_rows=2):
    """grid → {ok, orientation, entries, columns, hits, reason}。

    rows 朝向：每行第 0 格是区间、后面若干格是允差（Blanc `bottom#2`）；
    cols 朝向：每列第 0 格是区间、下面若干格是允差（表被转置时）。
    两种都试，取命中多的一种；命中 < min_rows 判 `ok=False`。
    """
    rows = _rows_of(grid)
    if len(rows) < 2:
        return {"ok": False, "reason": "行数不足", "entries": [], "columns": []}

    # ---- rows 朝向 ----
    r_hits = []
    for i, row in enumerate(rows):
        if len(row) < 2:
            continue
        rng = parse_range(row[0])
        tols = [parse_tol(c) for c in row[1:]]
        tols = [t for t in tols if t]
        if rng and tols:
            r_hits.append((i, rng, tols))

    # ---- cols 朝向（转置）----
    n_cols = max(len(r) for r in rows)
    c_hits = []
    for j in range(n_cols):
        col = [r[j] if j < len(r) else "" for r in rows]
        rng = parse_range(col[0])
        tols = [t for t in (parse_tol(c) for c in col[1:]) if t]
        if rng and tols:
            c_hits.append((j, rng, tols))

    if len(r_hits) < min_rows and len(c_hits) < min_rows:
        return {"ok": False, "entries": [], "columns": [],
                "reason": "区间行 %d / 区间列 %d，均不足 %d" % (len(r_hits), len(c_hits), min_rows),
                "hits": len(r_hits) + len(c_hits)}

    if len(r_hits) >= len(c_hits):
        entries = [{"range": rng["raw"], "lo": rng["lo"], "hi": rng["hi"],
                    "lo_open": rng["lo_open"], "hi_open": rng["hi_open"],
                    "tolerances": [{"raw": t["raw"], "sign": t["sign"], "value": t["value"]}
                                   for t in tols]}
                   for _, rng, tols in r_hits]
        return {"ok": True, "orientation": "rows", "entries": entries,
                "columns": ["col%d" % (k + 1) for k in range(max(len(e["tolerances"]) for e in entries))],
                "hits": len(r_hits), "reason": "%d 个区间行" % len(r_hits)}

    entries = [{"range": rng["raw"], "lo": rng["lo"], "hi": rng["hi"],
                "lo_open": rng["lo_open"], "hi_open": rng["hi_open"],
                "tolerances": [{"raw": t["raw"], "sign": t["sign"], "value": t["value"]}
                               for t in tols]}
               for _, rng, tols in c_hits]
    return {"ok": True, "orientation": "cols", "entries": entries,
            "columns": ["col%d" % (k + 1) for k in range(max(len(e["tolerances"]) for e in entries))],
            "hits": len(c_hits), "reason": "%d 个区间列（表被转置）" % len(c_hits)}


def lookup(entries, value):
    """按数值查落在哪一档（只用于自检/展示，不做合规裁决）。区间优先闭、开区间不含端点。

    **单边档（lo/hi 为 None）不参与自动匹配** —— 单边档的开闭是靠相邻档连续性推的，
    推不出来时 open=None，拿它匹配等于替图纸做决定。单边档只在 `entries` 里展示。
    """
    for e in entries or []:
        lo, hi = e.get("lo"), e.get("hi")
        if lo is None or hi is None:
            continue
        lo_ok = (value > lo) if e.get("lo_open") else (value >= lo)
        hi_ok = (value < hi) if e.get("hi_open") else (value <= hi)
        if lo_ok and hi_ok:
            return e
    return None


# ================================================================ 几何配对
# 2026-12-10 轮次 6：G68 L-1 那张未注公差表没被 OTSL 切出来，`parse_from_tokens`
# 按「L3 区 + 文本顺序」配对失效，4 条 range 认出来了、9 条公差值全散成 C027 孤立残片。
# 实测该表几何极规整（RANGE/general/hole/axis 四列，6 行 y 对齐），
# 所以补一条**按 bbox 行列**的配对路径 —— 用几何事实，不猜。

_RE_TOL_PAIR = re.compile(r"^\s*([+\-]?\d*\.?\d+)\s*([+\-]\d*\.?\d+)\s*$")


def _tol_any(text):
    """比 parse_tol 宽一档：额外认 `+0-0.5` 这种上下偏差粘连（不对称公差常见写法）。

    粘连形式**只保留 raw**、`value=None` —— 两端偏差谁上谁下不在此处裁决，
    免得下游把它当对称公差用。
    """
    t = parse_tol(text)
    if t:
        # 裸整数不是公差（2026-12-10 轮次 10 全批实测）：M50/761 的 x≈1870 列是
        # `0`/`1`/`2`（另一张表的序号），parse_tol 的「无符号且 <5 就算公差」会收进来，
        # 让 columns 多一个无名列。公差必须能表明是公差：带 ±/+/- 或带小数点。
        if t.get("sign") == "" and "." not in str(t.get("raw") or ""):
            return None
        return t
    m = _RE_TOL_PAIR.match(text or "")
    if m:
        try:
            a, b = float(m.group(1)), float(m.group(2))
        except ValueError:
            return None
        if abs(a) < 20 and abs(b) < 20:
            return {"sign": "+/-", "value": None, "raw": (text or "").strip()}
    return None


def _median(vs):
    s = sorted(vs)
    n = len(s)
    if not n:
        return 0.0
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _derive_half_open(entries):
    """按**档位连续性**给单边档填开闭（原地）。推不出就保持 None，并**不写 derived 标记**。

    依据（G68 实测，2026-12-10 轮次 7）：
      `10>`(upper 10) 后接 `11~30`(lo=11=N+1) → 含 10，open=False
      `120<`(lower 120) 前接 `81~120`(hi=120=N) → 不含 120，open=True
    这是相邻档不重叠/不留缝推出来的，不是惯例猜测；两档都连不上就留 None。
    """
    eps = 1e-9
    for idx, e in enumerate(entries):
        if "half" not in e or e.get("open") is not None:
            continue
        b = e["bound"]
        if e["half"] == "upper":
            nxt = entries[idx + 1] if idx + 1 < len(entries) else None
            lo = (nxt or {}).get("lo")
            if lo is None:
                continue
            if abs(lo - (b + 1.0)) < eps:
                e["open"], e["open_derived"] = False, "adjacent"
            elif abs(lo - b) < eps:
                e["open"], e["open_derived"] = True, "adjacent"
        else:
            prv = entries[idx - 1] if idx > 0 else None
            hi = (prv or {}).get("hi")
            if hi is None:
                continue
            if abs(hi - b) < eps:
                e["open"], e["open_derived"] = True, "adjacent"
            elif abs(hi - (b - 1.0)) < eps:
                e["open"], e["open_derived"] = False, "adjacent"


def _cluster_x(cells, tol):
    out = []
    for c in sorted(cells, key=lambda z: z["cx"]):
        if out and c["cx"] - out[-1][-1]["cx"] <= tol:
            out[-1].append(c)
        else:
            out.append([c])
    return out


def parse_from_items(items, page=None, min_rows=3,
                     x_tol_k=0.8, y_tol_k=0.7, h_tol_k=1.5):
    """按 bbox 的列/行几何还原区间表（不依赖 OTSL，不依赖 token 顺序）。

    判据（宁漏不误杀）
      ① x 带容差 ≤ x_tol_k×基准字高（列不串）
      ② y 行容差 ≤ y_tol_k×基准字高（行不错位）
      ③ 基准字高 = **range 列字高中位数**；公差格字高偏离 > h_tol_k×基准 → 判噪音排除
         （用 range 列做基准而非全表中位：全表中位会被异常大字拉偏，实测 G68 `99` 字高 61 vs 35）
      ④ 同列同行多候选 → 该格 None 并记 conflicts（**不挑"看着像的那个"**）
      ⑤ 单边区间（`10>` / `120<`）不参与（parse_range 不认，不许硬猜档位）

    返回 {ok, range_x, columns, entries, conflicts, reason}；只读 items。
    """
    cells = []
    for i in items or []:
        b = i.get("bbox") or []
        if len(b) != 4:
            continue
        try:
            x0, y0, x1, y1 = [float(v) for v in b]
        except (TypeError, ValueError):
            continue
        if x1 <= x0 or y1 <= y0:
            continue
        if page is not None and i.get("page") != page:
            continue
        t = (i.get("token") or "").strip()
        if not t:
            continue
        cells.append({"tok": t, "item": i, "cx": (x0 + x1) / 2.0,
                      "cy": (y0 + y1) / 2.0, "h": y1 - y0})

    if len(cells) < min_rows:
        return {"ok": False, "reason": "条目不足 %d" % min_rows,
                "entries": [], "columns": [], "conflicts": []}

    for c in cells:
        r = parse_range(c["tok"])
        if r is None:
            r = parse_half(c["tok"])
        if r is not None:
            c["rng"] = r
    rng_cells = [c for c in cells if c.get("rng")]
    if len(rng_cells) < min_rows:
        return {"ok": False, "reason": "区间档不足 %d 档" % len(rng_cells),
                "entries": [], "columns": [], "conflicts": []}

    base_h = _median([c["h"] for c in rng_cells]) or 1.0
    rng_cells = [c for c in rng_cells if c["h"] <= h_tol_k * base_h]
    bands = _cluster_x(rng_cells, max(x_tol_k * base_h, 4.0))
    if not bands:
        return {"ok": False, "reason": "区间未成列", "entries": [], "columns": [], "conflicts": []}
    rband = max(bands, key=len)
    if len(rband) < min_rows:
        return {"ok": False, "reason": "区间列仅 %d 档" % len(rband),
                "entries": [], "columns": [], "conflicts": []}
    extra_conflicts = []

    # ---- 同 x 但 y 相距很远的 range token 不许拼成同一列 ----
    # L97 实测：页面顶部还有 `7-8`@cy496，与真表的 range 列同 x（≈1981），
    # 被聚成一列后"首行"算成 cy496，表头窗口整体错位 → 列名全空。
    # 判据：按 cy 排序后，相邻间距 > 3×基准字高即断段，取最长段。
    rband.sort(key=lambda z: z["cy"])
    segs, cur = [], [rband[0]]
    for c in rband[1:]:
        if c["cy"] - cur[-1]["cy"] <= 3.0 * base_h:
            cur.append(c)
        else:
            segs.append(cur)
            cur = [c]
    segs.append(cur)
    if len(segs) > 1:
        rband = max(segs, key=len)
        extra_conflicts.append("range 列按 y 拆成 %d 段（y 跨度 > 3×字高即断），取最长段 %d 档"
                               % (len(segs), len(rband)))
        if len(rband) < min_rows:
            return {"ok": False, "reason": "拆段后可配对档位 %d < %d" % (len(rband), min_rows),
                    "entries": [], "columns": [], "conflicts": extra_conflicts}
    range_x = _median([c["cx"] for c in rband])

    # ---- range 行：按 cy 去重，同行多区间视为不可靠 ----
    lines = []
    for c in sorted(rband, key=lambda z: z["cy"]):
        if lines and abs(c["cy"] - lines[-1]["cy"]) <= y_tol_k * base_h:
            lines[-1]["dups"].append(c)
        else:
            lines.append({"cy": c["cy"], "cell": c, "dups": []})

    # ---- 公差列：排除 range 带、字高异常 ----
    used = {id(c) for c in rband}
    tol_cells = [c for c in cells
                 if id(c) not in used
                 and _tol_any(c["tok"]) is not None
                 and abs(c["h"] - base_h) <= h_tol_k * base_h]
    tbands = [b for b in _cluster_x(tol_cells, max(x_tol_k * base_h, 4.0))
              if abs(_median([c["cx"] for c in b]) - range_x) > x_tol_k * base_h
              and len(b) >= min_rows]

    # ---- 同表列：从 range 列链式扩展 ----
    # G68 实测：同页别处还有 `0.2/0.4/0.25/0.5/0.3/0.6` 这类小数值列（x=522 / x=1425），
    # 它们数值形态与公差一样，靠"离 range 列多远"判不可靠（表本身可能很宽）。
    # 判据用**相邻列间距**：表内列间距相近（G68 实测 136/113/123），
    # 隔断处跳变一个数量级（653）。阈值 = min(2.5×中位间距, 12×基准字高)，链式走。
    if len(tbands) + 1 > 2:
        all_bands = sorted(tbands + [rband], key=lambda b: _median([c["cx"] for c in b]))
        xs_b = [_median([c["cx"] for c in b]) for b in all_bands]
        gaps = [b - a for a, b in zip(xs_b, xs_b[1:])]
        med_gap = _median(gaps) or 1.0
        # 2026-12-10 轮次 9 全批实测：旧阈值 min(2×中位间距, 8×字高) 把 H67A 的公差列
        # 误判成"不相邻"（range x2426 → 公差 x2669 间距 243 > 8×25.5=204），整表 0 列。
        # 表宽可以到 12 字高；真·远处的假列动辄隔 1500~2300px，放宽后仍被排除。
        k_gap = min(2.5 * med_gap, 12.0 * base_h)
        ri = all_bands.index(rband)
        keep = {ri}
        for j in range(ri - 1, -1, -1):
            if xs_b[j + 1] - xs_b[j] <= k_gap:
                keep.add(j)
            else:
                break
        for j in range(ri + 1, len(all_bands)):
            if xs_b[j] - xs_b[j - 1] <= k_gap:
                keep.add(j)
            else:
                break
        dropped = [xs_b[j] for j in range(len(all_bands)) if j not in keep]
        if dropped:
            extra_conflicts.append("排除 %d 个不相邻列 x=%s（相邻间距阈值 %.0f）"
                                   % (len(dropped), [round(v) for v in dropped], k_gap))
        tbands = [all_bands[j] for j in sorted(keep) if j != ri]

    entries, conflicts = [], []
    conflicts.extend(extra_conflicts)
    _NOISE_ST = {"NOISE", "OCR_NOISE"}
    for ln in lines:
        rng = ln["cell"]["rng"]
        if ln["dups"]:
            conflicts.append("y=%.0f 同行多个区间候选，跳过" % ln["cy"])
            continue
        tols = []
        for b in tbands:
            col_x = _median([c["cx"] for c in b])
            hit = [c for c in b if abs(c["cy"] - ln["cy"]) <= y_tol_k * base_h]
            # 上游已判 NOISE/OCR_NOISE 的不算候选 —— 这不是"挑看着像的"，
            # 是噪音已被判过（G68 实测 `+0.20` 与 `02` 同格，02 是 OCR 噪音字高 61）
            clean = [c for c in hit if (c["item"].get("status") or "") not in _NOISE_ST]
            if len(clean) == 1:
                tols.append(_tol_any(clean[0]["tok"]))
            elif len(clean) > 1:
                tols.append(None)
                conflicts.append("档 %s x=%.0f 同格多候选（%s），置空"
                                 % (rng["raw"], col_x, " / ".join(h["tok"] for h in clean)))
            else:
                tols.append(None)
                if hit:
                    conflicts.append("档 %s x=%.0f 仅噪音候选，置空" % (rng["raw"], col_x))
        if "half" in rng:
            # 单边档：只记已知的一侧边界，另一侧留 None，**不编**
            entries.append({"range": rng["raw"], "lo": None, "hi": None,
                            "half": rng["half"], "bound": rng["bound"],
                            "open": None, "tolerances": tols})
        else:
            entries.append({"range": rng["raw"], "lo": rng["lo"], "hi": rng["hi"],
                            "lo_open": rng["lo_open"], "hi_open": rng["hi_open"],
                            "tolerances": tols})

    # 剔除全空列（2026-12-10 轮次 9 全批实测）：放宽间距阈值后，range 左侧另一张表的列
    # （M50/761 的 x≈1870，6 档全配不上）会被纳进来。整列全空 = 不是本表的公差列。
    if tbands and entries:
        keep = [j for j in range(len(tbands))
                if any((e["tolerances"][j] if j < len(e["tolerances"]) else None)
                       for e in entries)]
        if len(keep) < len(tbands):
            conflicts.append("剔除 %d 个全空列（所有档都配不上）" % (len(tbands) - len(keep)))
            for e in entries:
                e["tolerances"] = [e["tolerances"][j] for j in keep]
            tbands = [tbands[j] for j in keep]

    _derive_half_open(entries)

    if len(entries) < min_rows:
        return {"ok": False, "reason": "可配对档位 %d < %d" % (len(entries), min_rows),
                "entries": entries, "columns": [], "conflicts": conflicts}

    # ---- 列名：同 x 带、位于首行上方 4 字高内、字高正常、短标签 ----
    # 实测坑：页面顶部的 `ISIR专用章`(cy=320) 和 `NOTE:...`(cy=1066) 与 hole 列同 x，
    # 只按「cy 小于首行」筛会把它们当表头。必须加距离窗口 + 字高 + 长度三重约束。
    top_y = min(ln["cy"] for ln in lines)
    columns = [{"x": round(range_x, 1), "name": "RANGE", "n": len(rband)}]
    for b in tbands:
        col_x = _median([c["cx"] for c in b])
        best = None
        for c in cells:
            # 表头与列中心**本来就不对齐**（表头居中于列宽、公差值左对齐）：
            # H66A二排实测列中心 x=2684、表头 `B` 在 2712.5，差 28.5px。
            # 所以这里用独立容差 1.5×基准字高（≈37），而不是列的 0.8×（≈20）。
            # 邻列间距 ~109px，1.5× 仍不会跨列抢（有测试锁）。
            if abs(c["cx"] - col_x) > 1.5 * base_h:
                continue
            if not (top_y - 4.0 * base_h <= c["cy"] <= top_y - 0.3 * base_h):
                continue
            if abs(c["h"] - base_h) > h_tol_k * base_h:
                continue
            if (c["item"].get("domain") or "") not in ("label", "text", "kv", "other", "datum"):
                continue
            if len(c["tok"]) > 8:
                continue
            if best is None or c["cy"] > best["cy"]:      # 取最贴近首行的
                best = c
        columns.append({"x": round(col_x, 1), "name": (best["tok"] if best else ""),
                        "n": len(b)})

    return {"ok": True, "range_x": round(range_x, 1), "columns": columns,
            "entries": entries, "conflicts": conflicts,
            "reason": "%d 档 × %d 列（几何配对）" % (len(entries), len(tbands))}


def merge_tol_tables(docs, pages):
    """多页合并时逐页带上 `extra.tol_tables`，给每张表标 `page` 来源。

    2026-12-10 轮次 8 实测：`merge_contracts` 只搬了 `extra.tables` / `layout` /
    `fields` / `tol_conform` / `geom`，**漏了 `tol_tables`** ——
    G68 单页契约有未注公差表，761（4 页）/ L97 / M50 这类多页件合并后 extra 里一片空白。

    只做浅拷贝 + 加 page；不改源 docs（源对象是单页契约，改了就污染页面产物）。
    """
    out = []
    for pg, d in zip(pages or [], docs or []):
        for t in ((d or {}).get("extra") or {}).get("tol_tables") or []:
            nt = dict(t)
            nt["page"] = pg
            out.append(nt)
    return out
