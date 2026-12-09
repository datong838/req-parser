# -*- coding: utf-8 -*-
"""test_field_projection.py — 字段投影：只映射，不推断；冲突不选边。

样本形态全部取自 2026-12-03 的 10 件真实契约（kv/表格单元格），包括三条踩过的坑：
  · `Item Code:DP36111A00935-01 Scale:1:4` 一行被 OCR 拼在一起 → 不能把比例吃进图号；
  · 表格"标签+相邻格"配对，网格错位时右边是别的字段 → 值形态闸（`Dimensions mm inch`）；
  · 图纸上两个日期（出图/发行）不是冲突 → `date` 与 `date_others` 分开。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import field_projection as fp  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def items(*toks):
    return [{"id": "I%04d" % (i + 1), "token": t, "domain": d} for i, (t, d) in enumerate(toks)]


# ===== 基本映射 =====
r = fp.project(items(("Item Code:DP26111A00262-0101A", "kv"),
                     ("Material:AL6063-T5", "kv"),
                     ("Date:2026.09.10", "kv"),
                     ("Scale: 1:4", "scale"),
                     ("Sheet 4 of 4", "other")))
f = r["fields"]
check("kv: 图号", f["item_code"]["value"] == "DP26111A00262-0101A", str(f.get("item_code")))
check("kv: 材料", f["material"]["value"] == "AL6063-T5", str(f.get("material")))
check("kv: 日期归一到 yyyy-mm-dd", f["date"]["value"] == "2026-09-10", str(f.get("date")))
check("scale: 图幅比例", f["scale"]["value"] == "1:4", str(f.get("scale")))
check("pattern: 页次 4/4", f["sheet"]["value"] == "4/4", str(f.get("sheet")))

# ===== 图号净化（OCR 把比例拼进来）=====
r2 = fp.project(items(("Item Code:DP36111A00935-01 Scale:1:4", "kv")))
check("图号: 拼接行被拒（比例不许进图号）",
      "item_code" not in r2["fields"] or "Scale" not in str(r2["fields"]["item_code"]["value"]),
      str(r2["fields"].get("item_code")))

# ===== 材料空格归一 =====
r3 = fp.project(items(("Material:AL 6063-T5", "kv")))
check("材料: 牌号内空格去掉", r3["fields"]["material"]["value"] == "AL6063-T5",
      str(r3["fields"].get("material")))

# ===== 文件名只作 inferred =====
r4 = fp.project([], path="D:/x/DP36111A00935-0101A外管组-L-2.pdf")
check("文件名: 图号补成 inferred", r4["fields"]["item_code"]["status"] == "inferred",
      str(r4["fields"].get("item_code")))
check("文件名: 无空格也能切出图号",
      r4["fields"]["item_code"]["value"] == "DP36111A00935-0101A",
      str(r4["fields"]["item_code"]["value"]))
check("文件名: 尾部 -A 给出 inferred 版本",
      fp.project([], path="D:/x/DP11111-1111-A.pdf")["fields"]["revision"]["value"] == "A",
      str(fp.project([], path="D:/x/DP11111-1111-A.pdf")["fields"].get("revision")))

# ===== 图上读到优先于文件名 =====
r5 = fp.project(items(("Item Code:DP99999-0001", "kv")),
                path="D:/x/DP11111-1111-A.pdf")
check("优先级: 图上图号压过文件名", r5["fields"]["item_code"]["status"] == "confirmed"
      and r5["fields"]["item_code"]["value"] == "DP99999-0001",
      str(r5["fields"]["item_code"]))

# ===== 两个日期不是冲突（出图 vs 发行）=====
r6 = fp.project(items(("Date:2026.09.10", "kv"), ("2026.10.20", "date")))
check("日期: 标题栏 Date 当主字段", r6["fields"]["date"]["value"] == "2026-09-10",
      str(r6["fields"].get("date")))
check("日期: 发行章日期进 date_others", "2026-10-20" in
      (r6["fields"].get("date_others") or {}).get("candidates", []),
      str(r6["fields"].get("date_others")))
check("日期: 不算冲突", r6["conflicts"] == [], str(r6["conflicts"]))

# ===== 两个不同 kv Date 才算冲突 =====
r7 = fp.project(items(("Date:2026.09.10", "kv"), ("Date:2026.10.20", "kv")))
check("冲突: 两个 Date 值不同 → conflict", r7["conflicts"] == ["date"], str(r7["conflicts"]))
check("冲突: 候选全留", len(r7["fields"]["date"]["candidates"]) == 2,
      str(r7["fields"]["date"]["candidates"]))

# ===== 表格单元格（标签 + 相邻格），值形态闸 =====
tables = [{"zone": "top#1", "rows": [
    ["文件编号", "FM-RD-O49", "版本", "A"],
    ["Drawn By", "Scale: 1:1", "Designed By", "Dimensions mm inch"],
], "n_rows": 2, "n_cols": 4, "density": 1.0, "usable": True}]
r8 = fp.project([], None, tables)
f8 = r8["fields"]
check("表格: 文件编号 → doc_no", f8.get("doc_no", {}).get("value") == "FM-RD-O49", str(f8.get("doc_no")))
check("表格: 版本 A 进 doc_revision（文件版本≠图纸版次）",
      f8.get("doc_revision", {}).get("value") == "A", str(f8.get("doc_revision")))
check("表格: 值里带冒号的（Scale: 1:1）不当人名",
      "drawn_by" not in f8, str(f8.get("drawn_by")))
check("表格: 多词英文（Dimensions mm inch）不当人名",
      "designed_by" not in f8, str(f8.get("designed_by")))

# ===== 中文键后缀命中（图6版次）=====
r9 = fp.project(items(("图6版次", "kv"), ("A", "view_mark")))
check("别名: 中文后缀键（图6版次）不炸", isinstance(r9["fields"], dict),
      str(list(r9["fields"])))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("FIELD_PROJECTION TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
