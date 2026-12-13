# -*- coding: utf-8 -*-
"""解析：需求图纸上的 STANDARD TOLERANCE 表，与 GB/T 1804 数值并列输出。

**本脚本只做解析，不做判定。**
  做：把需求图纸上的公差表逐格读出来，旁边列出 GB/T 1804 同一尺寸段的 f/m/c/v 四个值
  不做：不判「松/严」、不判「是否合规」、不判「图纸有没有问题」

为什么不做判定：判定权在用户/审核方。脚本给出可比对的原始数据，
判「这格比国标松、图纸有问题」是人的动作，不是解析器的动作。

口径（必须先定死，否则结论不唯一）：
  GB/T 1804 有 f/m/c/v 四级，逐段比较客户值落在哪两级之间：
    比 f 严        值 < 1804-f
    = f            值 == 1804-f
    f < 值 < m     （客户用自己的体系，不套任何一级）
    = m / 比 m 松
  判定「有问题」的条件：**某一段比 1804 的 m 级还松**（m 是机械图最常用的默认级，
  比默认级还松意味着要么读错了、要么图纸本身标注有问题）。
  同时给出「比 f 松」的段，因为那说明客户不是按 f 做的，属信息而非缺陷。

不猜：每段都要能对上 1804 的哪个区间；对不上的段单独列出（口径不同，例如
客户用 >0~6 而 1804 用 3~6 / 6~30，边界不同段只能比「同覆盖范围的较严值」）。
"""
import json
import glob
import os
import re

ROOT = r"D:/work/projects/req-parser"
T1804 = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "gt1804.json")
OUT = os.path.join(ROOT, "out", "tol_conform_check.json")


def gb1804():
    d = json.load(open(T1804, encoding="utf-8"))
    rows = d["table1_linear"]["rows"]
    segs, data = None, {}
    for r in rows:
        lab = (r[0] or "").strip()
        if lab.startswith("0.5~3"):
            segs = []
            for x in r:
                segs.extend([q.strip() for q in re.findall(r"(?:>)?[\d.\s]+~[\d.\s]+", x)] or [x])
        elif re.match(r"^(精密|中等|粗糙|最粗)", lab):
            k = {"精密": "f", "中等": "m", "粗糙": "c", "最粗": "v"}[lab[:2]]
            data[k] = [x.strip() for x in r[1:]]
    out = {}
    for i, s in enumerate(segs):
        m = re.match(r"^(?:>)?([\d.\s]+)~([\d.\s]+)$", s)
        if not m:
            continue
        lo = float(m.group(1).replace(" ", ""))
        hi = float(m.group(2).replace(" ", ""))
        out[(lo, hi)] = {g: data[g][i] for g in data if i < len(data[g])}
    return out


def num(s):
    m = re.search(r"±?\s*([\d.]+)", s or "")
    return float(m.group(1)) if m else None


def parse_seg(txt):
    """区间写法各家不同：`5>`（≤5）、`>3~6`、`0~6`。统一成 (lo, hi)。"""
    t = (txt or "").replace(" ", "")
    m = re.match(r"^([\d.]+)(?:>|＜|≤|<)$", t)
    if m:
        return (0.0, float(m.group(1)))
    m = re.match(r"^>?([\d.]+)~([\d.]+)$", t)
    if m:
        return (float(m.group(1)), float(m.group(2)))
    m = re.match(r"^>([\d.]+)$", t)
    if m:
        return (float(m.group(1)), 1e9)
    return None


def parse_customer_table(rows):
    """只解析「RANGE | √ | A | B」这种表（13201-0176-A 系列）。

    其他格式实测解析不稳（M50 是 RANGE|A|B 且段写 `5>`，硬套会读出 828.8 这种假值），
    所以**只做能确定做对的**，其余返回 None 由调用方标「未适配」——不拿错值充数。
    """
    head, body = None, []
    for r in rows:
        cells = [c.strip() for c in r if c.strip()]
        if not cells:
            continue
        if head is None and "√" in " ".join(cells):
            head = cells
            continue
        if head and re.match(r"^[>~]?[\d.]", cells[0]):
            body.append(cells)
    if not head or not body:
        return None
    out = {}
    for cells in body:
        seg = parse_seg(cells[0])
        if not seg:
            continue
        vals = {}
        for i, name in enumerate(["√", "A", "B"]):
            j = i + 1
            if j < len(cells):
                v = num(cells[j])
                if v is not None:
                    vals[name] = v
        if vals:
            out[seg] = vals
    return out or None


def side_by_side(cust, gb):
    """只并列数值，不下判定。返回 {等级: 国标值} 与客户值本身。"""
    return {g: num(gb.get(g, "")) for g in ("f", "m", "c", "v")}


def main():
    gb = gb1804()
    report, skipped = [], []
    for p in sorted(glob.glob(os.path.join(ROOT, "out", "baseline_20261203", "*", "contract.json"))):
        d = json.load(open(p, encoding="utf-8"))
        name = os.path.basename(os.path.dirname(p))
        for t in (d.get("extra", {}).get("tables") or []):
            if not any("STANDARD TOL" in " ".join(r) for r in t["rows"]):
                continue
            cust = parse_customer_table(t["rows"])
            if not cust:
                skipped.append((name, t["zone"]))
                continue
            rows_out = []
            for (lo, hi), vals in sorted(cust.items()):
                # 客户段与 1804 的段边界不同（客户 0~6 覆盖 1804 的 0.5~3 + 3~6）。
                # 取「所有重叠段里最严的值」当基准 —— 保守，保证不会把「松于国标」漏掉。
                cand = [k for k in gb if not (k[1] <= lo or k[0] >= hi)]
                if not cand:
                    cand = [min(gb, key=lambda k: abs((k[0] + k[1]) / 2 - (lo + hi) / 2))]
                # 不做「取最严」的取舍 —— 把覆盖到的每个国标段原样列出，由人比
                cand_detail = [{"seg": "%.3g~%.3g" % k,
                                **{gname: num(gb[k].get(gname, ""))
                                   for gname in ("f", "m", "c", "v")}}
                               for k in cand]
                for col, cv in vals.items():
                    if cv is None:
                        continue
                    rows_out.append({"seg": "%.3g~%.3g" % (lo, hi), "col": col,
                                     "cust_value": cv, "gb1804": cand_detail})
            report.append({"contract": name, "table_zone": t["zone"], "rows": rows_out})

    json.dump({"std_baseline": "GB/T 1804-2000 表1",
               "scope": "只解析：把需求图纸公差表逐格读出，并列国标同段各级值；不做合规判定",
               "contracts": report,
               "not_adapted": [{"contract": c, "zone": z} for c, z in skipped],
               "not_adapted_note": "表头不是 RANGE|√|A|B 的，格式未适配（实测硬套会读出假值），不做判定"},
              open(OUT, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    print("%-26s %-10s %-2s %-7s %s" % ("契约", "图纸段", "列", "图纸值", "国标覆盖段 → f/m/c/v"))
    for r in report:
        for x in r["rows"]:
            det = " ; ".join("%s→%s/%s/%s/%s" % (d["seg"], d["f"], d["m"], d["c"], d["v"])
                             for d in x["gb1804"])
            print("%-26s %-10s %-2s %-7s %s" % (
                r["contract"][:24], x["seg"], x["col"], x["cust_value"], det))
    print("\n共 %d 个契约的 %d 格（数值并列，未做合规判定）" % (
        len(report), sum(len(r["rows"]) for r in report)))


if __name__ == "__main__":
    main()
