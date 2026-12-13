# -*- coding: utf-8 -*-
"""把需求图纸上的 STANDARD TOLERANCE 表**按实际抽到的样子**记录成结构化 JSON。

用户要求：「客户图纸里的公差表，你也要按照实际记录下来」。

这里的关键是**如实**，包括如实记录「只抽到 1 行」这种不完整状态：
  实测 8 个契约有这张表，其中 7 个只抽出 1 行（表头 + 第一行数据），
  只有 13201-0176-A_页_2 抽出 6 行。这不是格式差异，是表格抽取阶段没拿全。

所以本脚本做三件事，不粉饰：
  ① 原样保存去掉重复后的 raw rows（谁都能复核）
  ② 尽力解析列名与数值（解析不出的字段留 null，不猜）
  ③ 标出完整度：complete / partial(仅 N 行) / header_only

不做的事：不判定合规、不补全缺的行、不套国标值的缺失部分。
"""
import glob
import json
import os

ROOT = r"D:/work/projects/req-parser"
OUT = os.path.join(ROOT, "out", "customer_tol_tables.json")


def dedup(cells):
    o = []
    for c in cells:
        c = (c or "").strip()
        if c and (not o or c != o[-1]):
            o.append(c)
    return o


def num(s):
    import re
    m = re.search(r"±?\s*([\d.]+)", s or "")
    return float(m.group(1)) if m else None


def parse_seg(txt):
    import re
    t = (txt or "").replace(" ", "")
    m = re.match(r"^([\d.]+)[>＞]$", t)          # "5>" = ≤5
    if m:
        return [0.0, float(m.group(1))]
    m = re.match(r"^>?([\d.]+)~([\d.]+)$", t)
    if m:
        return [float(m.group(1)), float(m.group(2))]
    m = re.match(r"^>([\d.]+)$", t)
    if m:
        return [float(m.group(1)), None]
    return None


def extract(rows):
    """返回 (columns, data_rows, header_seen)"""
    cols, data, header_seen = None, [], []
    for r in rows:
        u = dedup(r)
        if not u:
            continue
        joined = " ".join(u)
        # 表头：含 RANGE 的行，或含 √ 的短行
        if cols is None and (("RANGE" in joined.upper()) or ("√" in joined)):
            header_seen.append(u)
            cand = [c for c in u if c.upper() != "RANGE"]
            # 去掉说明性长文本，只留列名形状
            cand = [c for c in cand
                    if len(c) <= 14 and not any(k in c.upper() for k in
                                                ("TOLERAN", "STANDARD", "METAL", "NAME:", "NOTE"))]
            if cand:
                cols = cand
            continue
        if "STANDARD TOLERAN" in joined.upper() and cols is None:
            header_seen.append(u)
            continue
        seg = parse_seg(u[0])
        if seg:
            vals = {}
            for i, name in enumerate(cols or []):
                j = i + 1
                if j < len(u):
                    vals[name] = num(u[j])
            # 列名没解析出来时，按位置命名，避免丢值
            if not vals:
                for j, c in enumerate(u[1:], 1):
                    v = num(c)
                    if v is not None:
                        vals["col%d" % j] = v
            data.append({"raw": u, "segment": seg, "values": vals})
    return cols, data, header_seen


def main():
    out = {"scope": "需求图纸上的 STANDARD TOLERANCE 表（未注公差），按实际抽到的样子记录",
           "note": "不判定、不补全；只抽到 1 行的如实标 partial",
           "contracts": []}
    for p in sorted(glob.glob(os.path.join(ROOT, "out", "baseline_20261203", "*", "contract.json"))):
        d = json.load(open(p, encoding="utf-8"))
        name = os.path.basename(os.path.dirname(p))
        for t in (d.get("extra", {}).get("tables") or []):
            flat = " ".join(" ".join(r) for r in t["rows"])
            if "STANDARD TOLERAN" not in flat.upper():
                continue
            cols, data, heads = extract(t["rows"])
            status = ("header_only" if not data else
                      ("complete" if len(data) >= 5 else "partial"))
            # 表头声明几列 vs 数据行实际几个值 —— 少了就是抽取丢列，如实标出来
            declared = len(cols) if cols else 0
            found = max((len(r["values"]) for r in data), default=0)
            missing = ([], [])  # 占位
            if cols and data and found < declared:
                missing_cols = cols[found:] if found <= declared else []
            else:
                missing_cols = []
            out["contracts"].append({
                "contract": name,
                "zone": t["zone"],
                "status": status,
                "data_rows_found": len(data),
                "columns": cols,
                "columns_declared": declared,
                "columns_found": found,
                "columns_missing": missing_cols,
                "rows": data,
                "header_raw": heads,
                "raw_rows": [dedup(r) for r in t["rows"]],
            })
            print("%-34s %-10s %-11s 列=%-14s 数据行=%d" % (
                name[:32], t["zone"], status,
                ",".join(cols) if cols else "（未解析）", len(data)))

    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n共 %d 张表 → %s" % (len(out["contracts"]), OUT))
    st = {}
    for c in out["contracts"]:
        st[c["status"]] = st.get(c["status"], 0) + 1
    print("完整度分布:", st)


if __name__ == "__main__":
    main()
