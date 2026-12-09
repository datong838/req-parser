# -*- coding: utf-8 -*-
"""test_vlm_ground.py — VLM 输出解析 + 位置落地（M5b/M6 之间的桥）。

覆盖实测踩到的坑：
  - TeleOCR 的 <fcel>/<lcel>/<ecel> 表格标签 + <nl> 结构标签（后者占 17%，不过滤会污染三票）
  - TeleOCR 退化循环（temp=0 无惩罚时连吐 1356 个空 <lcel>）→ 解析结果应为空/极少
  - HYOCR 寒暄行（"以下是图片中的文字内容。"）必须剔除
  - VLM 把 ∅ 读成 V → 落地用宽松键（忽略符号前缀）
  - 落地必须 1:1，未落地的保持零框（fail-closed，不造假锚点）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import vlm_parse as vp  # noqa: E402
import ground as gd  # noqa: E402
import normalize  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ===== TeleOCR 表格标签解析 =====
s = "<fcel>No.<fcel>零件名称<fcel>材质<ecel><lcel>外管(L)<fcel>AL6063"
out = vp.parse_teleocr(s)
check("TOCR: 标签切分为单元格", out == ["No.", "零件名称", "材质", "外管(L)", "AL6063"], str(out))
check("TOCR: ecel(空单元)不产生内容", "" not in out)

s2 = "<fcel>A<lcel><nl><lcel>B<nl><lcel><lcel>"
out2 = vp.parse_teleocr(s2)
check("TOCR: <nl> 被过滤", "<nl>" not in out2 and out2 == ["A", "B"], str(out2))

# 退化循环：1356 个空 lcel（真实故障样本的简化）
degenerate = "<fcel>No." + "<lcel>" * 500
out3 = vp.parse_teleocr(degenerate)
check("TOCR: 退化空标签不刷出垃圾", len(out3) <= 1, str(len(out3)))

# ===== HYOCR 行解析 =====
hy = "以下是图片中的文字内容。\nNo.\n1\n零件名称\n外管(L)"
out4 = vp.parse_hunyuan(hy)
check("HYOCR: 剔除寒暄", "以下是" not in "".join(out4), str(out4))
check("HYOCR: 逐行成 token", out4 == ["No.", "1", "零件名称", "外管(L)"], str(out4))

out5 = vp.parse_hunyuan("**零件名称** | 外管(L)")
check("HYOCR: 去 markdown 并拆单元格", out5 == ["零件名称", "外管(L)"], str(out5))

out6 = vp.parse_hunyuan("- 列表项\n* 另一项")
check("HYOCR: 去列表符", out6 == ["列表项", "另一项"], str(out6))

# ===== 污染族：尾部客套 =====
out7 = vp.parse_hunyuan("No.\nAL6063\n希望这对您有帮助")
check("污染族A: 尾部客套被剔除", out7 == ["No.", "AL6063"], str(out7))
out8 = vp.parse_hunyuan("A\n如需进一步分析请告知")
check("污染族A: 尾部请求被剔除", out8 == ["A"], str(out8))

# ===== 污染族：重复循环（B）=====
cyc = ["No."] + ["B", "7.9±0.1"] * 20
out9, cut = vp.truncate_repetition(cyc)
check("污染族B: 循环被截断于起点", cut and out9 == ["No."], str(out9[:5]))
out10, cut2 = vp.truncate_repetition(["a", "b", "c", "d"])
check("污染族B: 正常序列不误伤", (not cut2) and out10 == ["a", "b", "c", "d"])
out11 = vp.parse_hunyuan("\n".join(["No."] + ["B"] * 0 + ["X", "Y"] * 10))
check("污染族B: 行级循环也被截断", len(out11) <= 2, str(len(out11)))

# ===== 污染族：符号改写（C）=====
check("污染族C: V6.2±0.1 归一为 φ6.2±0.1",
      normalize.normalize_symbols("V6.2±0.1") == "φ6.2±0.1",
      normalize.normalize_symbols("V6.2±0.1"))
check("污染族C: VW416 不被误改(非纯尺寸形态)",
      "VW416" in normalize.normalize_symbols("VW416-6"),
      normalize.normalize_symbols("VW416-6"))
check("污染族C: V 与 ∅ 归一后同键(可采信)",
      normalize.compare_key("V6.2±0.1") == normalize.compare_key("∅6.2±0.1"),
      "%s vs %s" % (normalize.compare_key("V6.2±0.1"), normalize.compare_key("∅6.2±0.1")))

# ===== 污染族C: 自我修正段 =====
out12 = vp.parse_hunyuan("No.\nAL6063\n抱歉，上面有误，重新输出")
check("污染族C: 自我修正段被剔除", out12 == ["No.", "AL6063"], str(out12))
out13 = vp.parse_hunyuan("更正：以下为正确内容\nNo.\nAL6063")
check("污染族C: 首部更正声明被剔除", "更正" not in "".join(out13), str(out13))

# ===== 污染族D: 表格行列错位 =====
real_row = ("<fcel>No.<fcel>零件名称<fcel>材质<fcel>料号<fcel>数量<ecel><lcel><lcel><nl>"
            "<fcel>1<fcel>外管(L)<fcel>AL6063<fcel>26111<fcel>1<ucel><xcel><nl>")
rows = vp.parse_teleocr_rows(real_row)
check("表格: 按 <nl> 切行正确", rows == [["No.", "零件名称", "材质", "料号", "数量"],
                                          ["1", "外管(L)", "AL6063", "26111", "1"]], str(rows))
tc = vp.table_check(rows)
check("表格: 列数一致判 OK", tc["ok"] and tc["mode_cols"] == 5, str(tc))

bad_row = "<fcel>A<fcel>B<fcel>C<nl><fcel>1<fcel>2<nl><fcel>x<fcel>y<fcel>z<fcel>w<fcel>v<nl>"
tc2 = vp.table_check(vp.parse_teleocr_rows(bad_row))
check("表格: 列数不一致判错位", not tc2["ok"] and len(tc2["bad_rows"]) == 2, str(tc2))

check("表格: 单行跳过校验(不误报)", vp.table_check([["a", "b"]])["ok"])

# ===== 污染族C: 散文检测（语言漂移/描述代替抽取）=====
prose = ["这张图片是一份汽车配件图纸，包含零件名称、材质、料号、数量、详细尺寸和规格等信息"]
q = vp.output_quality(prose)
check("散文: 长描述被识别", q["prose"], str(q))
q2 = vp.output_quality(["No.", "AL6063", "外管(L)", "26111A00263-01"])
check("散文: 正常 token 不误判", not q2["prose"], str(q2))
q3 = vp.output_quality([])
check("散文: 空输出标记 empty", q3["empty"] and not q3["prose"], str(q3))
q4 = vp.output_quality(["图纸上有多个零件图示，标注了尺寸和特殊要求，请注意查看" ] * 5)
check("散文: 多条长句也判散文", q4["prose"], str(q4))

# 2026-12-03 判据修正：技术要求页（句子形态但带读数）不得误杀 —— 761 p4 实测形态
tech = ["在100x100mm测试样件(最小厚度t=3mm)的中心钻一个直径约7mm的孔。",
        "According to TSZ0001G..",
        "使用CS#10砂轮(5)在4.9N的载荷下进行旋转磨损测试。",
        "4.6附着力:遵循TSH1504G第2.1节。",
        "注(5):测试所用的砂轮应预先进行两次打磨，每次在载荷下用S-11砂纸摩擦50次。"]
q5 = vp.output_quality(tech)
check("散文: 技术条款(读数密度高)不判散文", not q5["prose"] and q5["readable_ratio"] >= 0.2, str(q5))

# 整页只有 1~3 行摘要，即使提到数字也是描述，不是读数
q6 = vp.output_quality(["该图纸包含约 20 处尺寸标注，材料为 AL6063，详见标题栏。"])
check("散文: 单行摘要即使带数字也判散文", q6["prose"], str(q6))

# ===== 表头判定（2026-12-03：并格标题不能当表头）=====
check("表头: 首行合格取 0", vp.pick_header([["A", "B"], ["1", "2"]]) == 0)
check("表头: 并格标题行跳过，取下一行",
      vp.pick_header([["总则", "总则"], ["RANGE", "TO"], ["1", "2"]]) == 1,
      str(vp.pick_header([["总则", "总则"], ["RANGE", "TO"], ["1", "2"]])))
check("表头: 全并格无合格表头 → None",
      vp.pick_header([["A", "A"], ["A", "A"]]) is None)
check("表头: 空表 → None", vp.pick_header([]) is None)
check("表头: 有空单元格的首行不取",
      vp.pick_header([["", "B"], ["A", "C"]]) == 1)

# ===== 版面（layout）输出：证据可留，读数不许进（A21 / 2026-12-03）=====
_fix = os.path.join(ROOT, "tests", "fixtures", "teleocr_layout.txt")
with open(_fix, encoding="utf-8") as _f:
    lay = _f.read()
regs = vp.parse_layout(lay)
check("layout: 14 个区域全部解析", len(regs) == 14, str(len(regs)))
check("layout: 首块 image bbox 归一化正确",
      regs[0] == {"label": "image", "bbox_norm": [159, 87, 892, 613], "n_points": 2},
      str(regs[0]))
check("layout: 多边形按外接矩形收口",
      vp.parse_layout("<box:010 020 090 020 090 080 010 080><label:table><up>")[0]["bbox_norm"]
      == [10, 20, 90, 80])
check("layout: 非版面文本不产出区域", vp.parse_layout("<fcel>No.<fcel>1") == [])
check("layout: 归一化→页面像素（裁剪框含 pad）",
      vp.map_layout_bbox([500, 500, 1000, 1000], [100, 200, 300, 400])
      == [200.0, 300.0, 300.0, 400.0])

# ===== to_tokens 契约 =====
toks = vp.to_tokens(["A", "", "B"], "teleocr_l3", page=2)
check("to_tokens: 空串丢弃", len(toks) == 2)
check("to_tokens: 字段齐全",
      all({"text", "bbox", "page", "engine"} <= set(t) for t in toks))
check("to_tokens: 默认零框(待落地)", all(t["bbox"] == [0.0, 0.0, 0.0, 0.0] for t in toks))

# ===== ground：宽松键（V vs ∅）=====
l1 = [
    {"text": "∅6.2±0.1", "conf": 0.99, "bbox": [10, 20, 60, 32], "page": 1, "engine": "paddle_l1"},
    {"text": "外管(L)", "conf": 0.98, "bbox": [100, 50, 160, 62], "page": 1, "engine": "paddle_l1"},
    {"text": "7.9", "conf": 0.97, "bbox": [200, 80, 230, 92], "page": 1, "engine": "paddle_l1"},
]
vlm = [
    {"text": "V6.2±0.1", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"},
    {"text": "外管(L)", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"},
    {"text": "9.9", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"},   # 图上没有
]
g = gd.ground(vlm, l1, page=1)
check("ground: V6.2±0.1 落到 φ/∅6.2±0.1", g[0]["grounded"] and g[0]["bbox"] == [10, 20, 60, 32],
      str(g[0]))
check("ground: 文字 token 也能落地(外管(L))", g[1]["grounded"] and g[1]["bbox"] == [100, 50, 160, 62],
      str(g[1]))
check("ground: 图上没有的保持零框(不造假锚点)",
      not g[2]["grounded"] and g[2]["bbox"] == [0.0, 0.0, 0.0, 0.0], str(g[2]))
check("ground: 标记来源 grounded_from", g[0].get("grounded_from") == "paddle_l1")

st = gd.ground_stats(g)
check("ground_stats: 落地率 2/3", st["grounded"] == 2 and st["ungrounded"] == 1, str(st))

# ===== ground：1:1 不复用 =====
l1_one = [{"text": "7.9", "conf": 0.97, "bbox": [200, 80, 230, 92], "page": 1, "engine": "paddle_l1"}]
vlm_two = [{"text": "7.9", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"},
           {"text": "V7.9", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"}]
g2 = gd.ground(vlm_two, l1_one, page=1)
check("ground: 一对一(同一L1不重复占用)", sum(1 for t in g2 if t["grounded"]) == 1,
      str([t["grounded"] for t in g2]))

# ===== 分层键：宽松/严格 =====
# V 是 ∅ 的字形变体（实测 HYOCR 把 ∅ 读成 V）→ 归一后应一致，不算冲突
check("strict: φ6.2±0.1 与 V6.2±0.1 归一后同键",
      normalize.compare_key("φ6.2±0.1") == normalize.compare_key("V6.2±0.1"),
      "%s vs %s" % (normalize.compare_key("φ6.2±0.1"), normalize.compare_key("V6.2±0.1")))
# 真正的符号域冲突必须保留：± 与 + 是不同公差语义
check("strict: 7.9±0.1 vs 7.9+0.1 仍为不同键(真冲突)",
      normalize.compare_key("7.9±0.1") != normalize.compare_key("7.9+0.1"),
      "%s vs %s" % (normalize.compare_key("7.9±0.1"), normalize.compare_key("7.9+0.1")))
# 数值错误必须暴露
check("strict: φ48 vs φ84 不同键",
      normalize.compare_key("φ48") != normalize.compare_key("φ84"))
check("loose: φ6.2±0.1 与 V6.2±0.1 数值一致(可落地)",
      normalize.loose_key("φ6.2±0.1") == normalize.loose_key("V6.2±0.1"),
      str(normalize.loose_key("V6.2±0.1")))
check("compare_key: 纯文本不死锁(外管(L) vs 贴布 不同)",
      normalize.compare_key("外管(L)") != normalize.compare_key("贴布"),
      str(normalize.compare_key("外管(L)")))


# ===== 链路闸门：版面输出一个 token 都不许进三票 =====
# 单元级只测解析不够：read_l3 以前把版面串交给 parse_hunyuan，markup 会变成 14 条
# "读数"并进互证。这里替换 plan/run（不碰模型），直接验证链路出口。
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import chain as ch          # noqa: E402
import l3_tasks as lt       # noqa: E402

_p, _r = lt.plan, lt.run
lt.plan = lambda image_path, out_dir: [
    {"task": "table", "zone": "title", "image": image_path,
     "bbox": [100, 200, 300, 400], "crop_bbox": [92, 192, 308, 408]}]
lt.run = lambda plans: [{"text": lay, "finish_reason": "stop"}]
try:
    toks_l, info_l, tabs_l, lays_l = ch.read_l3("unused.png", 1, "out/_layout_guard_test")
finally:
    lt.plan, lt.run = _p, _r
check("layout: 链路不再把 <box> 串当读数", toks_l == [] and tabs_l == [], str(toks_l[:2]))
check("layout: 版面证据换算到页面像素",
      len(lays_l) == 14 and lays_l[0]["zone"] == "title"
      and lays_l[0]["bbox"][0] >= 92 and lays_l[0]["bbox"][2] <= 308, str(lays_l[0]))


# ---------------- 近似匹配（2026-12-07 批次2 取证后新增） ----------------
# 依据：H66A二排 109 条 SINGLE 里 104 条是"读到了配不上"——
# 85 条粒度不同（L1 词框 vs L2 行框）、18 条一字之差、1 条被贪心占位。
_L1 = [{"text": "文件编号", "bbox": [10, 10, 60, 20], "page": 1, "engine": "paddle_l1"},
       {"text": "FM-RD-049", "bbox": [70, 10, 150, 20], "page": 1, "engine": "paddle_l1"},
       {"text": "昆山誉球模塑有限公司", "bbox": [10, 30, 200, 50], "page": 1, "engine": "paddle_l1"},
       {"text": "8.7", "bbox": [10, 60, 40, 70], "page": 1, "engine": "paddle_l1"}]

_out = gd.ground([{"text": "文件编号 FM-RD-049", "bbox": [0, 0, 0, 0], "page": 1}], _L1, page=1)
check("行框包含词框 → 落到该词框", _out[0]["bbox"] == [10, 10, 60, 20], str(_out[0]["bbox"]))
check("模糊匹配标 inherited_fuzzy+contain",
      _out[0].get("coord_source") == "inherited_fuzzy" and _out[0].get("match_kind") == "contain",
      str((_out[0].get("coord_source"), _out[0].get("match_kind"))))

_out = gd.ground([{"text": "昆山誉球模型有限公司", "bbox": [0, 0, 0, 0], "page": 1}], _L1, page=1)
check("一字之差（模塑/模型）→ 仍能落地", _out[0]["bbox"] == [10, 30, 200, 50], str(_out[0]["bbox"]))
check("一字之差标 edit1", _out[0].get("match_kind") == "edit1", str(_out[0].get("match_kind")))

_out = gd.ground([{"text": "8.7±0.1", "bbox": [0, 0, 0, 0], "page": 1}], _L1, page=1)
check("数值不走模糊（8.7±0.1 不许靠包含贴到 8.7）",
      _out[0]["bbox"] == [0.0, 0.0, 0.0, 0.0], str(_out[0]["bbox"]))

_out = gd.ground([{"text": "1", "bbox": [0, 0, 0, 0], "page": 1}], _L1, page=1)
check("短数字不许模糊匹配到长数字", _out[0].get("coord_source") == "unlocated",
      str(_out[0].get("coord_source")))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("VLM_GROUND TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
