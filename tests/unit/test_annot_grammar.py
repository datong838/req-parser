# -*- coding: utf-8 -*-
"""标注语法层（annot_grammar）单元回归。

样本全部取自 2026-12-08 批次2 实图（M50 p1/p2、L97 p2）的**图上原文**，
不是构造的。每条样本后面注释"图上长什么样 / 链路原来错成什么"。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import annot_grammar as G  # noqa: E402
_ag = G

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ---------------------------------------------------------------- 1. 形态解析（11 种）

CASES = [
    # (原文, kind, nominal, shape, count, tol_mode, tol_val)
    ("100", "lin", 100.0, None, None, None, None),
    ("100±0.1", "sym", 100.0, None, None, "sym", 0.1),
    ("[11]855 +0.6/-0", "asym", 855.0, None, None, "asym", (0.6, 0.0)),
    ("570.9-0.3", "one", 570.9, None, None, "one", (None, 0.3)),
    ("[1]Ø5.2±0.1", "dia_sym", 5.2, "dia", None, "sym", 0.1),
    ("R5", "rad", 5.0, "rad", None, None, None),
    ("[12]6-Ø7±0.1", "count_dia_sym", 7.0, "dia", 6, "sym", 0.1),
    ("4-7.2±0.1", "count_sym", 7.2, None, 4, "sym", 0.1),
    ("3/8-Ø5.8±0.2", "frac_dia_sym", 5.8, "dia", None, "sym", 0.2),
    ("M6", "thr", 6.0, "thr", None, None, None),
    ("⊕Ø0.4 A B C", "form", 0.4, None, None, None, None),
    ("▽▱0.5", "form", 0.5, None, None, None, None),
    ("A", "datum", None, None, None, None, None),
    ("Ra3.2", "rough", 3.2, None, None, None, None),
    ("6~15", "range", None, None, None, None, None),
    ("45°", "angle", 45.0, None, None, None, None),
    ("C1", "chamfer", 1.0, None, None, None, None),
]

for raw, kind, nom, shape, cnt, mode, tv in CASES:
    p = G.parse(raw)
    ok = p["ok"] and p["kind"] == kind and p["nominal"] == nom \
        and p["shape"] == shape and p["count"] == cnt and p["tol"]["mode"] == mode
    if tv is not None:
        if isinstance(tv, tuple):
            ok = ok and p["tol"]["up"] == tv[0] and p["tol"]["down"] == tv[1]
        else:
            ok = ok and p["tol"]["sym"] == tv
    check("解析 %-18r → %s" % (raw, kind), ok,
          "实得 kind=%s nom=%s shape=%s cnt=%s tol=%s"
          % (p["kind"], p["nominal"], p["shape"], p["count"], p["tol"]))


# ---------------------------------------------------------------- 2. 容器 code 剥离

# `▽10-5.5±0.1` 的 10 是"10 处"，**不能**被当锚点编号吃掉
# （原实现带 rest.startswith("-") 就吃，导致剩下 `-5.5±0.1` 直接 FSM 失败）
p = G.parse("▽10-5.5±0.1")
check("▽10-5.5±0.1 的 10 是处数不是编号",
      p["ok"] and p["count"] == 10 and p["nominal"] == 5.5 and p["anchor"]["code"] is None,
      "code=%s count=%s" % (p["anchor"]["code"], p["count"]))

p = G.parse("▽2-Ø2.4±0.1")
check("▽2-Ø2.4±0.1 的 2 是处数", p["ok"] and p["count"] == 2 and p["nominal"] == 2.4,
      "count=%s nom=%s" % (p["count"], p["nominal"]))

p = G.parse("▽12Ø5.2")
check("▽12Ø5.2 的 12 是编号（紧跟 Ø）",
      p["ok"] and p["anchor"]["code"] == "12" and p["nominal"] == 5.2,
      "code=%s nom=%s" % (p["anchor"]["code"], p["nominal"]))

p = G.parse("[8]4-7.2±0.1")
check("[8]4-7.2±0.1 → code=8 count=4 nom=7.2",
      p["ok"] and p["anchor"]["code"] == "8" and p["count"] == 4 and p["nominal"] == 7.2,
      "code=%s count=%s nom=%s" % (p["anchor"]["code"], p["count"], p["nominal"]))


# ---------------------------------------------------------------- 3. 上下偏差与形位框细节

p = G.parse("▽0.5 +0.3/-0.1")
check("▽0.5 +0.3/-0.1 合成 asym（不是三条散条目）",
      p["ok"] and p["tol"]["mode"] == "asym" and p["tol"]["up"] == 0.3
      and p["tol"]["down"] == 0.1,
      str(p["tol"]))

p = G.parse("⊕Ø0.6 A B C(M)")
check("(M) 挂在最后一个基准 C 上（不是新增第 4 个基准）",
      p["ok"] and p["form"]["datums"] == ["A", "B", "C"]
      and p["form"]["mmc"] == [False, False, True],
      "datums=%s mmc=%s" % (p["form"]["datums"], p["form"]["mmc"]))

p = G.parse("▽[0.7]0.5")
check("▽[0.7]0.5 是非法形态（图上实际没有 0.7，框里只有 0.5）",
      p["ok"] is False,
      "ok=%s kind=%s" % (p["ok"], p["kind"]))


# ---------------------------------------------------------------- 4. 消歧（容器 code 约束）

DISAMB = [
    (["105.2±0.1", "Ø5.2±0.1"], "1", "Ø5.2±0.1"),
    (["176-07±0.1", "6-Ø7±0.1"], "12", "6-Ø7±0.1"),
    # `8/4-7.2±0.1` 现在能被正确剥成 `4-7.2±0.1`（编号8+4处），两条等价，
    # 只要 reconcile 结果解析后与期望同名就算过（不再要求必须选字符串后者）
    (["8/4-7.2±0.1", "4-7.2±0.1"], "8", "4-7.2±0.1"),
    (["4520.1", "4-5.2±0.1"], "3", "4-5.2±0.1"),
    (["1030.1", "10-3.5±0.1"], "9", "10-3.5±0.1"),
    (["2-02.4±0.1", "2-Ø2.4±0.1"], None, "2-Ø2.4±0.1"),
    (["W855", "855+0.6/-0"], None, "855+0.6/-0"),
]
for cands, code, want in DISAMB:
    best, why = G.reconcile(cands, code=code)
    _pb, _pw = G.parse(best or ""), G.parse(want)
    _same = (best == want) or (_pb.get("ok") and _pw.get("ok")
                               and _pb["kind"] == _pw["kind"]
                               and _pb["nominal"] == _pw["nominal"]
                               and _pb["tol"] == _pw["tol"])
    check("消歧 %s code=%s → %s" % (cands, code, want), _same,
          "实得 %r [%s]" % (best, why))


# ---------------------------------------------------------------- 5. 按处聚合

ents = [
    {"token": "[12]", "bbox": [100, 100, 140, 130]},
    {"token": "6-Ø7", "bbox": [145, 105, 240, 135]},
    {"token": "±0.1", "bbox": [245, 108, 300, 135]},
    {"token": "855", "bbox": [900, 400, 960, 430]},
    {"token": "+0.6", "bbox": [965, 398, 1010, 430]},
    {"token": "-0", "bbox": [1012, 428, 1040, 450]},
]
units = G.unit_of(ents, gap=70)
check("按处聚合出 2 个标注单元", len(units) == 2, "实得 %d 个" % len(units))
if len(units) == 2:
    u0 = sorted(units, key=lambda u: u["bbox"][0])[0]
    check("单元1 解析出 count=6 nom=7 dia",
          u0["parsed"] and u0["parsed"]["count"] == 6 and u0["parsed"]["nominal"] == 7.0
          and u0["parsed"]["shape"] == "dia",
          str(u0["parsed"] and (u0["parsed"]["kind"], u0["parsed"]["nominal"])))
    u1 = sorted(units, key=lambda u: u["bbox"][0])[1]
    check("单元2 解析出 855 +0.6/-0",
          u1["parsed"] and u1["parsed"]["nominal"] == 855.0
          and u1["parsed"]["tol"]["mode"] == "asym",
          str(u1["parsed"] and (u1["parsed"]["kind"], u1["parsed"]["nominal"])))


# ---------------------------------------------------------------- 6. 域判定：不该进 dimension 的形态（轮次 17）

# 真实事故：全批 `dimension` 域里有 59 条含中文的技术要求、1 条页码、若干代号，
# 全部不占 review 队列却**进了交付尺寸列表**。根因是本模块的形态守卫只挡了
# `1、`（顿号结尾），没挡 `11、切面垂直`（序号+顿号+文字）。
# 返回 None = 语法判不了，调用方回落 `crosscheck.domain_of`（按形态，含中文必落 other）。
_CASES_NOT_DIM = [
    ("11、切面垂直", "技术要求：序号+顿号+文字"),
    ("5、禁用物质", "技术要求"),
    ("6、零件试验", "技术要求"),
    ("1.未标注公差请参照一般公差", "技术要求（点号）"),
    ("4.端口及加工边缘不可有毛边", "技术要求"),
    ("6.韦伯硬度≥12°", "技术要求含单位符"),
    ("1 of 1", "图幅页码"),
    ("2 of 4", "图幅页码"),
    ("F22D0.6", "材料牌号（字母-数字-字母）"),
    ("1B", "数字+单字母后缀（基准/标记，不是尺寸）"),
]
for _t, _why in _CASES_NOT_DIM:
    _d = _ag.domain_of(_t)
    check("不进 dimension: %r（%s）→ %r" % (_t, _why, _d), _d != "dimension", "got %r" % _d)

# 回归：真尺寸/真形位公差**必须**仍进 dimension 或 form_tol，不许被上面的守卫误杀
_TRUE_DIM = [
    ("583±0.3", "dimension"),
    ("2-Ø6±0.1", "dimension"),
    ("0.4", "dimension"),
    ("40.6", "dimension"),
    ("1186.4±0.5", "dimension"),
    ("24-35±0.2", "dimension"),
    ("C1", "dimension"),          # 倒角，是尺寸
    ("0.2M", "dimension"),        # MMC
]
for _t, _want in _TRUE_DIM:
    _d = _ag.domain_of(_t)
    check("仍是 %s: %r → %r" % (_want, _t, _d), _d == _want, "got %r" % _d)


print("[10] 页码碎片 `of N` 不许进 dimension（轮次 25）")
# 实测事故：`Sheet 2 of 4` 被切成 `of 2`，crosscheck 的 dimension 正则允许「0~2 个字母前缀」，
# `of` 恰好 2 个 → 判 dimension → 放行。契约里 2 条（of 2 / of 4）都是静默错值。
for _t in ("of 2", "of 4", "of 10"):
    check("[10] %r 不进 dimension" % _t, _ag.domain_of(_t) != "dimension",
          "got %r" % _ag.domain_of(_t))
# 回归：真尺寸里的单位词/字母前缀不能被误伤
for _t in ("2-Ø6±0.1", "M6", "C1", "0.2M", "40.6"):
    check("[10] %r 仍正常" % _t, _ag.domain_of(_t) in ("dimension", "form_tol"),
          "got %r" % _ag.domain_of(_t))


print("[11] dup_of 不许存不稳定索引（轮次 25）")
# 实测事故：`dup_of` 存的是 `"#%d" % best`（列表索引），但 crosscheck 之后有 items.sort()，
# 排序后索引全变 → 契约里 6 条 dup_of 指到了自己（`I0087` 的 dup_of 是 `#87`），
# 全部 review_required=False 被静默放行。
_DUP_ITEMS = [
    {"token": "176-07±0.1", "bbox": [858, 1492, 1094, 1540]},   # 形态非法 → 会让位
    {"token": "6-Ø7±0.1", "bbox": [860, 1490, 1090, 1545]},      # 合法且位置重叠
]
_n = _ag.link_same_place(_DUP_ITEMS)
check("[11] 触发一条让位", _n >= 1, True)
check("[11] 存的是对象 id（sort 不变）",
      _DUP_ITEMS[0].get("_dup_objid") == id(_DUP_ITEMS[1]), True)
check("[11] 不存索引（索引也会错位）", "_dup_idx" not in _DUP_ITEMS[0])
check("[11] 不再写不稳定的 dup_of 字符串", "dup_of" not in _DUP_ITEMS[0], True)


# ---------------- [12] 不对称公差下偏差 0 不写负号（2026-12-16 G68 I0062 `3 +2/0` = 3~5） ----------------
print("[12] `3+2/0`：斜杠后的裸 0 是下偏差")
_p = G.parse("3+2/0")
check("[12] 3+2/0 → asym up=2 down=0",
      _p["ok"] and _p["tol"]["mode"] == "asym"
      and _p["tol"]["up"] == 2.0 and _p["tol"]["down"] == 0.0, _p["tol"])
check("[12] 3+2/0 尾巴不再残留 0", (_p.get("tail") or "") == "", _p.get("tail"))
check("[12] 3+2（无斜杠）仍是单边 one", G.parse("3+2")["tol"]["mode"] == "one")
check("[12] 6+0.1/0 → asym", G.parse("6+0.1/0")["tol"] ==
      {"mode": "asym", "sym": None, "up": 0.1, "down": 0.0}, G.parse("6+0.1/0")["tol"])
check("[12] 855+0.6/-0 仍是 asym", G.parse("855+0.6/-0")["tol"]["mode"] == "asym")


# ---------------------------------------------------------------- 汇总

def main():
    ok = sum(1 for _n, c, _d in results if c)
    for n, c, d in results:
        if not c:
            print("  FAIL %s | %s" % (n, d))
    print("ANNOT_GRAMMAR TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
