# -*- coding: utf-8 -*-
"""test_range_table.py — 区间表（公差带）还原。

样本形态取自 2026-12-03 Blanc 页1 的真实网格（`bottom#1` 一行、`bottom#2` 五行、
`title` 区被横着读了三行），另外覆盖转置表与"不是公差表"的反例。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import range_table as rt  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ===== 区间解析 =====
r = rt.parse_range(">0~6")
check("区间: >0~6 开区间", r and r["lo"] == 0 and r["hi"] == 6 and r["lo_open"], str(r))
r = rt.parse_range("6~30")
check("区间: 6~30 闭区间", r and not r["lo_open"], str(r))
check("区间: 全角波浪线也认", rt.parse_range("6～30") is not None)
check("区间: 反了(30~6)不算", rt.parse_range("30~6") is None)
check("区间: 单值不算", rt.parse_range("300") is None)

# ===== 允差解析 =====
t = rt.parse_tol("±0.08")
check("允差: ±0.08", t and t["sign"] == "±" and t["value"] == 0.08, str(t))
check("允差: 裸小数(0.2)当简写", rt.parse_tol("0.2") is not None)
check("允差: 大数(300)不认", rt.parse_tol("300") is None)
check("允差: 文本不认", rt.parse_tol("RANGE") is None)

# ===== rows 朝向（Blanc bottom#2 真实网格）=====
grid = [["6~30", "±0.1", "±0.2", "Item Code: |DP| ", ""],
        [">30~120", "±0.2", "±0.3", "Material: AL6063", ""],
        [">120~300", "±0.3", "±0.4", "Drawn By:", ""],
        ["ANGLE PROJECTION", "ANGLE PROJECTION", "", "Approved:", ""]]
p = rt.parse(grid)
check("rows: 认出区间表", p["ok"] and p["orientation"] == "rows", str(p["reason"]))
check("rows: 三档", len(p["entries"]) == 3, str(len(p["entries"])))
check("rows: 档位值正确", p["entries"][1]["range"] == ">30~120"
      and [t["raw"] for t in p["entries"][1]["tolerances"]] == ["±0.2", "±0.3"],
      str(p["entries"][1]))

# ===== 跨块拼接（bottom#1 只有一行，单块不够 min_rows）=====
one = [["RANGE", "TOLERANCE(mm)"], [">0~6", "±0.08", "±0.08"]]
check("单块: 一行不够 min_rows → 不认", not rt.parse(one)["ok"], str(rt.parse(one)["reason"]))
merged = one + grid
pm = rt.parse(merged)
check("拼接: 合起来认出 4 档", pm["ok"] and len(pm["entries"]) == 4, str(len(pm["entries"])))

# ===== 转置表 =====
trans = [["6~30", ">30~120"], ["±0.1", "±0.2"], ["±0.2", "±0.3"]]
pt = rt.parse(trans)
check("cols: 转置表按列认", pt["ok"] and pt["orientation"] == "cols", str(pt.get("orientation")))

# ===== 反例：不是公差表 =====
no = [["序号", "试验项目", "判定基准"], ["17", "耐高温", "0/100"]]
check("反例: 技术要求表不误判", not rt.parse(no)["ok"], str(rt.parse(no)["reason"]))

# ===== lookup（自检用，不做裁决）=====
# GB 公差表语义：`>0~6` = 0 < x ≤ 6，`6~30` = 6 < x ≤ 30 → 端点归**下一档的下界那一档**
e = rt.lookup(pm["entries"], 6.0)
check("lookup: 6 落在 >0~6（上界闭）", e is not None and e["range"] == ">0~6",
      str(e and e["range"]))
e1 = rt.lookup(pm["entries"], 6.5)
check("lookup: 6.5 落在 6~30", e1 is not None and e1["range"] == "6~30",
      str(e1 and e1["range"]))
e2 = rt.lookup(pm["entries"], 120)
check("lookup: 120 落在 >30~120（闭区间含上界）",
      e2 is not None and e2["range"] == ">30~120", str(e2 and e2["range"]))


# ---------------------------------------------------------------- 顺序配对（parse_from_tokens）
# 样本形态取自 2026-12-08 L97 p1 的真实 L3 输出顺序：区间后紧跟同行允差，
# 档与档之间夹着签名行（Material:/Drawn By:）——这是"没有 OTSL 二维格"时的唯一线索。
_seq = ["RANGE", "A", "5>", "±0.05", "±0.1",
        "6~15", "±0.07", "±0.2", "±0.5", "Material:AL6063-T6",
        "16~60", "±0.1", "±0.3", "±0.7", "Drawn By:倪莉",
        "61~250", "±0.2", "±0.5", "±1.2", "251~1000", "±0.3", "±0.8", "±2.0"]
_rt = rt._pair_sequence(_seq)
check("顺序配对: 4 档 3 列", _rt["ok"] and _rt["hits"] == 4 and len(_rt["columns"]) == 3,
      "hits=%s cols=%s" % (_rt.get("hits"), len(_rt.get("columns") or [])))
check("顺序配对: 6~15 → ±0.07/±0.2/±0.5",
      [t["value"] for t in _rt["entries"][0]["tolerances"]] == [0.07, 0.2, 0.5],
      str([t["value"] for t in _rt["entries"][0]["tolerances"]]))

# 无符号**整数**不是允差（序号/数量）。实测 H67A 的 `1` 混进 >30~120 档，
# 该档列数变 2 → 众数过滤把它整档丢掉 → 只算出 2 档判失败。
_seq2 = [">0~6", "±0.08", ">6~30", "±0.1", ">30~120", "±0.2", "1", "盐雾", "2"]
_rt2 = rt._pair_sequence(_seq2)
check("顺序配对: 整数不混入允差（3 档 × 1 列）",
      _rt2["ok"] and _rt2["hits"] == 3 and len(_rt2["columns"]) == 1,
      "hits=%s cols=%s" % (_rt2.get("hits"), len(_rt2.get("columns") or [])))

# 按 zone 分组：技术要求（notes）里也有 ±0.1，跨区拼会把它们配进公差表
_toks = [{"text": t, "region": {"zone": "bottom"}} for t in _seq2] + \
        [{"text": "10.5", "region": {"zone": "notes#2"}},
         {"text": "±0.1", "region": {"zone": "notes#2"}}]
_rt3 = rt.parse_from_tokens(_toks)
check("按区分组: 取档数最多的 bottom", _rt3["ok"] and _rt3["zone"] == "bottom",
      str(_rt3.get("zone")))
check("档数不足判失败（不是硬凑）",
      rt.parse_from_tokens([{"text": "6~15", "region": {"zone": "a"}},
                            {"text": "±0.1", "region": {"zone": "a"}}])["ok"] is False,
      "")


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("RANGE_TABLE TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
