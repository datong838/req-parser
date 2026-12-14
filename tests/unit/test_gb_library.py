# -*- coding: utf-8 -*-
"""国标知识库（docs/04-国标知识库）的数据纪律测试。

守的是**知识库能不能被程序信任**，不是"文件在不在"：
- 每条符号必须有截图 + 几何描述 —— 无字符符号只能靠这两样识别
- `never` 只能是「字形误认」（图纸上不存在的写法），不能把有效近似塞进去
  （踩过：`depth.never=["↓"]`，把深度的合理近似当成误认，等于永远认不出深度）
- 同形符号必须显式记 `ambiguity`，否则链路上会把 ⊕ 判成位置度还是同轴度全凭运气
- README 的表格必须与 JSON 条数一致 —— 手写 README 会与数据脱节
- 零丢弃：40 符号 + 37 规约 == 77 条来源档案
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
LIB = os.path.join(ROOT, "docs", "04-国标知识库")

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
    else:
        print("  FAIL %s %s" % (name, info))


def load():
    sym = json.load(open(os.path.join(LIB, "symbols.json"), encoding="utf-8"))
    con = json.load(open(os.path.join(LIB, "conventions.json"), encoding="utf-8"))
    readme = open(os.path.join(LIB, "README.md"), encoding="utf-8").read()
    return sym, con, readme


def main():
    sym, con, readme = load()
    S = sym["symbols"]
    E = con["entries"]

    # ---------- 总账 ----------
    # 2026-12-14 扩容：基础批 40（清点档案已建档、用户已复核）
    #                 + 扩展批 24（GB/T 1182-2018 表2/表3，清点档案尚未建档）
    # 断言按批分开：不能因为扩容就把"零丢弃"的口径搅浑。
    S_basic = {k: v for k, v in S.items() if v.get("confirmed") is True}
    S_ext = {k: v for k, v in S.items() if v.get("confirmed") is not True}
    check("sym_total", len(S) == 64, len(S))
    check("sym_basic", len(S_basic) == 40, len(S_basic))
    check("sym_ext", len(S_ext) == 24, len(S_ext))
    check("dom_dim", sym["domain_index"]["dimension"] == 16, sym["domain_index"])
    check("dom_gt", sym["domain_index"]["geometric_tolerance"] == 19, sym["domain_index"])
    check("dom_st", sym["domain_index"]["surface_texture"] == 5, sym["domain_index"])
    # 零丢弃：来源档案 77 条 = 基础符号 40 + 规约 37（扩展批来自标准正文，不在清点档案里）
    check("no_drop", len(S_basic) + len(E) == 77, (len(S_basic), len(E)))
    # 扩展批必须有原文依据（quote）+ 页码，否则就是"没根据的条目"
    no_quote = [k for k, v in S_ext.items() if not v.get("quote")]
    no_page = [k for k, v in S_ext.items() if not (v.get("source") or {}).get("page")]
    check("ext_has_quote", not no_quote, no_quote)
    check("ext_has_page", not no_page, no_page)

    # ---------- 每条符号：图存在 + 描述非空 + 可溯源 ----------
    # 扩展批没有 figure（清点档案未建档），只查基础批
    missing_fig = [k for k, v in S.items()
                   if v.get("figure")
                   and (not os.path.exists(os.path.join(LIB, v["figure"]))
                        or os.path.getsize(os.path.join(LIB, v["figure"])) < 1024)]
    check("fig_all_exist", not missing_fig, missing_fig)
    # 卡片图必须存在且够大（矢量字符渲染，不该是几十字节的空白图）
    thin = [k for k, v in S.items()
            if v.get("domain") == "geometric_tolerance" and v.get("figure")
            and os.path.getsize(os.path.join(LIB, v["figure"])) < 3000]
    check("gt_card_size", not thin, thin)
    no_geo = [k for k, v in S_basic.items() if not v.get("geometry")]
    check("geo_all_present", not no_geo, no_geo)
    no_std = [k for k, v in S.items() if not v.get("source", {}).get("std")]
    check("source_std_all", not no_std, no_std)
    # 基础批必须有 evidence（指向清点档案的 md）；
    # 扩展批来自标准正文、清点档案尚未建档，所以允许 evidence 为空 ——
    # 但必须带 quote（原文摘录）且标 pending_inventory，否则就是"没根据的条目"。
    no_ev = [k for k, v in S_basic.items() if not v.get("evidence")]
    check("evidence_basic", not no_ev, no_ev)
    bad_ext = [k for k, v in S_ext.items()
               if not v.get("quote") or not v.get("pending_inventory")]
    check("evidence_ext_by_quote", not bad_ext, bad_ext)
    # 图片孤儿：figures/ 下的图都应被引用
    used = {os.path.basename(v["figure"]) for v in S.values() if v.get("figure")}

    on_disk = set(os.listdir(os.path.join(LIB, "figures")))
    check("fig_no_orphan", not (on_disk - used), sorted(on_disk - used))

    # ---------- never 语义：误认 vs 近似 ----------
    # Ø 被 OCR 读成「中」是字形误认，图纸上不存在这种写法 → 必须在 never
    check("dia_never_zhong", "中" in S["dia"]["never"], S["dia"]["never"])
    # 深度：↓ 是合理近似（只是缺上端横线），不能进 never —— 曾错标成误认
    check("depth_not_never_arrow", "↓" not in S["depth"]["never"], S["depth"]["never"])
    check("depth_alias_arrow", "↓" in S["depth"]["aliases"], S["depth"]["aliases"])
    check("depth_shape_check", bool(S["depth"].get("shape_check")), S["depth"].get("shape_check"))

    # ---------- 同形符号必须记歧义 ----------
    for k in ("gt_position", "gt_coaxiality"):
        check("amb_" + k, bool(S[k].get("ambiguity")), S[k].get("ambiguity"))
    # 标准表1 实际字形（用户按原表核对过）：
    #   位置度 ⌖（十字穿出圆周）／同心度 ◎ ／同轴度 ◎（与同心度同形）
    check("pos_glyph", S["gt_position"]["canonical"] == "⌖", S["gt_position"]["canonical"])
    check("conc_glyph", S["gt_concentricity"]["canonical"] == "◎", S["gt_concentricity"]["canonical"])
    check("coax_glyph", S["gt_coaxiality"]["canonical"] == "◎", S["gt_coaxiality"]["canonical"])
    # 同心度与同轴度必须同形 —— 这正是它们难分的根源，写进断言防止将来被"优化"掉
    check("conc_coax_same_glyph",
          S["gt_concentricity"]["canonical"] == S["gt_coaxiality"]["canonical"], None)
    check("slope_amb", bool(S["slope"].get("ambiguity")), None)

    # ---------- 1182 轮廓度：同形关联 + 条款待核 ----------
    trio = ["gt_profile_line_form", "gt_profile_line_orientation", "gt_profile_line_location"]
    check("profile_line_3x", all(k in S for k in trio), [k for k in trio if k not in S])
    for k in ("gt_profile_line_orientation", "gt_profile_line_location",
              "gt_profile_surface_orientation", "gt_profile_surface_location"):
        check("same_shape_" + k, bool(S[k].get("same_shape_as")), S[k].get("same_shape_as"))
    # 条款号交错的 4 条必须带 clause_note（不许默默留个可能错的号）
    noted = [k for k, v in S.items() if v.get("clause_note")]
    check("clause_note_4", len(noted) == 4, noted)

    # ---------- 规约库 ----------
    check("con_total", len(E) == 37, len(E))
    check("con_std_20", len(con["standards"]) == 20, len(con["standards"]))
    # 1800.1 页码已实测修正（档案原写条款页 p14-16）
    check("1800_page_fixed", E["1800_1_g01"]["pages"] == [20, 21], E["1800_1_g01"]["pages"])
    check("1800_page_kept", E["1800_1_g01"].get("pages_in_dossier") == [14, 15, 16],
          E["1800_1_g01"].get("pages_in_dossier"))
    no_sum = [k for k, v in E.items() if not v.get("summary")]
    check("con_summary_all", not no_sum, no_sum)

    # ---------- 数值表：1800.1 表1 ----------
    itp = os.path.join(LIB, "tables", "it_tolerance.json")
    it = json.load(open(itp, encoding="utf-8"))
    check("it_rows_13", len(it["rows"]) == 13, len(it["rows"]))
    check("it_levels_20", len(it["levels"]) == 20, len(it["levels"]))
    # 锚点：Φ20 属 18~30 段，IT7=21μm 必须对得上（图纸 +0.021 全靠这个）
    check("it_anchor_20", it["rows"]["18~30"]["IT7"] == 21, it["rows"]["18~30"]["IT7"])
    # 统一 μm 后每行严格递增（IT01~IT11 是 μm，IT12~IT18 是 mm）
    bad_it = []
    for k, v in it["rows"].items():
        seq = [v[l] * 1000 if i >= 13 else v[l] for i, l in enumerate(it["levels"])]
        if any(not (a < b) for a, b in zip(seq, seq[1:])):
            bad_it.append(k)
    check("it_monotonic", not bad_it, bad_it)
    # p21 未交付但原始 token 必须留痕（不许悄悄丢数据）
    check("it_p21_tokens_kept",
          os.path.exists(os.path.join(LIB, "tables", "_p21_raw_tokens.json")), None)
    check("it_p21_declared", "page21_status" in it, None)

    # ---------- 螺纹标记：4459.1 表A1 ----------
    tmr = json.load(open(os.path.join(LIB, "tables", "thread_marks.json"), encoding="utf-8"))
    check("tm_10", len(tmr["marks"]) == 10, len(tmr["marks"]))
    check("tm_codes", tmr["codes"] == ["M", "S", "Tr", "B", "ZM", "NPT", "G", "R", "Rc", "Rp"],
          tmr["codes"])
    # 代号与类别不许错配（客户图 3/8 这类写法要靠它反查）
    check("tm_M", tmr["marks"]["M"]["cn_name"] == "普通螺纹", tmr["marks"]["M"]["cn_name"])
    check("tm_Tr", tmr["marks"]["Tr"]["cn_name"] == "梯形螺纹", tmr["marks"]["Tr"]["cn_name"])
    # 两源都不可靠的条目必须留空，不许拿噪声充数
    rc = tmr["marks"]["Rc"]
    check("tm_Rc_blank", rc.get("example") is None and rc.get("ocr_failed") is True, rc.get("example"))
    # 每条都要能回溯到 OCR 行号
    no_raw = [k for k, v in tmr["marks"].items() if not v.get("raw_ocr_rows")]
    check("tm_traceable", not no_raw, no_raw)

    # ---------- 规约：用户 2026-12-13 人工复核页号 ----------
    con = json.load(open(os.path.join(LIB, "conventions.json"), encoding="utf-8"))
    E2 = con["entries"]
    # 36 条确认，B02 待定（条目本身不成立：4459.7 无「标记」章）
    check("con_confirmed", sum(1 for e in E2.values() if e.get("confirmed")) == 36,
          sum(1 for e in E2.values() if e.get("confirmed")))
    # 复核改动必须留痕：改过的条目要有 pages_auto
    changed = [k for k, e in E2.items() if e.get("pages_source")]
    check("con_review_traced", len(changed) >= 25, len(changed))
    check("con_pages_auto_kept", all("pages_auto" in E2[k] for k in changed), None)
    # 抽查三条用户纠正的（我原值是把前言页算成正文起点）
    check("con_k02_fixed", E2["4458_6_k02"]["pages"] == [14, 15, 16, 17, 18], E2["4458_6_k02"]["pages"])
    check("con_n01_fixed", E2["15754_n01"]["pages"] == [7, 8, 9, 10], E2["15754_n01"]["pages"])
    check("con_l01_fixed", E2["4457_2_l01"]["pages"] == [4, 5], E2["4457_2_l01"]["pages"])
    check("con_b02_problem", E2["4459_7_b02"].get("problem") is not None, None)

    # ---------- 条款库：23 份 / 941 条 ----------
    cl = json.load(open(os.path.join(LIB, "clauses_index.json"), encoding="utf-8"))
    check("cl_23", cl["count"] == 23, cl["count"])
    check("cl_total", cl["total_clauses"] >= 900, cl["total_clauses"])
    # 条款质量必须逐份标注，且三档加起来等于总数（不许有"没标注就混过去"的）
    cq = cl["clause_quality"]
    check("cl_quality_sum",
          cq["份数"]["good"] + cq["份数"]["low"] + cq["份数"]["void"] == cl["count"],
          cq["份数"])
    check("cl_quality_clauses_sum",
          sum(cq["条款数"].values()) == cl["total_clauses"], cq["条款数"])
    # 真可用的条款数远小于总数 —— 这个数字必须体现在索引里，防止拿总数充数
    check("cl_good_lt_total", cq["条款数"]["good"] < cl["total_clauses"], cq["条款数"]["good"])
    # 每份都要有 clause_quality 与 dup_ratio
    miss_q = [v["std"] for v in cl["standards"].values() if not v.get("clause_quality")]
    check("cl_all_graded", not miss_q, miss_q)
    # 每份都必须有质量等级，不许有"没标注就混进去"的
    noq = [v["std"] for v in cl["standards"].values() if not v.get("extraction_quality")]
    check("cl_all_quality_tagged", not noq, noq)
    # OCR 的 3 份必须标 low（版面被打乱，条款号可能有残留误判）
    check("cl_low_3", cl["quality_low"] == 3, cl["quality_low"])
    check("cl_1182_low", any("1182" in s for s in cl["low_standards"]), cl["low_standards"])
    # 用户 2026-12-13 逐条复核后的状态
    imported_review = False
    # 条款库仍是机器切的，未复核（符号与规约已复核，条款库没有）
    check("cl_unconfirmed", all(v.get("confirmed") == 0 for v in cl["standards"].values()), None)
    # 条款文件都在
    miss_cl = [v["file"] for v in cl["standards"].values()
               if not os.path.exists(os.path.join(LIB, "clauses", v["file"]))]
    check("cl_files_exist", not miss_cl, miss_cl)

    # ---------- 页级索引（条款切不准的兜底） ----------
    pg = json.load(open(os.path.join(LIB, "pages", "_index.json"), encoding="utf-8"))
    check("pg_23", pg["count"] == 23, pg["count"])
    check("pg_records", pg["total_records"] >= 480, pg["total_records"])
    # 每份都要有记录文件
    miss_pg = [x["std"] for x in pg["standards"]
               if not os.path.exists(os.path.join(LIB, "pages",
                   re.sub(r"[^\d]+", "", x["std"].replace("GB/T", "")) + ".json"))]
    check("pg_files", not miss_pg, miss_pg)
    # 页级索引必须覆盖条款库标废的那几份（否则兜底没兜住）
    void_std = {v["std"] for v in cl["standards"].values() if v["clause_quality"] == "void"}
    pg_std = {x["std"] for x in pg["standards"]}
    check("pg_covers_void", void_std <= pg_std, void_std - pg_std)

    # ---------- README 与 JSON 不许脱节 ----------
    check("readme_symbols_40", readme.count("| `figures/") == 40, readme.count("| `figures/"))
    # 每条规约编号都要在 README 里出现
    miss = [v["code"] for v in E.values() if ("`%s`" % v["code"]) not in readme]
    check("readme_has_all_codes", not miss, miss)
    check("readme_confirmed_note", "confirmed: false" in readme, None)
    check("readme_clauses", "条款库" in readme, None)
    check("readme_clause_quality", "不可用于检索" in readme, None)
    check("readme_governance", "怎么治理" in readme, None)

    print("GB_LIB TEST %d/%d" % (n_ok, n_all))
    return 0 if n_ok == n_all else 1


if __name__ == "__main__":
    sys.exit(main())
