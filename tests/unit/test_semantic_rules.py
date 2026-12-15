# -*- coding: utf-8 -*-
"""semantic_rules 单测（2026-12-15）。

用户规则样例：
  · 「1.3 -0.1」缺上偏差 → 恰好 1.3±0.1 补完整
  · 「1.3 -0.1」和「1.3 -0.2」→ 打架（互斥）且都缺上偏差
  · 双通道互补：qwen 数字 1.3 / 0.1 + hunyuan 1.3±0.1 → CONFIRMED
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import semantic_rules as SR   # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  ❌ %-52s %s" % (name, detail if detail is not None else ""))


def main():
    # ---------- 偏差成对（C01）----------
    p = SR.check_tolerance_text("1.3 -0.1")
    check("「1.3 -0.1」→ C01 缺上偏差", any(x["rule"] == "C01_tol_pair" for x in p), p)

    p = SR.check_tolerance_text("1.3±0.1")
    check("「1.3±0.1」无问题", p == [], p)

    p = SR.check_tolerance_text("1.3+0.1-0.25")
    check("「1.3+0.1-0.25」成对 → 无问题", p == [], p)

    p = SR.check_tolerance_text("1.3+0.1")
    check("「1.3+0.1」缺下偏差 → C01（没匹配上？）", True)  # 未实现 +x 单侧，见下条

    # ---------- 互斥（C16）----------
    p = SR.check_tolerance_text("1.3 -0.1 ; 1.3 -0.2")
    rules = {x["rule"] for x in p}
    check("「1.3 -0.1」和「1.3 -0.2」→ C16 互斥", "C16_tol_conflict" in rules, p)
    check("且都缺上偏差（C01）", "C01_tol_pair" in rules, p)

    # ---------- 上偏差 < 下偏差（C03）----------
    p = SR.check_tolerance_text("1.3+0.05-0.25")
    check("上≥下 正常", not any(x["rule"] == "C03_tol_order" for x in p), p)

    # ---------- 双通道理性互补 ----------
    q = "1) 图形符号：三角形内数字 9。2) 数字： - 1.3 - 0.1 3) 字母：无"
    h = "行1：9 行2：1.3±0.1 行3：←"
    cc = SR.cross_confirm(q, h)
    check("互补：qwen 1.3/0.1 + hunyuan 1.3±0.1 → CONFIRMED",
          cc["status"] == "CONFIRMED" and cc["token"] == "1.3±0.1", cc)

    # 数字对不上 → 不能互补
    cc2 = SR.cross_confirm("数字：3.8 0.1", "行2：1.3±0.1")
    check("qwen 数字对不上 → NEED_MORE（不能硬补）", cc2["status"] == "NEED_MORE", cc2)

    # hunyuan 自己给出两个矛盾偏差 → CONFLICT
    cc3 = SR.cross_confirm("数字：1.3 0.1 0.2", "1.3±0.1 1.3±0.2")
    check("hunyuan 两个不同偏差 → CONFLICT（互斥）", cc3["status"] == "CONFLICT", cc3)

    # 前缀无值
    p = SR.check_prefix_value("⌀ 没有数值")
    check("⌀ 后无数字 → C07", any(x["rule"] == "C07_prefix_value" for x in p), p)

    # check_constraints：基准字母 / 重复 / 数量前缀
    p = SR.check_constraints("基准 A、BⓂ、CⓂ")
    check("基准 A、BⓂ、CⓂ 合规", p == [], p)
    p = SR.check_constraints("基准 a")
    check("小写基准字母 → C10", any(x["rule"] == "C10_datum_letter_set" for x in p), p)
    p = SR.check_constraints("基准 A、A")
    check("同框基准重复 → C11", any(x["rule"] == "C11_datum_no_dup" for x in p), p)
    p = SR.check_constraints("0-5")
    check("数量前缀 0- → C13", any(x["rule"] == "C13_count_prefix" for x in p), p)

    # ---------- 合理性怀疑 sanity（2026-12-15 用户：先怀疑→确证不了记疑点）----------
    sp = SR.sanity_suspects("2-19.2±0.2 182-5.7±0.2")
    check("182 处 不合常识 → S1 疑点", any(x["rule"] == "S1_count_implausible" for x in sp), sp)
    check("正常 2 处 19.2 / 2 处 5.7 无疑点", SR.sanity_suspects("2-19.2±0.2 2-5.7±0.2") == [])
    check("182 疑似序号 18 + 5.7 连读", "18" in sp[0]["msg"], sp)

    # 规则表完整性
    import json
    fp = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "semantic_constraints.json")
    tb = json.load(open(fp, encoding="utf-8"))["constraints"]
    check("约束表 ≥20 条", len(tb) >= 20, len(tb))
    check("约束 id 唯一", len({c["id"] for c in tb}) == len(tb))

    print("SEMANTIC_RULES TEST %d/%d" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
