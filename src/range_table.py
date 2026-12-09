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
    """按数值查落在哪一档（只用于自检/展示，不做合规裁决）。区间优先闭、开区间不含端点。"""
    for e in entries or []:
        lo_ok = (value > e["lo"]) if e["lo_open"] else (value >= e["lo"])
        hi_ok = (value < e["hi"]) if e["hi_open"] else (value <= e["hi"])
        if lo_ok and hi_ok:
            return e
    return None
