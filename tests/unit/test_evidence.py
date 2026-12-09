# -*- coding: utf-8 -*-
"""L3 互证与置信测试（src/evidence.py）。

守的是**证据学纪律**，不是"能算出个数"：
- 单源最多 inferred，绝不 confirmed（本项目实测：kind 只有一条通道）
- 两源冲突 → CONFLICT，不搞多数表决（2:1 时多数也可能是错的那个）
- 零源 → NO_EVIDENCE，不当"通过"
- 置信公式可解释：单源上限 0.5，弃权打折，分歧再打折
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import evidence as ev  # noqa: E402
import tol_compare as tc  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. 票型 ============
r = ev.tally("dia", [("cad_measurement", 54.0, "a"), ("dim_text", 54.0, "a")], avail=2)
check("两源一致 → AUTO_PASS，conf=1.0", r["verdict"] == "AUTO_PASS" and r["conf"] == 1.0, r)

r = ev.tally("dia", [("cad_measurement", 54.0, "a"), ("dim_text", 45.0, "a")], avail=2)
check("两源冲突 → CONFLICT，conf=0（不挑一个信）",
      r["verdict"] == "CONFLICT" and r["conf"] == 0.0, r)
check("冲突时把双方读数都留下（否则无法裁决）",
      len(r.get("votes") or []) == 2 and "54.0" in r["why"] and "45.0" in r["why"], r["why"])

r = ev.tally("kind", [("circle", "hole", "a")], avail=1)
check("单源 → SINGLE，conf 上限 0.5（一条证据只算线索）",
      r["verdict"] == "SINGLE" and r["conf"] == 0.5, r)

r = ev.tally("kind", [], avail=1)
check("零源 → NO_EVIDENCE，conf=0", r["verdict"] == "NO_EVIDENCE" and r["conf"] == 0.0, r)

r = ev.tally("dia", [("cad_measurement", 54.0, "a"), ("dim_text", 54.0, "a")], avail=3)
check("有通道弃权（n=2 < avail=3）→ ACCEPT 而不是 AUTO_PASS，且 conf 打折",
      r["verdict"] == "ACCEPT" and abs(r["conf"] - 2 / 3.0 * 0.9) < 1e-4, r)

r = ev.tally("dia", [("a", 54.0, "x"), ("b", 54.0, "x"), ("c", 54.0, "x")], avail=3)
check("三源一致 → AUTO_PASS", r["verdict"] == "AUTO_PASS" and r["conf"] == 1.0, r)

# ============ 2. 值比较按字段类型选比较器 ============
r = ev.tally("dia", [("a", 54.0, "x"), ("b", 54.005, "x")], avail=2)
check("直径容差 0.01mm：54.0 与 54.005 视为同一值（重画舍入）",
      r["verdict"] == "AUTO_PASS", r)
r = ev.tally("dia", [("a", 54.0, "x"), ("b", 54.02, "x")], avail=2)
check("直径容差 0.01mm：54.0 与 54.02 不算同值", r["verdict"] == "CONFLICT", r)

r = ev.tally("tol", [("dim_text", "H7", "x"), ("pdf_text", tc.parse("H7"), "y")], avail=2)
check("公差走 tol_eq：H7 与 H7 判等（字符串与 Tol 对象混用也能比）",
      r["verdict"] == "AUTO_PASS", r)
r = ev.tally("tol", [("dim_text", "H7", "x"), ("pdf_text", tc.parse("h7"), "y")], avail=2)
check("公差走 tol_eq：H7 与 h7 判不等（大小写敏感）", r["verdict"] == "CONFLICT", r)
r = ev.tally("tol", [("a", tc.parse("+0.6/-0"), "x"), ("b", tc.parse("±0.6"), "y")], avail=2)
check("公差走 tol_eq：+0.6/-0 与 ±0.6 判不等（C① 原型）", r["verdict"] == "CONFLICT", r)
r = ev.tally("tol", [("a", tc.Tol("none"), "x"), ("b", tc.Tol("none"), "y")], avail=2)
check("显式无公差两源一致 → AUTO_PASS（Tol('none') 自等）", r["verdict"] == "AUTO_PASS", r)

# ============ 3. feature_votes：从契约条目抽票 ============
f = {"fid": "F001", "kind": "hole",
     "_evidence": {"measurement": 54.0, "text_dia": 54.0, "dim_ref": "dxf:dim@1",
                   "circle_dia": 54.0, "circle_ref": "dxf:circle@9",
                   "kind_avail": 1, "tol_raw": tc.parse("H7")}}
v = ev.feature_votes(f)
check("feature_votes: dia 两源一致 → AUTO_PASS", v["dia"]["verdict"] == "AUTO_PASS", v["dia"])
check("feature_votes: kind 只有圆一条 → SINGLE", v["kind"]["verdict"] == "SINGLE", v["kind"])
check("feature_votes: tol 只有文本一条 → SINGLE", v["tol"]["verdict"] == "SINGLE", v["tol"])

f2 = {"fid": "F002", "kind": "unknown",
      "_evidence": {"measurement": 54.0, "text_dia": 45.0, "dim_ref": "x",
                    "circle_dia": None, "kind_avail": 1, "tol_raw": tc.parse("H7")}}
v2 = ev.feature_votes(f2)
check("feature_votes: 文本与 measurement 不一致 → dia=CONFLICT（text override）",
      v2["dia"]["verdict"] == "CONFLICT", v2["dia"])
check("feature_votes: 无圆 → kind=NO_EVIDENCE", v2["kind"]["verdict"] == "NO_EVIDENCE", v2["kind"])

# ============ 4. L4 工单 ============
q = ev.l4_queue([f, f2])
check("L4 工单：两条都进（kind 与 tol 都定不了）", len(q) == 2, len(q))
check("L4 工单：每条都写清『为什么升级』与『该查什么』",
      all(p.get("why") and p.get("ask") for x in q for p in x["pending"]))
check("L4 工单：ask 写成问题而不是字段名（否则 L4 只会复述）",
      all("？" in p["ask"] for x in q for p in x["pending"]))
_f1 = next(x for x in q if x["fid"] == "F001")
check("L4 工单：已定论的字段不进队列（F001 的 dia 是 AUTO_PASS，不在）",
      {p["field"] for p in _f1["pending"]} == {"kind", "tol"}, _f1)
_f2 = next(x for x in q if x["fid"] == "F002")
check("L4 工单：冲突字段必须进（F002 的 dia 是 CONFLICT）",
      "dia" in {p["field"] for p in _f2["pending"]}, _f2)

st = ev.stats(q, [f, f2])
check("统计：字段 6、定论 1（只有 F001 的 dia）、其余进 L4",
      st["fields"] == 6 and st["settled"] == 1 and st["to_l4"] == 5, st)
check("统计：settled_rate = 1/6", abs(st["settled_rate"] - 1 / 6.0) < 1e-3, st)

# ============ 5. dimtype 第二通道（2026-11-26 发现） ============
# DXF dimtype 的 0x80 位是 CAD 的"直径标注"声明。但两套图习惯不同：
# 留出集 60%+ 带位（可用），开发集 39 条 φ 里 37 条线性（不可用——强行投反对票
# 会造 37 条假 CONFLICT）。所以通道可用性按图统计，存 dimtype_usable。
f_ok = {"_evidence": {"measurement": 54.0, "text_dia": 54.0, "dim_ref": "a",
                      "circle_dia": 54.0, "circle_ref": "c",
                      "dimtype_dia": True, "dimtype_usable": True,
                      "tol_raw": None}}
v = ev.feature_votes(f_ok)
check("dimtype 通道开启：圆+类型位一致 → AUTO_PASS（kind 升 ACCEPT）",
      v["kind"]["verdict"] == "AUTO_PASS" and v["kind"]["conf"] == 1.0, v["kind"])

f_con = dict(f_ok)
f_con["_evidence"] = dict(f_ok["_evidence"], dimtype_dia=False)
v = ev.feature_votes(f_con)
check("dimtype=线性但圆在 → CONFLICT（真分歧，该被人看见）",
      v["kind"]["verdict"] == "CONFLICT", v["kind"])

f_no = {"_evidence": {"measurement": 54.0, "text_dia": 54.0, "dim_ref": "a",
                      "circle_dia": None, "circle_ref": None,
                      "dimtype_dia": True, "dimtype_usable": True,
                      "tol_raw": None}}
v = ev.feature_votes(f_no)
check("无圆但 dimtype=直径 → SINGLE（类型位单源，仍不升格）",
      v["kind"]["verdict"] == "SINGLE", v["kind"])

f_dev = {"_evidence": {"measurement": 54.0, "text_dia": 54.0, "dim_ref": "a",
                       "circle_dia": 54.0, "circle_ref": "c",
                       "dimtype_dia": False, "dimtype_usable": False,
                       "tol_raw": None}}
v = ev.feature_votes(f_dev)
check("dimtype 通道不可用（开发集形态）→ 只剩圆一票 SINGLE，不造假冲突",
      v["kind"]["verdict"] == "SINGLE" and v["kind"]["n"] == 1, v["kind"])

# 开发集实测：39 条 φ 里 37 条 dimtype=线性 → 通道判不可用，kind 不出假冲突
import feature_extract as fe  # noqa: E402
r = fe.extract(os.path.join(ROOT, "external-refs", "ocr", "testdata",
                            "_codex_dwg_audit_20261014", "ascii_dxf",
                            "CAD图纸集_T01-T05.dxf"))
_d = r["stats"]["field_detail"]["kind"]
check("开发集实测：dimtype 通道关闭，kind 无假 conflict（inferred 18 + unknown 21）",
      _d["conflict"] == 0 and _d["inferred"] == 18 and _d["unknown"] == 21, _d)

print("EVIDENCE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
