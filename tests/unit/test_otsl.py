# -*- coding: utf-8 -*-
"""test_otsl.py — OTSL 表格结构解析（L3 的结构出口）。

覆盖的每一条都来自 2026-12-02 的真实实测，不是构造出来的"应该"：
  - 真实 BOM 明细表（5 列 × 7 行）→ HTML / records 正确，料号与零件对得上
  - 与官方 `otsl2html.convert_otsl_to_html` **逐字节对拍**（外部仓在才跑）
  - 并格三种（右并 / 下并 / 二维并）
  - 空表 ≠ 空输出：非表格页被硬凑出的全空结构必须判 ok=False
  - `NULL` 是弃权，不是内容
  - layout 输出（<box:>/<label:>）必须被判出来，不能混进三票
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import otsl     # noqa: E402
import vlm_parse as vp  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
ok = 0
alln = 0


def check(name, cond, detail=""):
    global ok, alln
    alln += 1
    if cond:
        ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, detail))


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


print("[1] 真实 BOM 明细表（tests/fixtures/teleocr_bom_table.otsl.txt）")
bom = fixture("teleocr_bom_table.otsl.txt")
r = otsl.parse(bom)
check("判为有效表格", r["ok"] is True, r.get("reason"))
check("7 行 × 5 列", (r["n_rows"], r["n_cols"]) == (7, 5),
      "%s×%s" % (r["n_rows"], r["n_cols"]))
check("有效单元格 35", r["cells"] == 35, str(r["cells"]))
check("无并格", r["spans"] == [], str(r["spans"]))
recs, why = otsl.to_records(r["grid"])
check("转 6 条记录（表头 + 6 行数据）", len(recs) == 6, "%d 条 / %s" % (len(recs), why))
check("表头是 No./零件名称/材质/料号/数量",
      list(recs[0]) == ["No.", "零件名称", "材质", "料号", "数量"], str(list(recs[0])))
# 这条是重点：结构化的价值就在于"料号归属哪个零件"这个关系不能丢
check("第 1 行料号与零件对得上",
      recs[0]["零件名称"] == "外管(L)" and recs[0]["料号"] == "26111A00265-",
      str(recs[0]))
check("第 2 行料号不同（同零件名但不同件号，属合法重复）",
      recs[1]["零件名称"] == recs[2]["零件名称"]
      and recs[1]["料号"] != recs[2]["料号"], "%s / %s" % (recs[1]["料号"], recs[2]["料号"]))
check("HTML 含 7 个 <tr>", r["html"].count("<tr>") == 7, str(r["html"].count("<tr>")))
check("HTML 含 35 个 <td>", r["html"].count("<td>") == 35, str(r["html"].count("<td>")))

print("[2] 并格三种")
c1 = otsl.parse("<fcel>合并表头<lcel><fcel>B<nl><fcel>A1<fcel>A2<fcel>B1<nl>")
check("右并 colspan=2", (0, 0, 1, 2) in c1["spans"], str(c1["spans"]))
check("右并后 grid 覆盖第 2 列", c1["grid"][0][1] == "合并表头", str(c1["grid"][0]))
r1 = otsl.parse("<fcel>A<fcel>B<nl><ucel><fcel>C<nl>")
check("下并 rowspan=2", (0, 0, 2, 1) in r1["spans"], str(r1["spans"]))
check("下并后 grid 第 2 行同列为 A", r1["grid"][1][0] == "A", str(r1["grid"]))
x1 = otsl.parse("<fcel>二并<xcel><fcel>Z<nl><ucel><ucel><fcel>W<nl>")
check("二维并 rowspan=2 且 colspan=2", (0, 0, 2, 2) in x1["spans"], str(x1["spans"]))
# 反例：本行第 1 格是新 <fcel> 而不是 <ucel>，就不该纵向合并——
# 判据看的是**下一行的同列标签**，不是"看起来像并格"
x2 = otsl.parse("<fcel>二并<xcel><fcel>Z<nl><fcel>W<nl>")
check("下行同列是新格则不纵向合并", x2["spans"] == [(0, 0, 1, 2)], str(x2["spans"]))

print("[3] 空表 ≠ 空输出（非表格页被硬凑结构）")
emp = otsl.parse(fixture("teleocr_empty_table.otsl.txt"))
check("判 ok=False", emp["ok"] is False, str(emp))
check("原因写明『全空表』", "全空表" in emp["reason"], emp["reason"])
check("仍回填行列数便于诊断", (emp["n_rows"], emp["n_cols"]) == (1, 7),
      "%s×%s" % (emp["n_rows"], emp["n_cols"]))
check("不产出 html（避免下游误以为有表）", emp["html"] == "", emp["html"][:60])

print("[4] 弃权 / 版面输出 / 非表格文本")
check("NULL 判弃权", vp.is_abstain("NULL") and vp.is_abstain(" null \n"))
# 2026-12-07 换代：NULL 是引擎如实表态 → 显性 unknown token，不静默丢弃
check("NULL 产出显性 unknown token", vp.parse_teleocr("NULL") == ["unknown"],
      str(vp.parse_teleocr("NULL")))
check("空串不产出 token", vp.parse_teleocr("") == [])
lay = fixture("teleocr_layout.txt")
check("layout 输出被识别", vp.is_layout_output(lay))
check("layout 不进三票", vp.parse_teleocr(lay) == [], str(vp.parse_teleocr(lay))[:80])
sl = vp.structured(lay)
check("structured 对 layout 给原因", sl["layout"] is True and "prompt" in sl["reason"],
      sl["reason"])
check("structured 对 NULL 判弃权", vp.structured("NULL")["abstain"] is True)
check("普通文本不当表格", otsl.parse("这是一段没有表格的说明文字")["ok"] is False)

print("[5] 与官方实现逐字节对拍")
OFF = os.path.join(os.environ.get("REQ_PARSER_OCR_ROOT",
                                  "D:/work/projects/ocr"),
                   "TeleOCR", "TeleOCR", "vlm_utils", "post_process", "otsl2html.py")
if os.path.exists(OFF):
    spec = importlib.util.spec_from_file_location("off_otsl", OFF)
    off = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(off)
    cases = {
        "真实 BOM": bom,
        "右并": "<fcel>合并表头<lcel><fcel>B<nl><fcel>A1<fcel>A2<fcel>B1<nl>",
        "下并": "<fcel>A<fcel>B<nl><ucel><fcel>C<nl>",
        "二维并": "<fcel>二并<xcel><fcel>Z<nl><ucel><ucel><fcel>W<nl>",
        "普通": "<fcel>A<fcel>B<nl><fcel>1<fcel>2<nl>",
    }
    for k, v in cases.items():
        mine = otsl.parse(v)["html"]
        ref = off.convert_otsl_to_html(v)
        check("对拍一致：%s" % k, mine == ref,
              "\n     mine=%s\n     ref =%s" % (mine[:120], ref[:120]))
else:
    print("  ⏭  官方仓不在，跳过对拍（设 REQ_PARSER_OCR_ROOT 可启用）")

print("[6] to_records 边界")
recs2, why2 = otsl.to_records([["A", "A", ""], ["1", "2", "3"]])
check("重名表头不静默覆盖", list(recs2[0]) == ["A", "A_2", "col3"], str(list(recs2[0])))
check("空表头补 colN", why2 == "" and "col3" in recs2[0], str(recs2[0]))
check("行数不足返回原因", otsl.to_records([["A"]])[1] != "")

print("\nOTSL TEST %d/%d" % (ok, alln))
sys.exit(0 if ok == alln else 1)
