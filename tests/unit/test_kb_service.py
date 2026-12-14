# -*- coding: utf-8 -*-
"""国标知识库服务单测。"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from kb import KB, KBError  # noqa: E402

FAILS = []


def check(name, cond, detail=None):
    if not cond:
        FAILS.append((name, detail))
        print("  FAIL %s %s" % (name, detail))


def main():
    kb = KB()

    # ---- 符号 ----
    print("[符号]")
    r = kb.symbol("Φ")
    check("sym_alias", r and r[0]["cn_name"] == "直径", r and r[0]["cn_name"])
    check("sym_canonical", kb.symbol("⌀") and kb.symbol("⌀")[0]["cn_name"] == "直径", None)
    check("sym_cn", kb.symbol("位置度") and kb.symbol("位置度")[0]["canonical"] == "⌖",
          kb.symbol("位置度")[0]["canonical"] if kb.symbol("位置度") else None)
    # 2026-12-14 知识库扩容：基础批 40（已复核）+ 扩展批 24（1182 表2/表3，待复核）。
    # 断言按批分组，不是简单放宽容差 —— 扩展批必须带 quote（原文依据），见 test_gb_library。
    _all = kb.symbols()                       # 返回 list（每项含 key）
    _basic = [v for v in _all if v.get("confirmed") is True]
    _ext = [v for v in _all if v.get("confirmed") is not True]
    check("sym_total", len(_all) == 64, len(_all))
    check("sym_basic", len(_basic) == 40, len(_basic))
    check("sym_ext", len(_ext) == 24, len(_ext))
    # 2026-12-14 修正：我补的 24 条（表2/表3）domain 全写成 geometric_tolerance 是错的 ——
    # 基准字母 A/B/C/D、修饰符 M/L/R、标识符 UF/ACS 都不是「形位公差种类」，
    # 混进去会让 annot_grammar 把 `A`/`C`/`R` 认成形位符号（单测抓到）。
    # 现在按 group 分回 element_id / modifier / reference，形位公差只剩国标表1 的 19 条。
    check("sym_domain", len(kb.symbols("geometric_tolerance")) == 19,
          len(kb.symbols("geometric_tolerance")))
    check("sym_miss", kb.symbol("不存在的东西") == [], None)

    # ---- 螺纹 ----
    print("[螺纹]")
    t = kb.thread("M20×2LH—6H")
    check("thr_M", t["code"] == "M" and t["size"] == "20" and t["pitch"] == "2"
          and t["lh"] is True and t["tol_class"] == "6H", t)
    # 分数规格必须完整取到，不能被吃成 "1"
    check("thr_G_frac", kb.thread("G1/2")["size"] == "1/2", kb.thread("G1/2")["size"])
    check("thr_NPT_frac", kb.thread("NPT3/8-LH")["size"] == "3/8", None)
    check("thr_Rc_half", kb.thread("Rc1½")["size"] == "1½", kb.thread("Rc1½")["size"])
    check("thr_Tr", kb.thread("Tr40×7")["code"] == "Tr", None)
    check("thr_bad", kb.thread("这不是螺纹") is None, None)
    check("thr_codes", len(kb.thread_codes()) == 10, len(kb.thread_codes()))

    # ---- IT ----
    print("[IT]")
    check("it_20_7", kb.it(20, "IT7")["um"] == 21, kb.it(20, "IT7")["um"])
    check("it_1_5", kb.it(1.5, "IT7")["segment"] == "—~3", kb.it(1.5, "IT7")["segment"])
    check("it_400", kb.it(400, "IT7")["um"] == 57, kb.it(400, "IT7")["um"])
    # IT12 之后原表单位是 mm，必须换算成 μm
    check("it_unit_mm", kb.it(20, "IT12")["raw_unit"] == "mm"
          and kb.it(20, "IT12")["um"] == 210, kb.it(20, "IT12"))
    try:
        kb.it(600, "IT7"); ok = False
    except KBError:
        ok = True
    check("it_out_of_range", ok, None)
    try:
        kb.it(20, "IT99"); ok = False
    except KBError:
        ok = True
    check("it_bad_grade", ok, None)

    # ---- 未注公差 GB/T 1804 ----
    print("[未注公差]")
    # 逐格对照标准值（4 个等级 × 关键尺寸段）
    check("gt1804_20m", kb.general_tol(20, "m")["deviation"] == "±0.2",
          kb.general_tol(20, "m"))
    check("gt1804_20f", kb.general_tol(20, "f")["deviation"] == "±0.1", None)
    check("gt1804_2m", kb.general_tol(2, "m")["deviation"] == "±0.1", None)
    check("gt1804_500c", kb.general_tol(500, "c")["deviation"] == "±2", None)
    check("gt1804_1500m", kb.general_tol(1500, "m")["deviation"] == "±1.2", None)
    check("gt1804_3500m", kb.general_tol(3500, "m")["deviation"] == "±2", None)
    # 2000~4000 段 f/v 标准是「—」，必须返回 None 而不是编一个数
    check("gt1804_dash", kb.general_tol(3000, "v")["deviation"] is None, None)
    # 中文等级名也认
    check("gt1804_cn", kb.general_tol(20, "中等")["deviation"] == "±0.2", None)

    # ---- 规约 ----
    print("[规约]")
    check("conv_n01", kb.convention("N01")["pages"] == [7, 8, 9, 10],
          kb.convention("N01")["pages"])
    check("conv_count", len(kb.conventions()) == 37, len(kb.conventions()))
    check("conv_by_std", len(kb.conventions("4458.6")) >= 2, len(kb.conventions("4458.6")))

    # ---- 条款 ----
    print("[条款]")
    cs = kb.clause("4458.4", "4.1")
    check("cl_41", cs and cs[0]["title"] == "尺寸界线", cs[0]["title"] if cs else None)
    # 标废的标准必须拒绝，并提示改用页级
    try:
        kb.clause("1800.1", "4"); ok = False
    except KBError as e:
        ok = "页级" in str(e)
    check("cl_void_rejected", ok, None)

    # ---- 页级 ----
    print("[页级]")
    p = kb.page("4458.6", 14)
    check("pg_14", p and p[0]["page"] == 14, p)
    check("pg_has_clauses", p and "7.2" in p[0]["clauses_on_page"], p and p[0]["clauses_on_page"])
    check("pg_all", len(kb.page("1182")) == 132, len(kb.page("1182")))

    # ---- 检索 ----
    print("[检索]")
    hits = kb.search("位置度")
    check("se_hit", hits and any(h["kind"] == "symbol" for h in hits), len(hits))
    check("se_clause", any(h["kind"] == "clause" for h in kb.search("公差")), None)
    # 检索不许把标废的条款库带出来
    bad = [h for h in kb.search("公差", limit=200) if h["kind"] == "clause"
           and "1800.1" in h["id"]]
    check("se_skip_void", not bad, bad[:2])

    print("\nKB TEST %d/%d" % (33 - len(FAILS), 33))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
