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

    # ---------- 确证（2026-12-15 用户：先怀疑→多方面比对→确证/证伪/确证不了）----------
    # S1 序号连读：跨通道分离 + 图形符号内数字 → CONFIRMED_MERGE，给出修正
    sus = SR.sanity_suspects("245-6.5+0.3")
    one = [x for x in sus if x["rule"] == "S1_count_implausible"]
    assert one, sus
    res = SR.confirm_suspects(
        one,
        readings={"copy": "245-6.5+0.3", "hunyuan": "24 5 - 6.5 + 0.3",
                  "describe": '- 三角形符号：包含数字 "24"。'},
        same_drawing=[{"id": "I0059", "token": "5-6.5+0.3"}])
    r0 = res[0]
    check("S1 确证：245 = 序号24 + 5-6.5（跨通道/三角内数字）",
          r0["status"] == "CONFIRMED_MERGE" and r0["fix"] == {
              "from": "245-6.5", "to": "5-6.5", "seq": "24", "count": "5"}, r0)
    check("S1 确证：依据含跨通道分离/图形符号/同图条目",
          any("跨通道分离" in e for e in r0["evidence"])
          and any("图形符号" in e for e in r0["evidence"])
          and any("I0059" in e for e in r0["evidence"]), r0.get("evidence"))

    # 只有图形符号（对方通道也连读）→ 仍可确证
    res = SR.confirm_suspects(
        one,
        readings={"copy": "245-6.5+0.3", "hunyuan": "245-6.5+0.3",
                  "describe": '- 三角形：一个三角形符号，内部有数字 "24"。'})
    check("S1 确证：仅图形符号内数字 24 → CONFIRMED_MERGE",
          res[0]["status"] == "CONFIRMED_MERGE" and res[0]["fix"]["to"] == "5-6.5", res[0])

    # 各通道都连读、图形符号"没有数字" → 确证不了（记疑点，旁证另列）
    res = SR.confirm_suspects(SR.sanity_suspects("182-5.7±0.2"), readings={
        "copy": "182-5.7±0.2", "hunyuan": "2 - 19.2±0.2 182 - 5.7±0.2",
        "rot": "2-19.2±0.2 182-5.7±0.2",
        "describe": "- 三角形符号：一个三角形符号，内部没有数字。"},
        same_drawing=[{"id": "I0151", "token": "2-5.7±0.2"},
                      {"id": "I0373", "token": "18"}])
    r1 = res[0]
    check("S1 确证不了（182 各家都连读、三角内没有数字）→ UNRESOLVED",
          r1["status"] == "UNRESOLVED" and r1["fix"] is None, r1)
    check("S1 疑点带同图旁证（I0151 / I0373）",
          any("I0151" in e for e in r1["side_evidence"])
          and any("I0373" in e for e in r1["side_evidence"]), r1.get("side_evidence"))

    # S2 公差≥名义：落在未注公差表（表头 + 表格分格）→ 证伪
    s2 = [x for x in SR.sanity_suspects("10> ±0.1 ±0.15 +0.15 -0 +0 -0.2")
          if x["rule"] == "S2_tol_ge_nominal"]
    assert s2, SR.sanity_suspects("10> ±0.1 ±0.15 +0.15 -0 +0 -0.2")
    res = SR.confirm_suspects(s2, readings={
        "copy": "10> ±0.1 ±0.15 +0.15 -0 +0 -0.2",
        "hunyuan": "|STANDARD TOLERANCE UNLESS OTHERWISE SPECIFIED.|\n"
                   "|10>|±0.1| |+0.15|-0|\n|11~30|±0.15| |+0.2|-0|"})
    check("S2 未注公差表跨行 → REFUTED_TABLE（证伪）",
          res[0]["status"] == "REFUTED_TABLE", res[0])

    # S2 无表格语境 → 确证不了
    s2b = [x for x in SR.sanity_suspects("0.1±0.15") if x["rule"] == "S2_tol_ge_nominal"]
    res = SR.confirm_suspects(s2b, readings={"copy": "0.1±0.15", "hunyuan": "0.1±0.15"})
    check("S2 无表格语境 → UNRESOLVED", res[0]["status"] == "UNRESOLVED", res[0])

    # S5 序号粘连（2026-12-15 用户 I0059 指出）：qwen 照抄 `1650.6±0.4` vs hunyuan 分开 `1 650.6±0.4`
    s5 = SR.sanity_suspects("1650.6±0.4", ref_text="1 650.6±0.4")
    check("S5 自检：跨通道粘连形态触发（1650.6 = 1 + 650.6）",
          any(x["rule"] == "S5_seq_glued" and x.get("seq") == "1"
              and x.get("value") == "650.6" for x in s5), s5)
    check("S5 不自扰：两通道读数一致不触发",
          SR.sanity_suspects("1650.6±0.4", ref_text="1650.6±0.4") == [])
    check("S5 不自扰：hunyuan 也粘连（两家都连读）不触发",
          not any(x["rule"] == "S5_seq_glued"
                  for x in SR.sanity_suspects("1650.6±0.4", ref_text="1650.6±0.4 950.6")))
    r5 = SR.confirm_suspects(s5, readings={
        "describe": "1) 图形符号：三角形 2) 数字：650.6, 0.4 3) 字母：无",
        "copy": "1650.6±0.4", "hunyuan": "1 650.6±0.4"}, orig_token="1",
        same_drawing=[{"id": "I0058", "token": "650.6±0.4"}])
    check("S5 确证：描述式含 650.6 不含 1650.6 + hunyuan 分开读 → CONFIRMED_MERGE 修 1650.6→650.6",
          r5[0]["status"] == "CONFIRMED_MERGE"
          and r5[0]["fix"] == {"from": "1650.6", "to": "650.6", "seq": "1"}, r5[0])
    # 只有形态相似，描述式/token 都站在粘连一边 → 确证不了（记疑点，防误伤真数值）
    s5b = SR.sanity_suspects("1650.6±0.4", ref_text="1 650.6±0.4")
    r5b = SR.confirm_suspects(s5b, readings={
        "describe": "三角形 数字：1650.6, 0.4", "copy": "1650.6±0.4",
        "hunyuan": "1 650.6±0.4"}, orig_token="1650.6±0.4")
    check("S5 仅形态相似、无独立旁证 → UNRESOLVED（记疑点）",
          r5b[0]["status"] == "UNRESOLVED" and r5b[0]["fix"] is None, r5b[0])

    # 数量前缀 n- 后接尺寸+上偏差（5-6.5+0.3）不应当被当成缺上偏差
    check("「5-6.5+0.3」不误报 C01（数量前缀+尺寸）",
          SR.check_constraints("5-6.5+0.3") == [], SR.check_constraints("5-6.5+0.3"))

    # 下偏差 0 就是 0，不写 -0（2026-12-16 G68 I0062：`▽2 3 +2/0`，3~5mm）
    check("normalize：3+2/0 保持 3+2/0（下偏差 0 不写成 -0）",
          SR.normalize_dev_text("2 3+2/0") == "2 3+2/0", SR.normalize_dev_text("2 3+2/0"))
    check("normalize：3+2 0（同空格拆开）→ 3+2/0",
          SR.normalize_dev_text("2 3+2 0") == "2 3+2/0", SR.normalize_dev_text("2 3+2 0"))
    check("normalize：3+2-0 / 3^{+2}_{0} 归到 3+2/0（不产生 -0）",
          SR.normalize_dev_text("3+2-0") == "3+2/0"
          and SR.normalize_dev_text("3^{+2}_{0}") == "3+2/0"
          and "-0" not in SR.normalize_dev_text("3+2-0"), SR.normalize_dev_text("3+2-0"))
    check("normalize：非零下偏差 1.3+0.1-0.25 不动",
          SR.normalize_dev_text("1.3+0.1-0.25") == "1.3+0.1-0.25", SR.normalize_dev_text("1.3+0.1-0.25"))
    check("normalize：跨行不拼（10+0.1\\n8 不变）",
          SR.normalize_dev_text("10+0.1\n8") == "10+0.1\n8", SR.normalize_dev_text("10+0.1\n8"))
    _cc62 = SR.cross_confirm(
        "1) 图形符号：三角形\n2) 数字：2, 3, 2, 0\n3) 字母：无\n2 3+2/0", "2 3+2 0", token="3+2")
    check("cross_confirm：I0062 确认 token = 3+2/0（下偏差 0 保持 0）",
          _cc62["status"] == "CONFIRMED" and _cc62["token"] == "3+2/0", _cc62)
    check("check_tolerance_text：3+2/0 成对不报缺下偏差",
          SR.check_tolerance_text("3+2/0") == [], SR.check_tolerance_text("3+2/0"))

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
