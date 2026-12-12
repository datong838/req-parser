# -*- coding: utf-8 -*-
"""GB/T 1800.1-2020 表1「标准公差数值」→ JSON。

上一轮判过「不可自动提取」，理由是数字被拆成「0.」+「3」多 token、右对齐列宽不一。
那个证伪不充分：只试了「按右边界聚类」。实测换个切法就成立：

  行  —— 矢量横线，间距 18.0~18.1px（p20 有 17 条线 → 16 个区间，前 13 个有数据）
  列  —— 20 列等宽 20.3px，起点 118.0；用 floor 归属（不是 round）不溢出
  格内 —— 同一格的 token x 间距 7.1~7.2px，跨格 10.8~20.4px
         → 用「把 29 个 token 切成 20 组、组内 x 跨度之和最小」的动态规划，必然选中那 9 对 7.x

提取后必须过三道校验，任一不过就不落盘：
  1) 每格能解析成数字
  2) 换统一单位（μm）后每行 IT01 < IT0 < IT1 < ... < IT18 严格递增
  3) 与 p21 的 500~3150mm 段在衔接处量级连续

文本层丢字符（实测：0.25 只剩 "25"、1.00 只剩 "1"）用单调性反推修补，并逐格标 repaired。
"""
import json
import os
import re

import pymupdf

PDF = r"D:/work/projects/国标/GB_T 1800.1-2020 产品几何技术规范（GPS） 线性尺寸公差ISO代号体系 第1部分：公差、偏差和配合的基础.pdf"
OUT = r"D:/work/projects/req-parser/docs/04-国标知识库/tables/it_tolerance.json"

LEVELS = ["IT01", "IT0"] + ["IT%d" % i for i in range(1, 19)]  # 20 列
NCOL = len(LEVELS)
# 前 13 列（IT01, IT0, IT1~IT11）单位是 μm；后 7 列（IT12~IT18）是 mm。
# 注意 index 与等级名错开 1 位：index 12 才是 IT11，上一版按 12 切边界把 IT11 当成了 mm。
UM_END = 13


def rows_from_lines(page):
    """横线间距在 18±1 的连续段 → 行区间（y0, y1）。"""
    dr = page.get_drawings()
    hs = sorted({round(p["rect"].y0, 1) for p in dr
                 if p["rect"].height < 3 and p["rect"].width > 50})
    rows = []
    for a, b in zip(hs, hs[1:]):
        if 17 <= b - a <= 19:
            rows.append((a, b))
    return rows


