# -*- coding: utf-8 -*-
"""知识库服务 + 语义解释层单测。

覆盖：
  ① 加载：三张表都进内存，规模对得上
  ② 单例：反复取是同一对象，不重复加载
  ③ explain 的关键用例（每条都能追到国标出处）
  ④ 形位框结构拆解（GB/T 1182 表2/表3 语法）
  ⑤ 不编造：查不到的标 unknown，不硬凑
  ⑥ 兼容层：src/semantics.py 转发到 kb 服务
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import kb as KB                        # noqa: E402
import semantics as SEM                # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  ❌ %-42s %s" % (name, detail if detail is not None else ""))


def main():
    k = KB.get_kb()

    # ---------- ① 加载 ----------
    st = k.stats()
    check("symbols 加载", st["symbols"] == 64, st["symbols"])
    check("conventions 加载", st["conventions"] == 37, st["conventions"])
    check("reserve 加载", st["reserve"] == 108, st["reserve"])
    check("总条目 209", st["total"] == 209, st["total"])
    # 三张表都要真读进来（不是空壳）
    check("symbols 非空", len(k.symbols()) == 64, len(k.symbols()))
    check("conventions 有条目", all(hasattr(k, x) for x in ("convention", "symbol")))

    # ---------- ② 单例 ----------
    check("单例同一对象", KB.get_kb() is KB.get_kb())
    check("单例不重复加载", KB.get_kb() is k)

    # ---------- ③ explain 关键用例 ----------
    cases = [
        ("▽1 650.6±0.4", "表面结构标注"),
        ("▽", "表面结构标注"),
        ("▽6.3", "表面结构标注"),
        ("⊕0.8 A B(M) C(M)", "形位公差框"),
        ("⊕Ø0.5 A B C D(M)", "形位公差框"),
        ("⌀28±0.2", "带公差的尺寸"),
        ("3-∅2.6±0.1", "带公差的尺寸"),
        ("855±0.5", "带公差的尺寸"),
        ("C1", "倒角标注"),
        ("C2", "倒角标注"),
        ("R23", "半径标注"),
        ("A", "基准记号"),
        ("AB", "基准记号"),
        ("10", "孤立数字"),
        ("28", "孤立数字"),
    ]
    for tok, want in cases:
        got = k.explain(tok)["kind"]
        check("kind %-18r" % tok, got == want, got)

    # ---------- ③b 关键语义细节 ----------
    r = k.explain("▽1 650.6±0.4")
    check("▽ 归表面结构（不是焊接）", "表面结构" in r["explain"] and "不是焊接" in r["explain"], r["explain"][:50])
    check("▽ 提到 a~e 注写位置", "a~e" in r["explain"], r["explain"][:60])

    r = k.explain("⌀28±0.2")
    check("⌀ 名义值取 28", any(p["raw"] == "28" and p["role"] == "nominal" for p in r["parts"]), r["parts"])
    r = k.explain("3-∅2.6±0.1")
    check("3-∅2.6 名义值取 2.6（不是 3）",
          any(p["raw"] == "2.6" and p["role"] == "nominal" for p in r["parts"]), r["parts"])

    r = k.explain("C1")
    check("C1 不会被当基准字母", r["kind"] != "基准记号", r["kind"])
    check("C1 说明 C 是倒角符号", "倒角" in r["explain"], r["explain"][:40])

    # 英文单词里的字母不能被当符号（曾把 after 里的 r/t 认成半径/厚度）
    r = k.explain("carry out 3 test cycles")
    check("英文单词不误配符号", not any(p["role"] == "symbol" for p in r["parts"]), r["parts"])

    # ---------- ④ 形位框结构 ----------
    f = k.frame("⊕0.8 A B(M) C(M)")
    check("frame symbol", f and f["symbol"] == "⊕", f)
    check("frame value", f and f["value"] == "0.8", f)
    check("frame datums 3 个", f and len(f["datums"]) == 3, f)
    check("frame B@MMC", f and f["datums"][1] == {"letter": "B", "mod": "M"}, f)
    f2 = k.frame("⊕Ø0.5 A B C D(M)")
    check("frame 圆柱公差带", f2 and f2["cylindrical"] is True, f2)
    check("frame 4 个基准", f2 and len(f2["datums"]) == 4, f2)
    check("无符号不瞎拆", k.frame("10") is None)

    # ---------- ⑤ 不编造 ----------
    r = k.explain("$$%^")
    check("乱码标 unknown", r["unknown"], r)
    check("乱码不产生 nominal", not any(p["role"] == "nominal" for p in r["parts"]), r["parts"])

    # ---------- ⑥ 兼容层 ----------
    a = SEM.explain("⊕0.8 A B(M) C(M)")
    b = k.explain("⊕0.8 A B(M) C(M)")
    check("兼容层与直调结果一致", a["kind"] == b["kind"] and a["explain"] == b["explain"],
          (a["kind"], b["kind"]))

    # ---------- ⑦ 2026-12-14 修的 5 处（都是「看懂了但讲错」）----------
    # 7-1 形位符号集来自知识库，不再硬编码：`▱` 是平面度（GB/T 1182 表1 第2条）
    r = k.explain("▱0.5")
    check("▱0.5 判形位框（不是「其他」）", r["kind"] == "形位公差框", r["kind"])
    # 7-2 `Ra3.2` 是表面粗糙度，不是半径 R3.2 —— 字形只差一个 a
    r = k.explain("Ra3.2")
    check("Ra3.2 是表面结构", r["kind"] == "表面结构标注", r["kind"])
    check("Ra3.2 读出 3.2", "3.2" in (r["explain"] or ""), r["explain"])
    r = k.explain("R23")
    check("R23 仍是半径", r["kind"] == "半径标注", r["kind"])
    # 7-3 单边公差（只有上偏差）
    r = k.explain("Φ31+0.125")
    check("Φ31+0.125 判带公差尺寸", r["kind"] == "带公差的尺寸", r["kind"])
    check("Φ31+0.125 名义值 31（不是 0.125）",
          any(p.get("role") == "nominal" and p.get("raw") == "31" for p in r["parts"]),
          r["parts"])
    # 7-4 螺纹标记要查知识库 thread_marks，不能当尺寸
    for tk, want in (("M6", "6"), ("Tr20×4", "20"), ("G1/2", "1/2")):
        r = k.explain(tk)
        check("%s 判螺纹标记" % tk, r["kind"] == "螺纹标记", r["kind"])
        check("%s 讲出公称直径 %s" % (tk, want), want in (r["explain"] or ""), r["explain"])
    # `R` 单字母既是半径前缀又是圆锥外螺纹代号：整数→半径，分数→螺纹
    check("R1/2 是管螺纹", k.explain("R1/2")["kind"] == "螺纹标记", k.explain("R1/2"))
    # 7-5 形位框拆碎后的残片（公差值 + 材料条件）
    r = k.explain("0.2M")
    check("0.2M 判形位公差残片", r["kind"] == "形位公差值（含材料条件）", r["kind"])
    check("0.2M 讲明 M 是最大实体", "最大实体" in (r["explain"] or ""), r["explain"])
    check("0.5L 讲明最小实体", "最小实体" in (k.explain("0.5L")["explain"] or ""),
          k.explain("0.5L"))

    # ---------- ⑧ 职责边界：知识库只对「国标制图符号」负责（2026-12-14 用户定调）----------
    # 不是制图标注形态的一律不装懂 —— 乱讲比不讲更坏（会带偏域判定）。
    _OOB = [
        ("2026-08-17", "其他", "日期不能讲成带公差尺寸（-08 像负偏差）"),
        ("2026.10.20", "其他", "点分日期"),
        ("13201-0137-A", "其他", "图号不能讲成「13201 处 × 0137」"),
        ("DP13201-0152-A", "其他", "图号"),
        ("2025-11-", "其他", "被切碎的日期"),
        ("Leave test specimens for 240", "文字/说明", "英文技术要求，240 不是尺寸"),
        ("外管(L)", "文字/说明", "中文零件名里的 (L) 不是最小实体要求"),
    ]
    for _t, _want, _why in _OOB:
        _r = k.explain(_t)
        check("越界不解释 %r → %s（%s）" % (_t[:24], _want, _why),
              _r["kind"] == _want, _r["kind"])
    # 反过来：真正在职责范围内的不能被这道闸误伤
    for _t, _want in (("⊕0.2 A B(M) C(M)", "形位公差框"), ("▱0.5", "形位公差框"),
                      ("▽6.3", "表面结构标注"), ("M6", "螺纹标记"),
                      ("R23", "半径标注"), ("C1", "倒角标注"),
                      ("3-∅2.6±0.1", "带公差的尺寸"), ("10", "孤立数字"),
                      ("A", "基准记号")):
        check("职责范围内的照常解释 %r" % _t, k.explain(_t)["kind"] == _want,
              k.explain(_t)["kind"])

    # ---------- ⑨ 宽松形位框解析（整块读出来的语义单元用）----------
    from kb.semantic import parse_frame_loose as LF
    # 基准字母必须**独立**：`STANDARD` 曾被拆成 S、T、A、N、D、A 六个基准
    check("STANDARD 不拆成基准",
          LF("卡接孔 1:2 STANDARD U") is None, LF("卡接孔 1:2 STANDARD U"))
    # 正常形态仍要能拆
    _f = LF("8.2 ±0.1x6.2±0.1 0.2M C A 安装孔")
    check("整块读数拆出基准 C、A",
          _f and [(d["letter"], d["mod"]) for d in _f["datums"]] == [("C", None), ("A", None)],
          _f)
    # VLM 丢空格的连写形态：`0.2MCMA` = 0.2 最大实体 + 基准 C@M + A
    _f2 = LF("0.2MCMA")
    check("连写 0.2MCMA 拆出 C@M、A",
          _f2 and [(d["letter"], d["mod"]) for d in _f2["datums"]] == [("C", "M"), ("A", None)],
          _f2)
    # 带括号的写法
    _f3 = LF("⊕0.8 A B(M) C(M)")
    check("⊕0.8 A B(M) C(M) 拆出 A、B@M、C@M",
          _f3 and [(d["letter"], d["mod"]) for d in _f3["datums"]]
          == [("A", None), ("B", "M"), ("C", "M")], _f3)

    # ---------- ⑩ 中文语义描述 describe（2026-12-14 用户要求）----------
    # 「有些图标是没法用文字符号表达的，所以必须有中文描述」
    _d = k.describe("▽3 8-∅5.8±0.2 ⌖0.6Ⓜ A BⓂ CⓂ")
    check("describe 讲出表面结构/粗糙度", ("表面结构" in _d or "表面粗糙度" in _d) and "3" in _d, _d)
    check("describe 讲出 8 处/直径/公差",
          "8 处" in _d and "5.8" in _d and "±0.2" in _d, _d)
    check("describe 讲出位置度", "位置度" in _d, _d)
    check("describe 讲出最大实体要求", "最大实体要求" in _d, _d)
    check("describe 讲出基准链", "基准" in _d and "B" in _d and "C" in _d, _d)
    # Ⓜ 圈字母 & 值的材料条件
    _fr = k.frame("⌖0.6Ⓜ A BⓂ CⓂ")
    check("parse_frame 认出 0.6Ⓜ 的材料条件",
          _fr and _fr.get("value_mod") == "M"
          and [(x["letter"], x["mod"]) for x in _fr["datums"]]
          == [("A", None), ("B", "M"), ("C", "M")], _fr)
    check("describe 螺纹", "螺纹" in k.describe("M6"), k.describe("M6"))
    check("describe 空串", k.describe("") == "" and k.describe(None) == "", k.describe(None))
    # ---------- ⑪ 光洁度等级 + 双重控制 + 公差带（2026-12-15 用户 4 条判据）----------
    g14 = k.surface_grade(14)
    check("KB 有 14 级光洁度表", g14 and g14.get("ra") == "≤0.012 μm"
          and "镜面" in (g14.get("feature") or ""), g14)
    check("KB surface_grade(99) 查无返回 None", k.surface_grade(99) is None)
    _d14 = k.describe("▽14 4-9.5±0.1")
    # 用户裁决 R1/R3：裸数字倒三角（无 Ra 代号）不得直接认定是光洁度等级
    check("▽14 裸数字 → 出警示、不直接认定光洁度",
          "裸数字" in _d14 and "不能直接当粗糙度等级" in _d14, _d14)
    check("▽14 仍带旧标等级参照(Ra/镜面)",
          "≤0.012 μm" in _d14 and "镜面" in _d14, _d14)
    check("裸 ▽ 不出双重控制", "双重控制" not in _d14, _d14)
    check("公差带展开 9.4~9.6", "9.4~9.6" in _d14, _d14)
    _d13 = k.describe("▽3 8-∅5.8±0.2 ⌖0.6Ⓜ A BⓂ CⓂ")
    check("I0013 公差带只对尺寸(⌀5.8±0.2→5.6~6)且不误抓形位公差值",
          "5.6~6" in _d13 and "0.6，公差 ±" not in _d13, _d13)
    check("▽3 裸数字 → 警示 + 参照", "裸数字" in _d13 and "12.5~25 μm" in _d13, _d13)
    check("无 ▽ 时不出双重控制", "双重控制" not in k.describe("8-∅5.8±0.2"))
    # 裸数字不乱描述（可能是序号）
    check("describe 裸数字不描述", k.describe("10") == "", k.describe("10"))
    # 关系：作用于（2026-12-14 用户：「你描述了一段信息是对那个实体做的描述」）
    _dt = k.describe("▽3 8-∅5.8±0.2 ⌖0.6Ⓜ A BⓂ CⓂ", target="下方圆孔")
    check("describe 带 target → 作用于", _dt.endswith("作用于：下方圆孔"), _dt)
    check("describe 无 target 不写作用于", "作用于" not in k.describe("8-∅5.8±0.2"))

    # ---------- ⑫ 不对称公差 +u/0（2026-12-16 G68 I0062：3 +2/0 = 3~5）----------
    _da = k.describe("3+2/0")
    check("asym 展开 3，公差 +2/0（尺寸须卡在 3~5）",
          "公差 +2/0" in _da and "3~5" in _da, _da)
    _db = k.describe("3+2-0")
    check("describe 吃 3+2-0 也不写 -0 → 公差 +2/0", "公差 +2/0" in _db and "-0" not in _db, _db)
    _dc = k.describe("6+0.1/0")
    check("describe 6+0.1/0 → 6~6.1", "6~6.1" in _dc, _dc)
    # 2026-12-16 G68_L2 I0056/I0060：数量前缀 + 单边公差（+0.3 后无下偏差）
    _de = k.describe("5-6.5+0.3")
    check("describe 5-6.5+0.3 → 5 处、6.5、上偏差 +0.3",
          "5 处" in _de and "6.5" in _de and "上偏差 +0.3" in _de, _de)
    _dg = k.describe("8-∅5.8±0.2")
    check("describe 8-∅5.8±0.2 仍正确", "8 处" in _dg and "⌀5.8" in _dg and "公差 ±0.2" in _dg, _dg)
    _dh = k.describe("29.6+0.1-0.25")
    check("describe 29.6+0.1-0.25 仍正确", "公差 +0.1/-0.25" in _dh and "29.35~29.7" in _dh, _dh)

    print("KB_SEMANTIC TEST %d/%d" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
