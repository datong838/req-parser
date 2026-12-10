# -*- coding: utf-8 -*-
"""test_geom_authority.py — STP 几何权威（量测 → 绑定 → L4 裁决）。

守的纪律：
  1. 量测只出几何事实（长度/直径），不猜材质公差
  2. 绑定按数值容差，绑不上就是绑不上（不许硬凑）
  3. L4 的 R8/R9 **只消费入参**，不自己量、不新增 token
  4. 非对称公差项即使值对得上，公差写法仍归人工
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import geom_authority as ga  # noqa: E402
import l4_arbitrate as l4  # noqa: E402
import stp_measure as sm  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def item(token, votes, status="CONFLICT", domain="dimension"):
    return {"token": token, "status": status, "bbox": [100, 100, 200, 160],
            "page": 1, "sources": list(votes), "votes": votes,
            "conf": None, "domain": domain}


MEAS = [
    {"kind": "length", "value": 792.2, "src": "stp:x.stp#solid1.length", "detail": {}},
    {"kind": "length", "value": 793.2, "src": "stp:x.stp#solid2.length", "detail": {}},
    {"kind": "diameter", "value": 4.2, "src": "stp:x.stp#cyl4.2", "detail": {"count": 3}},
    {"kind": "diameter", "value": 2.0, "src": "stp:x.stp#cyl2.0", "detail": {"count": 1}},
]

# ---- 数值解析 ----
check("∅4.2±0.1 → 4.2", ga._num("∅4.2±0.1") == 4.2, str(ga._num("∅4.2±0.1")))
check("φ48 → 48", ga._num("φ48") == 48.0, str(ga._num("φ48")))
check("无数字 → None", ga._num("技术要求") is None, str(ga._num("技术要求")))

# ---- 强弱分档 ----
check("实体长度 → strong", ga.strength(MEAS[0]) == "strong")
check("直径 count>=2 → strong", ga.strength(MEAS[2]) == "strong")
check("直径 count=1 → weak（可能是圆角）", ga.strength(MEAS[3]) == "weak")

# ---- 绑定：一致 ----
items = [
    item("792.2±0.6", {"hunyuan_l2": "792.2±0.6"}),
    item("∅4.2±0.1", {"paddle_l1": "704.2±0.1", "hunyuan_l2": "∅4.2±0.1"}),
    item("704.2±0.1", {"paddle_l1": "704.2±0.1"}),
]
gb, ev = ga.bind(items, MEAS)
check("792.2 绑上实体长度", 0 in gb and not gb[0]["near"], str(gb.get(0)))
check("∅4.2 通过票里的 ∅4.2 绑上直径 4.2",
      gb.get(1, {}).get("matched") == "∅4.2±0.1", str(gb.get(1)))
check("704.2 距最近几何值 88mm → 不绑定（不许硬凑）", 2 not in gb, str(gb.get(2)))

# ---- 绑定：夹在两个相近实体之间（792.2 / 793.2 相距 1mm）----
items2 = [item("792.8±0.6", {"paddle_l1": "792.8±0.6"})]
gb2, _ = ga.bind(items2, MEAS)
check("792.8 夹在 792.2/793.2 之间 → 不判 accept（near 或 ambiguous 均可，但绝不许挑一个信）",
      0 in gb2 and (gb2[0].get("near") is True or gb2[0].get("ambiguous") is True),
      str(gb2.get(0)))
d_amb = l4.arbitrate(item("792.8±0.6", {"paddle_l1": "792.8±0.6"}, status="SINGLE"),
                     geom=gb2.get(0))
check("夹缝读数 → need_confirm/C014（交人工指定是哪一层）",
      d_amb["decision"] == "need_confirm" and d_amb["reason_code"] == "C014_GEOM_AUTHORITY_CONFLICT",
      str(d_amb.get("note")))

# ---- 弱特征只记证据 ----
items3 = [item("φ2.0", {"paddle_l1": "φ2.0"})]
gb3, ev3 = ga.bind(items3, MEAS)
check("单次小直径不参与裁决（weak）", 0 not in gb3, str(gb3.get(0)))
check("弱特征仍留痕", any(w["value"] == 2.0 for w in ev3["weak"]), str(ev3["weak"]))

# ---- 分组：模型精度比图纸精度高，792.15/792.26 是同一个名义 792.2 ----
MEAS_CLOSE = [
    {"kind": "length", "value": 792.15, "src": "stp:x#s1.length", "detail": {}},
    {"kind": "length", "value": 792.26, "src": "stp:x#s2.length", "detail": {}},
    {"kind": "length", "value": 793.16, "src": "stp:x#s3.length", "detail": {}},
]
gb6, _ = ga.bind([item("792.2±0.6", {"hunyuan_l2": "792.2±0.6"})], MEAS_CLOSE)
check("792.15/792.26 并成一个名义组，不误判归属不唯一",
      0 in gb6 and not gb6[0].get("ambiguous"), str(gb6.get(0)))
check("组标签落在 792.2 附近", 0 in gb6 and abs(gb6[0]["value"] - 792.2) < 0.2, str(gb6.get(0)))
# 4.2 与 4.5 相差 0.3mm：小直径不许被 0.3 的绝对容差并成一组
MEAS_SMALL = [
    {"kind": "diameter", "value": 4.2, "src": "stp:x#c4.2", "detail": {"count": 3}},
    {"kind": "diameter", "value": 4.5, "src": "stp:x#c4.5", "detail": {"count": 2}},
]
gb7, _ = ga.bind([item("∅4.2±0.1", {"paddle_l1": "704.2±0.1", "hunyuan_l2": "∅4.2±0.1"})],
                 MEAS_SMALL)
check("∅4.2 只绑 4.2，不被 4.5 拽成不唯一",
      0 in gb7 and not gb7[0].get("ambiguous") and abs(gb7[0]["value"] - 4.2) < 1e-6,
      str(gb7.get(0)))

# ---- 语义对齐：裸数字不许当直径证据 ----
MEAS_SMALL2 = [
    {"kind": "diameter", "value": 1.0, "src": "stp:x#c1.0", "detail": {"count": 16}},
    {"kind": "diameter", "value": 3.0, "src": "stp:x#c3.0", "detail": {"count": 4}},
]
gb8, _ = ga.bind([item("1", {"paddle_l1": "1"}),
                  item("3", {"paddle_l1": "3"})], MEAS_SMALL2)
check("裸数字 1/3 不绑圆角直径（否则几十条假佐证）", gb8 == {}, str(gb8))
check("φ4.2 带直径前缀才允许绑直径", ga._kind_agree("diameter", "φ4.2") is True)
check("792.2 不带前缀不许绑直径", ga._kind_agree("diameter", "792.2±0.6") is False)
check("792.2 允许绑长度", ga._kind_agree("length", "792.2±0.6") is True)

# ---- L4 R8：几何 + 一票一致 → accept 该票（制衡错读）----
g = ga.bind([items[1], items[0]], MEAS)
it_conflict = item("704.2±0.1", {"paddle_l1": "704.2±0.1", "hunyuan_l2": "∅4.2±0.1"})
d = l4.arbitrate(it_conflict, geom={"kind": "diameter", "value": 4.2,
                                    "src": "stp:x.stp#cyl4.2", "tol": 0.5, "near": False})
check("R8: 冲突项按几何判 ∅4.2", d["decision"] == "accept" and d["chosen"] == "∅4.2±0.1",
      str(d["decision"]) + " / " + str(d.get("chosen")))
check("R8: 原因码 C013", d["reason_code"] == "C013_GEOM_AUTHORITY_MATCH", str(d["reason_code"]))
check("R8: 结论里点出错读的一方", "704.2" in (d["note"] or ""), d.get("note"))

# ---- L4 R9：几何与读数冲突 → need_confirm ----
d2 = l4.arbitrate(item("792.8±0.6", {"paddle_l1": "792.8±0.6"}, status="SINGLE"),
                  geom={"kind": "length", "value": 792.2, "src": "stp:x.stp#solid1.length",
                        "tol": 0.5, "near": True})
check("R9: near 绑定 → need_confirm", d2["decision"] == "need_confirm", str(d2))
check("R9: 原因码 C014", d2["reason_code"] == "C014_GEOM_AUTHORITY_CONFLICT", str(d2["reason_code"]))

# ---- 非对称公差：值对得上也不许替人判公差写法 ----
d3 = l4.arbitrate(item("792.2+0.6/-0", {"paddle_l1": "792.2+0.6/-0"},
                       status="ASYM_TOLERANCE"),
                  geom={"value": 792.2, "src": "stp:x.stp#solid1.length", "tol": 0.5})
check("ASYM 不走 R8（公差写法仍归人工）",
      d3["decision"] == "need_confirm" and d3["reason_code"] == "C009_OFFSET_AMBIGUOUS", str(d3))

# ---- 没有 geom：行为与旧版一致 ----
d4 = l4.arbitrate(item("704.2±0.1", {"paddle_l1": "704.2±0.1"}, status="SINGLE"))
check("无几何 → 单源仍 need_confirm/C001",
      d4["decision"] == "need_confirm" and d4["reason_code"] == "C001_SINGLE_SOURCE", str(d4))

# ---- 非尺寸域不绑定 ----
gb5, _ = ga.bind([item("792.2", {"paddle_l1": "792.2"}, domain="text")], MEAS)
check("文本域不参与几何绑定", gb5 == {}, str(gb5))

# ---- stp_measure：正则兜底路径（无 OCP）----
STEP = """ISO-10303-21;
HEADER;FILE_SCHEMA(('CONFIG_CONTROL_DESIGN'));ENDSEC;
DATA;
#1=SI_UNIT(.MILLI.,.METRE.);
#2=CARTESIAN_POINT('',(0.,0.,0.));
#3=CARTESIAN_POINT('',(792.2,50.,60.));
#4=CYLINDRICAL_SURFACE('',#9,12.8);
#5=CYLINDRICAL_SURFACE('',#9,12.8);
ENDSC;
ENDSEC;
END-ISO-10303-21;
"""
tf = tempfile.NamedTemporaryFile("w", suffix=".stp", delete=False, encoding="latin-1")
tf.write(STEP)
tf.close()
try:
    r = sm.measure(tf.name, use_ocp=False)
    check("正则兜底：能量出包围盒长度", r["ok"] and any(m["kind"] == "length" for m in r["measures"]),
          str(r.get("measures"))[:120])
    check("正则兜底：mm 单位被识别", r["unit_confidence"] == "declared" and r["unit"] == "mm",
          str(r.get("unit_confidence")))
    check("直径 = 2×半径（12.8 → 25.6）",
          any(abs(m["value"] - 25.6) < 1e-6 for m in r["measures"] if m["kind"] == "diameter"),
          str([m["value"] for m in r["measures"] if m["kind"] == "diameter"]))
    check("同值直径合并计数（count=2）",
          any(m["detail"]["count"] == 2 for m in r["measures"] if m["kind"] == "diameter"),
          str([m.get("detail") for m in r["measures"] if m["kind"] == "diameter"]))
finally:
    os.unlink(tf.name)


# ---------------------------------------------------------------- 处数校验（2026-12-10）
# P5 鉴别时发现的假阳性通道：图上 `6-Ø7` 是 6 处，数模里 Ø7 若只有 3 处，
# 拿 3 处去"佐证"6 处的标注是把两件事对上。要求 实例数 >= 处数 才算命中。
check("处数：6-Ø7±0.1 → 6", ga.count_of("6-Ø7±0.1") == 6, str(ga.count_of("6-Ø7±0.1")))
check("处数：3/8-∅5.8±0.2 是分数 → None", ga.count_of("3/8-∅5.8±0.2") is None)
check("处数：10-3.5 是范围 → None", ga.count_of("10-3.5") is None,
      "旧写法正则含 \\d 会误认成 10")
check("处数：Ø6±0.1 无处数 → None", ga.count_of("Ø6±0.1") is None)
check("处数：4-R2.5 → 4", ga.count_of("4-R2.5") == 4)

_M6 = [{"kind": "diameter", "value": 7.0, "src": "t#cyl7", "detail": {"count": 6}}]
_M3 = [{"kind": "diameter", "value": 7.0, "src": "t#cyl7", "detail": {"count": 3}}]


def _dim(tok):
    return {"token": tok, "domain": "dimension", "status": "SINGLE",
            "bbox": [0, 0, 90, 40], "votes": {}, "page": 1}


g_ok, _ = ga.bind([_dim("6-Ø7±0.1")], _M6)
check("处数够（6 处 vs 数模 6 处）→ 命中", 0 in g_ok and g_ok[0].get("value") == 7.0,
      str(g_ok.get(0)))
g_bad, _ = ga.bind([_dim("6-Ø7±0.1")], _M3)
check("处数不够（6 处 vs 数模 3 处）→ 不命中", 0 not in g_bad, str(g_bad.get(0)))
g_no, _ = ga.bind([_dim("Ø7±0.1")], _M3)
check("无处数标注不受处数闸影响", 0 in g_no and g_no[0].get("value") == 7.0,
      str(g_no.get(0)))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("GEOM AUTHORITY TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