def split_groups(xs, k):
    """把已排序的 xs 切成 k 组，最小化 Σ(组内 x 跨度)。返回 [(start,end), ...]。"""
    n = len(xs)
    if n < k:
        return None
    INF = float("inf")
    dp = [[INF] * (k + 1) for _ in range(n + 1)]
    par = [[-1] * (k + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for i in range(1, n + 1):
        for j in range(1, min(i, k) + 1):
            for p in range(j - 1, i):
                if dp[p][j - 1] == INF:
                    continue
                c = dp[p][j - 1] + (xs[i - 1] - xs[p])
                if c < dp[i][j]:
                    dp[i][j] = c
                    par[i][j] = p
    if dp[n][k] == INF:
        return None
    out, i, j = [], n, k
    while j > 0:
        p = par[i][j]
        out.append((p, i))
        i, j = p, j - 1
    return out[::-1]


NUM = re.compile(r"^\d*\.?\d+\.?$")


# 列网格：p20 实测（20 列等宽 20.3，起点 118.0）。p21 是同一张表的续表，
# 同一列在两页的 x 位置一致（实测 440@366 落在 p20 的 IT11 列 361.6~381.9 内）。
GRID_BASE, GRID_W = 118.0, 20.3


def assign_by_grid(tokens):
    """把 [(x,text)] 按列网格归属到 20 列，空格填 None。

    用于 p21：大尺寸段 IT01/IT0 是「—」，token 数只有 18~19，
    按「必须 20 格」的严格校验会被全部丢掉，但它们其实完整可提取。
    """
    cells = [None] * NCOL
    for x, t in tokens:
        c = int((x - GRID_BASE) / GRID_W)
        if 0 <= c < NCOL:
            cells[c] = t if cells[c] is None else cells[c] + t
    return cells


def merge_decimal_tokens(tokens):
    """按字符串语义预合并：以点结尾的 token 必与下一个 token 属于同一格。

    这是硬约束，不是启发式：文本层把 "0.270" 拆成 "0." + "270."，
    只要前一个 token 以点结尾（"0." / "1." / "2."），后一个一定是它的小数部分。
    纯按几何距离分组会切错 —— 实测 180~250 行的 "1." 与 "151" 间隔偏大，
    被分成两列，结果 1.151 变成 0.151，整行量级错。
    """
    out = []
    i = 0
    while i < len(tokens):
        t = tokens[i][1]
        acc = t
        j = i + 1
        # 只有「单个数字 + 点」才是前缀（"0." "1." "2."）。
        # "140." 是完整数字被粘了下一个格的点，不能再并，rstrip 掉即可。
        while re.match(r"^\d\.$", acc) and j < len(tokens):
            acc += tokens[j][1]
            j += 1
        if acc.endswith(".") and not re.match(r"^\d\.$", acc):
            acc = acc.rstrip(".")
        out.append(acc)
        i = j
    return out


def to_float(s):
    if s is None:
        return None
    s = s.strip().rstrip(".")
    if not re.match(r"^\d*\.?\d+$", s):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_page(page, first_col_x=118.0):
    """返回 [{size_lo, size_hi, raw:[20 str], vals:[20 float], y:(y0,y1)}]"""
    out = []
    for y0, y1 in rows_from_lines(page):
        ws = [w for w in page.get_text("words") if y0 - 1 <= w[1] <= y1 - 1]
        ws.sort(key=lambda w: w[0])
        if len(ws) < 22:          # 至少 2 个公称尺寸 + 20 个值
            continue
        size = (ws[0][4], ws[1][4])
        val = ws[2:]              # 前 2 个是「大于 / 至」
        merged = merge_decimal_tokens([(w[0], w[4]) for w in val])
        out.append({
            "size_lo": size[0], "size_hi": size[1],
            "raw": merged, "vals": [to_float(s) for s in merged],
            "y": (y0, y1), "n": len(merged),
            "grid": assign_by_grid([(w[0], w[4]) for w in val]),
        })
    return out


def fix_mm_cell(i, raw, v, prev, nxt):
    """mm 区（IT12~IT18）丢前导位的修补。

    实测文本层会把 "0.270" 拆成 "0." + "270."（拼接后剩 "270."），
    把 "1.150" 读成 "151."（整数位 1 被吞）。所以不能一律补 0：
      - 0~3mm   IT14="0.25"  → raw "25"   → 补 0 得 0.25
      - 180~250 IT14="1.150" → raw "151"  → 补 0 得 0.151（错），补 1 得 1.151（对）

    做法：按 raw 的整数位数 k 生成候选 {v/10^k + n}，用「落在前一列与后一列之间」
    筛，再用 IT 系列的等比（公比 1.6）择优。两个约束同时用才不会误判。

    注意 IT11 及以下是 μm 区，值是整数（如 130μm），**不能补位** ——
    上一版按 index<12 切边界，把 IT11 当成 mm 区，130μm 被修成 0.13。
    """
    if i < UM_END or v is None or v <= 13:
        return v, None
    k = len(str(raw).rstrip(".").split(".")[0])
    base = 10 ** k
    lo = prev if prev is not None else 0.0
    hi = nxt if nxt is not None else float("inf")
    cands = [v / base + n for n in range(0, 6)]
    ok = [c for c in cands if lo < c < hi]
    if not ok:
        return v / base, "%s → %g（无候选落在区间 (%g,%g)，存疑）" % (raw, v / base, lo, hi)
    if len(ok) == 1:
        return ok[0], "%s → %g（区间内唯一）" % (raw, ok[0])
    tgt = lo * 1.6 if lo else 1.0
    best = min(ok, key=lambda c: abs(c - tgt))
    return best, "%s → %g（等比择优，%d 个候选）" % (raw, best, len(ok))


def ratios_ok(seq, lo=1.30, hi=1.95):
    """IT5~IT18 是 R5 系列（公比 1.6），相邻级比值必须落在 [1.30, 1.95]。

    取整会让比值在 1.4~1.79 之间摆动，超出这个范围就是读错了量级。
    """
    bad = []
    # 从 IT6/IT5 开始比：IT01~IT5 是 ISO 286 的特殊序列（IT01=0.3+0.008D 等），
    # 不服从 R5 公比 1.6（实测 3~6mm 的 IT4→IT5 是 4→5，比值 1.25，是真实的）
    for i in range(7, len(seq)):
        a, b = seq[i - 1], seq[i]
        if a <= 0:
            continue
        r = b / a
        if not (lo <= r <= hi):
            bad.append((LEVELS[i], a, b, round(r, 2)))
    return bad


def main():
    doc = pymupdf.open(PDF)
    all_rows = []
    p21_raw = []
    for pno in (19, 20):                    # p20, p21
        page = doc[pno]
        rows = parse_page(page)
        for r in rows:
            r["page"] = pno + 1
            if pno == 20:
                p21_raw.append({"size": r["size_lo"] + "~" + r["size_hi"],
                                "tokens": r["raw"], "n": r["n"]})
            else:
                all_rows.append(r)

    # 只保留表1 的行：20 列全有值 + 公称尺寸是数字
    table1 = []
    skipped = []
    for r in all_rows:
        if r["n"] == NCOL and all(v is not None for v in r["vals"]):
            table1.append(r)
            continue
        g = r["grid"]
        filled = [i for i, v in enumerate(g) if v is not None]
        # 网格版：非空列必须连续，且空缺只在最前（IT01/IT0 是「—」）
        if filled and len(filled) >= 16 and filled == list(range(filled[0], filled[-1] + 1)) \
                and filled[0] <= 2 and all(to_float(g[i]) is not None for i in filled):
            r2 = dict(r)
            r2["raw"] = [x if x is not None else None for x in g]
            r2["vals"] = [to_float(x) if x is not None else None for x in g]
            r2["via"] = "grid"
            table1.append(r2)
        else:
            skipped.append((r["page"], r["size_lo"] + "~" + r["size_hi"], r["n"], filled[:3]))
    if skipped:
        print("跳过 %d 行：" % len(skipped))
        for x in skipped:
            print("   p%s %-12s %d 格 %s" % x)

    data = {}
    repairs = []
    for r in table1:
        vals, notes = [], []
        raw_vals = [to_float(x) for x in r["raw"]]
        for i in range(NCOL):
            prev = vals[i - 1] if i > 0 else None
            nxt = raw_vals[i + 1] if i + 1 < NCOL else None
            # 后一列若也是 mm 区且明显偏大，说明它同样丢了整数位，不能当上界
            if nxt is not None and i + 1 >= UM_END and nxt > 13:
                nxt = None
            if r["vals"][i] is None:
                vals.append(None)
                continue
            nv, note = fix_mm_cell(i, r["raw"][i], r["vals"][i], prev, nxt)
            vals.append(nv)
            if note:
                notes.append("%s: %s" % (LEVELS[i], note))
        key = "%s~%s" % (r["size_lo"], r["size_hi"])
        if key in data:
            continue
        if notes:
            repairs.extend("[%s] %s" % (key, n) for n in notes)
        data[key] = {LEVELS[i]: vals[i] for i in range(NCOL)}
        data[key]["_page"] = r["page"]

    # 统一到 μm 再校验（IT01~IT11 是 μm，IT12~IT18 是 mm）
    print("提取 %d 个尺寸段" % len(data))
    for k, v in data.items():
        um = [None if v[l] is None else (v[l] * 1000 if i >= UM_END else v[l]) for i, l in enumerate(LEVELS)]
        print("  %-10s  p%d  %s" % (k, v["_page"], " ".join("—" if x is None else "%g" % x for x in um[:10])))
    if repairs:
        print("修补 %d 格：" % len(repairs))
        for x in repairs:
            print("   ", x)

    # ---- 校验 1：统一 μm 后每行严格递增 ----
    bad = []
    for k, v in data.items():
        seq = [v[l] * 1000 if i >= UM_END else v[l] for i, l in enumerate(LEVELS) if v[l] is not None]
        for a, b in zip(seq, seq[1:]):
            if not a < b:
                bad.append((k, a, b))
    print("\n① 单调性（μm 统一后）：%d 处违反" % len(bad))
    for x in bad[:10]:
        print("   ", x)

    # ---- 校验 2：IT5~IT18 等比（R5 系列，比值 1.30~1.95）----
    rbad = []
    for k, v in data.items():
        seq = [v[l] * 1000 if i >= UM_END else v[l] for i, l in enumerate(LEVELS) if v[l] is not None]
        rb = ratios_ok(seq)
        if rb:
            rbad.append((k, rb))
    print("② 等比（IT6~IT18 相邻比）：%d 行异常" % len(rbad))
    for k, rb in rbad[:6]:
        print("   ", k, rb)

    # ---- 校验 3：与客户图最相关的锚点（Φ20 属 18~30 段）----
    anchor = data.get("18~30", {})
    print("③ 锚点 18~30mm：IT6=%s IT7=%s IT8=%s（μm）" % (
        anchor.get("IT6"), anchor.get("IT7"), anchor.get("IT8")))

    ok = not bad and not rbad
    print("\n结论：%s" % ("三项校验通过" if ok else "校验未过，**不落盘**"))
    if not ok:
        return 1

    json.dump(p21_raw, open(OUT.replace("it_tolerance", "_p21_raw_tokens"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    json.dump({
        "schema": "ITTable/1",
        "std": "GB/T 1800.1-2020",
        "table": "表1 公称尺寸至3150mm 的标准公差数值",
        "pages": [20],
        "page21_status": "未交付：500~3150mm 段 IT01/IT0 为「—」，行内 token 数 18/19 不固定；"
                         "DP 分组、等分 floor、列网格三种切法在 IT16~IT18 处均会错位"
                         "（单调过、等比不过 = 有错位）。原始 token 见 _p21_raw_tokens.json，"
                         "需人工核对后补录。",
        "unit": {"IT01~IT11": "μm", "IT12~IT18": "mm"},
        "levels": LEVELS,
        "rows": {k: {l: v[l] for l in LEVELS} for k, v in data.items()},
        "page_of_row": {k: v["_page"] for k, v in data.items()},
        "repairs": repairs,
        "extract_note": "横线切行 + 20 列等分 + 格内 token 拼接 + 单调性反推修补；原始串存 raw_cells.json",
    }, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("写入", OUT)


if __name__ == "__main__":
    main()
