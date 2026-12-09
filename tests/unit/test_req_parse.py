# -*- coding: utf-8 -*-
"""test_req_parse.py —— RP-03：契约 → req-parse/0.1 投影（只投登记字段、状态单向、裸坐标不进）。

样本形态取自 2026-12-07 的 10 件基线契约：标题栏 kv（Material:…）、
技术条款整句（`1. 未标注公差请参照一般公差表。`）、图区编号（`C2`/`D1`）、
坐标行（`X = 2465.37`）、尺寸（`91.3±0.1`）——这些都是真实踩过的误判源。
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import req_parse as RP  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), str(detail)[:220]))


META = {"doc_id": "req-20261207-001", "tenant": "demo", "model": "req-parser/chain",
        "prompt_version": "parse-v0.1", "sha256": "0" * 64,
        "parsed_at": "2026-12-07T00:00:00Z"}


def make_contract(*rows, fields=None):
    """rows = (token, domain, status)。"""
    return {"schema": "contract", "items": [
        {"id": "I%04d" % (i + 1), "token": t, "domain": d, "status": s, "page": 1,
         "dimension": {"nominal": None, "raw": t}}
        for i, (t, d, s) in enumerate(rows)],
        "extra": {"fields": {"fields": fields or {}}}}


# ============ 1. 字段清单与 trace 11 键 ============
DOC_LIST = {
    "feature.kind", "profile.shape", "profile.diameter", "profile.depth",
    "profile.through", "profile.through_mode", "profile.depth_mode",
    "pattern.kind", "pattern.count", "pattern.pcd", "geometry.position",
    "thread.gender", "thread.spec", "thread.pitch",
    "material.grade", "material.heat_treatment", "material.hardness",
    "tolerance.grade", "tolerance.geo[]", "surface.roughness",
    "process.finish", "process.remark", "quantity.total",
    "deliverable.format", "deliverable.drawing_req",
}
check("清单: FIELD_PATHS 与字段清单逐字一致", RP.FIELD_PATHS == DOC_LIST,
      sorted(RP.FIELD_PATHS ^ DOC_LIST))
check("清单: trace 11 键", len(RP.TRACE_KEYS) == 11, len(RP.TRACE_KEYS))
check("清单: trace 成员（除 units）都在 items 路径里",
      set(RP.TRACE_KEYS) - {"units"} <= RP.FIELD_PATHS,
      sorted(set(RP.TRACE_KEYS) - {"units"} - RP.FIELD_PATHS))
check("清单: 外发状态集不含 confirmed",
      "confirmed" not in set(RP.ITEM_STATUS_MAP.values()) | set(RP.FIELD_STATUS_MAP.values()))
check("清单: 四态齐（extracted/need_confirm/conflict/missing）",
      set(RP.ITEM_STATUS_MAP.values()) | set(RP.FIELD_STATUS_MAP.values())
      >= {"extracted", "need_confirm", "conflict", "missing"})

# ============ 2. 形态规则：投得进 ============
c = make_contract(("φ20", "dimension", "AUTO_PASS"),
                  ("深 15", "text", "ACCEPT"),
                  ("通孔", "text", "SINGLE"),
                  ("M20-6H", "text", "ACCEPT"),
                  ("Ra1.6", "text", "SINGLE"),
                  ("20H7", "dimension", "AUTO_PASS"))
d = RP.project(c, META)
paths = {i["path"]: i for i in d["items"]}
check("规则: φ20 → profile.diameter=20", paths.get("profile.diameter", {}).get("value") == 20.0,
      paths.get("profile.diameter"))
check("规则: 深 15 → profile.depth=15", paths.get("profile.depth", {}).get("value") == 15.0,
      paths.get("profile.depth"))
check("规则: 通孔 → profile.through=True", paths.get("profile.through", {}).get("value") is True,
      paths.get("profile.through"))
check("规则: M20-6H → thread.spec 原文", paths.get("thread.spec", {}).get("value") == "M20-6H",
      paths.get("thread.spec"))
check("规则: Ra1.6 → surface.roughness=1.6",
      paths.get("surface.roughness", {}).get("value") == 1.6, paths.get("surface.roughness"))
check("规则: 20H7 → tolerance.grade=H7", paths.get("tolerance.grade", {}).get("value") == "H7",
      paths.get("tolerance.grade"))
check("规则: 一条 token 只出一项（6 token → 6 条）", len(d["items"]) == 6, len(d["items"]))
check("规则: 投影结果过 schema", RP.validate(d) == [], RP.validate(d))

# ============ 3. 图区编号/尺寸数值不误判 ============
c2 = make_contract(("C2", "grade_mark", "ACCEPT"), ("D1", "grade_mark", "ACCEPT"),
                   ("91.3±0.1", "dimension", "AUTO_PASS"),
                   ("310.2", "dimension", "AUTO_PASS"))
d2 = RP.project(c2, META)
check("误判闸: 图区编号 C2/D1 不进 tolerance.grade",
      [i for i in d2["items"] if i["path"] == "tolerance.grade"] == [],
      [i["value"] for i in d2["items"]])
check("误判闸: 普通数值尺寸不投 diameter（无 φ）",
      [i for i in d2["items"] if i["path"] == "profile.diameter"] == [],
      [i["path"] for i in d2["items"]])
check("误判闸: 小数点尺寸不当技术条款进 unmapped",
      all("91.3" not in u["raw_text"] for u in d2["unmapped_phrases"]),
      [u["raw_text"] for u in d2["unmapped_phrases"]])

# 三条真实踩过的坑（2026-12-07 基线 10 件实测）
d3a = RP.project(make_contract(("6-Φ8.5 ±0.1", "dimension", "SINGLE")), META)
check("N-值坑: 6-Φ8.5 取 8.5（6 是件数，不是直径）",
      [i["value"] for i in d3a["items"] if i["path"] == "profile.diameter"] == [8.5],
      d3a["items"])
d3b = RP.project(make_contract(("4-M6", "text", "SINGLE")), META)
check("螺纹: 4-M6 → M6（件数前缀不吞）",
      [i["value"] for i in d3b["items"] if i["path"] == "thread.spec"] == ["M6"],
      d3b["items"])
d3c = RP.project(make_contract(("Name:外管组(L)外管+贴布+架桥剂G68 DS/M", "kv", "SINGLE")), META)
check("螺纹: 架桥剂G68 不是螺纹（胶水牌号）",
      [i for i in d3c["items"] if i["path"] == "thread.spec"] == [], d3c["items"])
d3d = RP.project(make_contract(("G1/2", "text", "ACCEPT")), META)
check("螺纹: 管螺纹 G1/2 整串保留",
      [i["value"] for i in d3d["items"] if i["path"] == "thread.spec"] == ["G1/2"],
      d3d["items"])
check("材料: ASSY 不投 material.grade（装配标记不是牌号）",
      [i for i in RP.project(make_contract(
          fields={"material": {"value": "ASSY", "status": "confirmed", "evidence": [],
                               "candidates": ["ASSY"]}}), META)["items"]
       if i["path"] == "material.grade"] == [])

# ============ 4. 裸坐标不进 items、也不进 unmapped ============
c3 = make_contract(("X = 2465.37", "coord", "AUTO_PASS"),
                   ("Y = -756.16", "coord", "AUTO_PASS"))
d3 = RP.project(c3, META)
check("裸坐标: 不投 items", d3["items"] == [], d3["items"])
check("裸坐标: 不进 unmapped（它是读数位置，不是需求措辞）",
      d3["unmapped_phrases"] == [], d3["unmapped_phrases"])
check("裸坐标: 投影结果仍过 schema", RP.validate(d3) == [], RP.validate(d3))

# ============ 5. 状态单向降级 ============
c4 = make_contract(("M8", "text", "CONFLICT"), ("M10", "text", "SINGLE"))
d4 = RP.project(c4, META)
st = {i["value"]: i["status"] for i in d4["items"]}
check("状态: CONFLICT 无对端 item → need_confirm（不造 conflict_with）",
      st.get("M8") == "need_confirm", st)
check("状态: 冲突降级在 note 写明理由",
      "conflict_with" in [i for i in d4["items"] if i["value"] == "M8"][0].get("note", ""),
      [i for i in d4["items"] if i["value"] == "M8"][0].get("note"))
check("状态: SINGLE → need_confirm", st.get("M10") == "need_confirm", st)
check("状态: 外发 JSON 无 confirmed 字面",
      "confirmed" not in json.dumps(d4, ensure_ascii=False),
      [i["status"] for i in d4["items"]])
check("状态: 任何 conflict 必带 conflict_with（schema 不变量）",
      all("conflict_with" in i for i in d4["items"] if i["status"] == "conflict"),
      [(i["status"], sorted(i)) for i in d4["items"]])
c5 = make_contract(("M12", "text", "OCR_NOISE"))
check("状态: OCR_NOISE 不投（噪声桶不上交付）", RP.project(c5, META)["items"] == [],
      RP.project(c5, META)["items"])

# ============ 6. trace：单值回指 / 多值不选边 ============
d6 = RP.project(make_contract(("M20-6H", "text", "ACCEPT")), META)
check("trace: 单值 thread.spec 回指 item",
      d6["trace"]["thread.spec"] == {"value": "M20-6H", "item_ids": ["i001"]},
      d6["trace"]["thread.spec"])
d7 = RP.project(make_contract(("φ20", "dimension", "ACCEPT"), ("φ30", "dimension", "ACCEPT")), META)
check("trace: 两个直径 → 不选边（null）", d7["trace"]["profile.diameter"] is None,
      d7["trace"]["profile.diameter"])
check("trace: 两个直径都在 items（不丢）",
      sorted(i["value"] for i in d7["items"] if i["path"] == "profile.diameter") == [20.0, 30.0],
      [i["value"] for i in d7["items"]])
check("trace: units 无回指 → null（不造值）", d7["trace"]["units"] is None, d7["trace"]["units"])
check("trace: 11 键齐全", list(d7["trace"]) == list(RP.TRACE_KEYS), list(d7["trace"]))

# ============ 7. 未登记措辞进 unmapped_phrases ============
c8 = make_contract(("1. 未标注公差请参照一般公差表。", "text", "ACCEPT"),
                   ("6. 韦伯硬度≥12°。", "text", "ACCEPT"),
                   ("普通说明文字", "text", "ACCEPT"))
d8 = RP.project(c8, META)
um = {u["raw_text"]: u for u in d8["unmapped_phrases"]}
check("unmapped: 技术条款整句被暴露", "1. 未标注公差请参照一般公差表。" in um, list(um))
check("unmapped: 理由写明不造字段名", "不判定" in um.get("1. 未标注公差请参照一般公差表。", {}).get("reason", ""),
      um.get("1. 未标注公差请参照一般公差表。"))
check("unmapped: 带证据（page/locator/quote）",
      set(um["6. 韦伯硬度≥12°。"]["evidence"]) == {"page", "locator", "quote"},
      um.get("6. 韦伯硬度≥12°。"))
check("unmapped: 普通说明文字不硬塞", "普通说明文字" not in um, sorted(um))
check("unmapped: 投影结果过 schema", RP.validate(d8) == [], RP.validate(d8))

# ============ 8. 同值去重（一条 item + 重复数） ============
c9 = make_contract(("M20-6H", "text", "ACCEPT"), ("M20-6H", "text", "ACCEPT"))
d9 = RP.project(c9, META)
check("去重: 同值两条 token 只出一条 item", len(d9["items"]) == 1, len(d9["items"]))
check("去重: note 写明重复处数与回指", "同值重复 2 处" in d9["items"][0].get("note", ""),
      d9["items"][0].get("note"))

# ============ 9. 字段投影接入（material.grade） ============
c10 = make_contract(("Material:AL6063-T5", "kv", "ACCEPT"),
                    fields={"material": {"value": "AL6063-T5", "status": "confirmed",
                                         "source": "kv", "evidence": ["I0001"],
                                         "candidates": ["AL6063-T5"]}})
d10 = RP.project(c10, META)
mg = [i for i in d10["items"] if i["path"] == "material.grade"]
check("字段: material 投成 material.grade", len(mg) == 1, mg)
check("字段: confirmed 降级为 extracted", mg and mg[0]["status"] == "extracted", mg)
check("字段: 证据回指原 item", mg and mg[0]["evidence"]["locator"] == "item:I0001", mg)
c11 = make_contract(fields={"material": {"value": "AL6063-T5", "status": "inferred",
                                        "source": "filename", "evidence": [], "candidates": []}})
check("字段: inferred → need_confirm",
      RP.project(c11, META)["items"][0]["status"] == "need_confirm",
      RP.project(c11, META)["items"][0])
# 真实踩过：material 两个候选只差一个空格（AL6063-T6 本色 / AL6063-T6本色）
c12 = make_contract(fields={"material": {
    "value": "AL6063-T6 本色", "status": "conflict", "source": "kv",
    "evidence": ["I0001"], "candidates": ["AL6063-T6 本色", "AL6063-T6本色"]}})
mg2 = RP.project(c12, META)["items"][0]
check("字段: conflict → need_confirm（不现场归一两个候选）", mg2["status"] == "need_confirm", mg2)
check("字段: 候选值原样写进 note", "AL6063-T6本色" in mg2.get("note", ""), mg2.get("note"))
check("字段: note ≤80 字", len(mg2.get("note", "")) <= 80, len(mg2.get("note", "")))

# ============ 10. 校验器抓得住（负例必须红） ============
good = RP.project(make_contract(("M20", "text", "ACCEPT")), META)
bad_doc = copy.deepcopy(good)
bad_doc["doc_id"] = "req-2026-001"
check("校验: doc_id 语法错 → E_SCHEMA", any("E_SCHEMA" in x for x in RP.validate(bad_doc)),
      RP.validate(bad_doc)[:2])
bad2 = copy.deepcopy(good)
bad2["items"][0]["status"] = "confirmed"
check("校验: status=confirmed → 红线",
      any("STATUS_CONFIRMED_FORBIDDEN" in x for x in RP.validate(bad2)), RP.validate(bad2)[:2])
bad3 = copy.deepcopy(good)
bad3["items"][0].update({"path": "geometry.position", "value": "X = 2514.59"})
check("校验: 裸坐标进 geometry.position → 红线",
      any("E_BARE_COORD" in x for x in RP.validate(bad3)), RP.validate(bad3)[:2])
bad4 = copy.deepcopy(good)
bad4["items"][0]["path"] = "material.weight"
check("校验: 未登记 path → 红线",
      any("E_PATH_UNREGISTERED" in x for x in RP.validate(bad4)), RP.validate(bad4)[:2])
bad5 = copy.deepcopy(good)
bad5["items"][0]["evidence"]["quote"] = "x" * 41
check("校验: quote 超 40 → E_SCHEMA", any("E_SCHEMA" in x for x in RP.validate(bad5)),
      RP.validate(bad5)[:2])
try:
    RP.build(make_contract(("M20", "text", "ACCEPT")), {"doc_id": "req-20261207-001"})
    raised = False
except ValueError:
    raised = True
check("组包闸: meta 缺项 → 抛错（不造默认值）", raised)

# ============ 11. 确定性 + 长 token 截断 ============
d12 = RP.project(make_contract(("M20", "text", "ACCEPT")), META)
d13 = RP.project(make_contract(("M20", "text", "ACCEPT")), META)
check("确定性: 同输入两次投影逐字一致", json.dumps(d12, sort_keys=True) == json.dumps(d13, sort_keys=True))
long_tok = "、".join(["表面不可有毛刺"] * 6)
d14 = RP.project(make_contract((long_tok, "text", "ACCEPT")), META)
check("截断: quote ≤40 字", all(len(i["evidence"]["quote"]) <= 40 for i in d14["items"]),
      [len(i["evidence"]["quote"]) for i in d14["items"]])
check("截断: quote 是原文子串",
      all(i["evidence"]["quote"] in long_tok for i in d14["items"]),
      d14["items"])

# ============ 12. 真产物直配：基线契约（没有则跳过） ============
baseline = os.path.join(ROOT, "out", "baseline_20261203")
hits = []
for dirpath, _, files in os.walk(baseline):
    if "contract.json" in files:
        hits.append(os.path.join(dirpath, "contract.json"))
if hits:
    with open(sorted(hits)[0], encoding="utf-8") as f:
        real = json.load(f)
    real_meta = dict(META, kind="pdf")
    rd = RP.project(real, real_meta)
    check("真产物: 基线契约投影过 schema", RP.validate(rd) == [], RP.validate(rd)[:2])
    check("真产物: items 全部是登记 path",
          all(i["path"] in RP.FIELD_PATHS for i in rd["items"]),
          [i["path"] for i in rd["items"]])
    check("真产物: item_id 连续 i001…",
          [i["item_id"] for i in rd["items"]] == ["i%03d" % n for n in range(1, len(rd["items"]) + 1)],
          [i["item_id"] for i in rd["items"]])
    check("真产物: 未接住措辞被暴露（真实技术条款）", len(rd["unmapped_phrases"]) > 0,
          len(rd["unmapped_phrases"]))
    check("真产物: 无 confirmed 字面", "confirmed" not in json.dumps(rd, ensure_ascii=False))

# ============ 13. 命令行端到端（真契约 → 文件 → schema 校验） ============
if hits:
    import subprocess
    # 沙箱下 tempfile 目录对子进程不可写（PermissionError），固定落到 out/dsh_tmp
    outdir = os.path.join(ROOT, "out", "dsh_tmp", "req_parse_cli")
    os.makedirs(outdir, exist_ok=True)
    outp = os.path.join(outdir, "doc.json")
    p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "project_req_parse.py"),
                        "--contract", sorted(hits)[0], "--out", outp,
                        "--doc-id", "req-20261207-002", "--tenant", "demo",
                        "--sha256", "1" * 64],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=ROOT)
    check("CLI: 退出码 0", p.returncode == 0, (p.stdout or "") + (p.stderr or ""))
    ok = os.path.exists(outp)
    if ok:
        with open(outp, encoding="utf-8") as f:
            wrote = json.load(f)
        check("CLI: 落盘产物再次过 schema", RP.validate(wrote) == [], RP.validate(wrote)[:2])
        check("CLI: 打印摘要含 unmapped 计数", "unmapped=" in (p.stdout or ""), p.stdout)


# ============ 14. 字段映射 4 条 lint（A11 / RP-09）：可跑且能红 ============
check("lint: 4 条入口齐全",
      all(callable(getattr(RP, n, None)) for n in
          ("lint_mapping_coverage", "lint_conversion_trace",
           "lint_bare_coordinate", "lint_status_oneway")))

with open(RP.MAP_TABLE_PATH, encoding="utf-8") as f:
    map_text = f.read()
rows = RP.parse_mapping_rows(map_text)
gaps = RP.parse_gap_handling(map_text)
check("lint覆盖: §三 解析出 11 行", len(rows) == 11, len(rows))
check("lint覆盖: 11 行键与 trace 11 键同名（不多不少）",
      set(r["key"] for r in rows) == set(RP.TRACE_KEYS), [r["key"] for r in rows])
v_real = RP.lint_mapping_coverage()
check("lint覆盖: 真实映射表通过（正例）", v_real == [], v_real[:3])
v_missing = RP.lint_mapping_coverage(rows=rows[:-1], required_keys=RP.TRACE_KEYS, gaps=gaps)
check("lint覆盖: 少一行 → 红",
      any("E_MAP_MISSING" in x for x in v_missing), v_missing[:2])
bad_rows = copy.deepcopy(rows)
for _r in bad_rows:
    if _r["key"] == "thread.gender":
        _r["verdict"] = "❌ **G99**"
v_gap = RP.lint_mapping_coverage(rows=bad_rows, required_keys=RP.TRACE_KEYS, gaps=gaps)
check("lint覆盖: 缺口 G99 在 §八 无处置 → 红",
      any("E_MAP_GAP_HANDLING" in x and "G99" in x for x in v_gap), v_gap[:3])
bad_rows2 = copy.deepcopy(rows)
for _r in bad_rows2:
    if _r["key"] == "profile.diameter":
        _r["local_path"] = "**无**"
v_target = RP.lint_mapping_coverage(rows=bad_rows2, required_keys=RP.TRACE_KEYS, gaps=gaps)
check("lint覆盖: 已映射但本仓无落点 → 红",
      any("E_MAP_NO_TARGET" in x for x in v_target), v_target[:2])


def pcd_doc(note=None, value=100.0):
    doc = copy.deepcopy(good)
    doc["items"] = [{"item_id": "i001", "path": "pattern.pcd", "value": value,
                     "raw_text": "φ100 均布 6-φ8",
                     "evidence": {"page": 1, "locator": "item:I0001",
                                  "quote": "φ100 均布 6-φ8"},
                     "status": "extracted"}]
    if note is not None:
        doc["items"][0]["note"] = note
    doc["trace"] = {k: None for k in RP.TRACE_KEYS}
    doc["trace"]["pattern.pcd"] = {"value": value, "item_ids": ["i001"]}
    return doc


check("lint换算: 正确留痕 `pcd=100 → radius=50` 通过（正例）",
      RP.lint_conversion_trace(pcd_doc("pcd=100 → radius=50")) == [],
      RP.lint_conversion_trace(pcd_doc("pcd=100 → radius=50")))
check("lint换算: 缺留痕 → 红",
      any("E_PCD_TRACE" in x for x in RP.lint_conversion_trace(pcd_doc())),
      RP.lint_conversion_trace(pcd_doc()))
check("lint换算: radius 未 ÷2 → 红",
      any("E_PCD_TRACE" in x for x in RP.lint_conversion_trace(pcd_doc("pcd=100 → radius=100"))),
      RP.lint_conversion_trace(pcd_doc("pcd=100 → radius=100")))
check("lint换算: 留痕 pcd 与值不符 → 红",
      any("E_PCD_TRACE" in x for x in RP.lint_conversion_trace(pcd_doc("pcd=80 → radius=40"))),
      RP.lint_conversion_trace(pcd_doc("pcd=80 → radius=40")))
check("lint换算: ASCII 箭头 `->` 也认",
      RP.lint_conversion_trace(pcd_doc("pcd=100 -> radius=50")) == [],
      RP.lint_conversion_trace(pcd_doc("pcd=100 -> radius=50")))
check("lint换算: validate 总装含该条",
      any("E_PCD_TRACE" in x for x in RP.validate(pcd_doc())), RP.validate(pcd_doc())[:2])

d_bare = copy.deepcopy(good)
d_bare["items"][0].update({"path": "geometry.position", "value": "X = 2514.59"})
check("lint裸坐标: `X = 2514.59` → 红",
      any("E_BARE_COORD" in x for x in RP.lint_bare_coordinate(d_bare)),
      RP.lint_bare_coordinate(d_bare))
d_bare2 = copy.deepcopy(good)
d_bare2["items"][0].update({"path": "geometry.position", "value": "顶面 (top) 偏移"})
check("lint裸坐标: 文字位置引用通过（正例）",
      RP.lint_bare_coordinate(d_bare2) == [], RP.lint_bare_coordinate(d_bare2))

check("lint状态: 四态产物通过（正例）", RP.lint_status_oneway(good) == [],
      RP.lint_status_oneway(good))
d_st = copy.deepcopy(good)
d_st["items"][0]["status"] = "pending"
check("lint状态: 四态外状态 → 红",
      any("E_STATUS_DOMAIN" in x for x in RP.lint_status_oneway(d_st)),
      RP.lint_status_oneway(d_st))
check("lint状态: validate 总装含该条",
      any("E_STATUS_DOMAIN" in x for x in RP.validate(d_st)), RP.validate(d_st)[:2])
check("lint状态: 源表值域只落四态",
      set(RP.ITEM_STATUS_MAP.values()) | set(RP.FIELD_STATUS_MAP.values()) <= RP.OUT_STATUSES)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("REQ_PARSE TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
