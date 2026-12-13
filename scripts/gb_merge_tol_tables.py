# -*- coding: utf-8 -*-
"""合并被切开的表格：同一页的 bottom#1 + bottom#2 常是同一张公差表的两截。

实测（2026-12-13）：36111A00939-0101A 的 STANDARD TOLERANCE 表被切成
  bottom#1 : 表头 RANGE|A|B + 首行 5>|±0.05|±0.1
  bottom#2 : 续行 6~15|±0.07|±0.2 … 1000~2000|±0.4|±1.0
8 个契约里 6 个都是这样，导致「表只读到表头」。

做法：**不按 zone 切，扫描页面所有表的每一行，找「尺寸段」那一列**。
行内位置不定（M50 的尺寸段在第 4 列，因为前面压着 NOTE / 符号说明 / 数量），
所以逐格找形如 `5>` `>0~6` `6~15` 的单元格，其后连续的数值就是该档公差。

只做记录层的合并，**不改契约文件**（不动交付链路）。
"""
import glob
import json
import os
import re

ROOT = r"D:/work/projects/req-parser"
# out/ 被 .gitignore 忽略 —— 记录必须进仓才叫「记录在解析文档里」，
# 所以落在 docs 下，与知识库同处一档。
OUT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "customer_tol_tables.json")

RE_SEG = re.compile(r"^(?:>?\d+(?:\.\d+)?\s*~\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*[>＞])$")


def dedup(cells):
    o = []
    for c in cells:
        c = (c or "").strip()
        if c and (not o or c != o[-1]):
            o.append(c)
    return o


def num(s):
    """**只认带 ± 的值**。

    公差值一律写作 ±0.05 这种；而同页的图号 828.8、材料号 6063、日期 2026.09
    都不带 ±。第一版用 `±?` 可选，结果把这些脏值也收进公差列，必须收紧。
    """
    m = re.search(r"±\s*(\d+(?:\.\d+)?)", s or "")
    try:
        return float(m.group(1)) if m else None
    except ValueError:
        return None


def seg_range(txt):
    t = txt.replace(" ", "").replace("＞", ">")
    m = re.match(r"^([\d.]+)>$", t)
    if m:
        return [0.0, float(m.group(1))]
    m = re.match(r"^>?([\d.]+)~([\d.]+)$", t)
    if m:
        return [float(m.group(1)), float(m.group(2))]
    return None


def scan_contract(doc):
    """扫页面所有表和行，抽公差表行（跨 zone）。"""
    rows, headers = [], []
    for t in doc.get("extra", {}).get("tables") or []:
        for r in t["rows"]:
            u = dedup(r)
            if not u:
                continue
            # 表头线索（RANGE / STANDARD TOLERANCE / 列名）
            j = " ".join(u).upper()
            if "RANGE" in j or "√" in j:
                headers.append({"zone": t["zone"], "cells": u})
            # 尺寸段行：逐格找
            for i, c in enumerate(u):
                if RE_SEG.match(c.replace(" ", "")):
                    vals = [num(x) for x in u[i + 1:] if num(x) is not None]
                    if not vals or len(vals) > 4:   # >4 个基本是混入了别列
                        continue
                    rng = seg_range(c)
                    rows.append({"segment_raw": c, "range": rng,
                                 "values": vals, "zone": t["zone"]})
                    break
    return rows, headers


def main():
    out = {"scope": "需求图纸上的未注公差表（STANDARD TOLERANCE），跨 zone 合并后记录",
           "method": "扫描页面所有表的每一行，逐格找「尺寸段」单元格，其后数值即该档公差",
           "note": "只做记录层合并，不改契约；不判定合规",
           "contracts": []}
    for p in sorted(glob.glob(os.path.join(ROOT, "out", "baseline_20261203", "*", "contract.json"))):
        d = json.load(open(p, encoding="utf-8"))
        name = os.path.basename(os.path.dirname(p))
        rows, heads = scan_contract(d)
        if not rows and not heads:
            continue
        # 只保留 STANDARD TOLERANCE 相关：该契约里必须有这个字样
        blob = " ".join(" ".join(r) for t in (d.get("extra", {}).get("tables") or [])
                        for r in t["rows"]).upper()
        if "STANDARD TOLERAN" not in blob:
            continue
        # 去重：按「右端点 + 值序列」判。
        # 实测 13201-0176-A_页_1 里 `0~300` 是 `>120~300` 被截掉前导 ">1" 的残片，
        # 两者右端点与值都一样 —— 用段名字符串去重会漏掉，必须用数值指纹。
        # 同一段可能出现在两个 zone（0173 的 title#3 是完整两列、bottom 只剩一列）。
        # 按「右端点」归一化后，留**值更多**的那行；值一样多则留先出现的。
        best = {}
        for r in rows:
            rg = r["range"]
            k = rg[1] if rg else r["segment_raw"]
            if k not in best or len(r["values"]) > len(best[k]["values"]):
                best[k] = r
        rows = list(best.values())
        rows.sort(key=lambda x: (x["range"][0] if x["range"] else 1e9))
        zones = sorted({r["zone"] for r in rows})
        # 值个数 vs 表头列数：多了说明混入了相邻列，如实标出来（不删值）
        hdr_cols = 0
        for h in heads:
            cs = [c for c in h["cells"] if re.match(r"^(√|A|B|C|V)$", c.strip())]
            hdr_cols = max(hdr_cols, len(cs))
        max_vals = max((len(r["values"]) for r in rows), default=0)
        mismatch = max_vals > hdr_cols > 0
        out["contracts"].append({
            "contract": name,
            "rows_found": len(rows),
            "header_cols": hdr_cols,
            "max_values_per_row": max_vals,
            "columns_mismatch": mismatch,
            "zones_merged": zones,
            "header_lines": heads,
            "rows": rows,
            "status": "complete" if len(rows) >= 5 else ("partial" if rows else "none"),
        })
        print("%-34s 行=%-2d zone=%s" % (name[:32], len(rows), ",".join(zones)))

    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    st = {}
    for c in out["contracts"]:
        st[c["status"]] = st.get(c["status"], 0) + 1
    print("\n%d 个契约；状态分布 %s" % (len(out["contracts"]), st))


if __name__ == "__main__":
    main()
