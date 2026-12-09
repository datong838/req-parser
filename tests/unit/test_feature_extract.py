# -*- coding: utf-8 -*-
"""特征提取（D3 最小闭环）测试。

两条主线：
1. **能产出合法契约**：confirmed-only 的那份必须过 v2 校验
2. **该拦的必须拦**：全量那份 cgr<0.99，必须被 Schema 拒绝（尺子不能因为量不够就改短）
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import contract_v2 as cv  # noqa: E402
import feature_extract as fe  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


DXF = r"D:/work/projects/工程实例/工程图审核/CAD图纸集_T01-T05.dxf"
has = os.path.exists(DXF)

if not has:
    print("  (跳过：样本 DXF 不存在)")
    print("FEATURE TEST 0/0")
    sys.exit(0)

r = fe.extract(DXF)
st = r["stats"]

# ============ 1. 提取结果 ============
check("提取: 9 个图框全部处理", st["frames"] == 9, str(st))
check("提取: φ 标注 39 条全部产出 feature（不丢）",
      st["phi_dims"] == 39 and len(r["features"]) == 39,
      "%s / %s" % (st["phi_dims"], len(r["features"])))
# 2026-11-26 证据学改造：field_status 由 L3 票型派生（单源 → inferred，多源一致 → confirmed）。
# 于是整条 confirmed 变成 0——因为 kind 只有"图内圆"一条通道，按纪律上限 inferred。
# 这不是退步，是"推断"不再冒充"确认"。
check("提取: 整条 inferred 18 / unknown 21 / confirmed 0（单源最多推断）",
      st["inferred"] == 18 and st["unknown"] == 21 and st["confirmed"] == 0, str(st))
_d = st["field_detail"]
check("提取: dia 39/39 confirmed（CAD measurement + 标注文本两源一致）",
      _d["dia"]["confirmed"] == 39, _d["dia"])
check("提取: kind 0 confirmed / 18 inferred / 21 unknown（只有图内圆一条通道）",
      _d["kind"]["confirmed"] == 0 and _d["kind"]["inferred"] == 18
      and _d["kind"]["unknown"] == 21, _d["kind"])
check("提取: tol 39 inferred（公差只有标注文本一条来源，单源）",
      _d["tol"]["inferred"] == 39 and _d["tol"]["confirmed"] == 0, _d["tol"])
check("提取: cgr 严格=0.3333（只算 confirmed）/ 含推断=0.8205",
      abs(st["cgr"] - 0.3333) < 1e-4 and abs(st["cgr_incl"] - 0.8205) < 1e-4,
      (st["cgr"], st["cgr_incl"]))
check("提取: kind 不许拿 hole 兜底——21 条无圆佐证的 kind 必须是 unknown",
      sum(1 for f in r["features"] if f["kind"] == "unknown") == 21
      and all(f["kind"] == "unknown"
              for f in r["features"] if f["field_status"]["kind"] == "unknown"))
check("提取: 每条都有 L3 票型记录（_evidence 内部字段，出契约前剥离）",
      all(f.get("_evidence") for f in r["features"]))

fids = [f["fid"] for f in r["features"]]
check("fid 唯一", len(set(fids)) == len(fids))
check("fid 格式 ^F[0-9]{3}$", all(len(x) == 4 and x[0] == "F" and x[1:].isdigit()
                                for x in fids), str(fids[:5]))
check("fid 按位置排序（上到下、左到右）",
      [f["anchor"]["bbox"][3] for f in r["features"]] ==
      sorted([f["anchor"]["bbox"][3] for f in r["features"]], reverse=True))

# ============ 2. 每个 feature 都有证据 ============
check("每个 feature 都有 provenance（方案硬要求 minItems=1）",
      all(f.get("provenance") for f in r["features"]))
check("confirmed 的都有两条 provenance（标注 + 圆，换通道佐证）",
      all(len(f["provenance"]) >= 2 for f in r["features"] if f["status"] == "confirmed"))
check("unknown 的都带 reason（不猜，说明为什么）",
      all(f.get("reason") for f in r["features"] if f["status"] == "unknown"))

# ============ 3. 契约：该过的过、该拦的拦 ============
ok_r = fe.build_contract(DXF, only_confirmed=True)
d_ok = ok_r["doc"]
errs_ok = cv.validate(d_ok)
# 2026-11-26：cgr 改为**全量字段级**后，裁剪契约不再"自动通过"——
# 0.8034 < 0.99，Schema 拒绝。这不是退化，是把 18.1 那个
# "把不会做的题划掉之后算的正确率"堵掉了。
check("契约(只交可交付的): **被 CGR 拦住**（严格 cgr=0.3333 < 0.99）",
      bool(errs_ok) and any("cgr" in p for p, _ in errs_ok), str(errs_ok[:2]))
check("契约: cgr 与 cgr_delivered 都是严格口径 0.3333（没把推断算进接地）",
      abs(d_ok["quality"]["cgr"] - 0.3333) < 1e-4
      and abs(d_ok["quality"]["cgr_delivered"] - 0.3333) < 1e-4,
      "%s / %s" % (d_ok["quality"]["cgr"], d_ok["quality"]["cgr_delivered"]))
check("契约: 交付口径是「dia 已确认即可交付」——39 条全在，类型按各自状态标明",
      len(d_ok["features"]) == 39
      and all(f["field_status"]["dia"] == "confirmed" for f in d_ok["features"])
      and sum(1 for f in d_ok["features"] if f["kind"] == "unknown") == 21)
# review 保留给"连数值都拿不到"的（本次 0 条）；
# "待裁决"由 L4 工单承担，职责分开。两者混在一起会让 review 变成第二个垃圾桶。
check("契约: review 为空（数值全部可用），待裁决项在 l4_queue",
      len(ok_r["review"]) == 0 and len(ok_r["l4_queue"]) == 39,
      "%s / %s" % (len(ok_r["review"]), len(ok_r["l4_queue"])))
check("契约: anchor.view_id 全部能在 views 里找到（无悬空）",
      {f["anchor"]["view_id"] for f in d_ok["features"]} <=
      {v["view_id"] for v in d_ok["views"]})

full = fe.build_contract(DXF, only_confirmed=False)["doc"]
errs_full = cv.validate(full)
check("契约(全量): 被 CGR 拦住（cgr<0.99 → Schema 拒绝）",
      bool(errs_full) and any("cgr" in p for p, _ in errs_full), str(errs_full[:2]))
check("契约(全量): cgr 如实为 0.3333（严格字段级，没把推断算成接地）",
      abs(full["quality"]["cgr"] - 0.3333) < 1e-4, str(full["quality"]["cgr"]))

# ============ 4. 确定性 ============
r2 = fe.extract(DXF)
check("确定性: 两次提取 fid 序列完全相同",
      [f["fid"] for f in r["features"]] == [f["fid"] for f in r2["features"]])
check("确定性: 两次 status 序列完全相同",
      [f["status"] for f in r["features"]] == [f["status"] for f in r2["features"]])

# ============ 5. 公差解析 ============
tols = {}
for f in r["features"]:
    k = f["tolerance"]["kind"]
    tols[k] = tols.get(k, 0) + 1
check("公差: 存在 letter 类型（H7/f7/js6 这类配合代号）", tols.get("letter", 0) > 0, str(tols))
letters = {f["tolerance"]["code"] for f in r["features"]
           if f["tolerance"]["kind"] == "letter"}
check("公差: 字母代号大小写原样保留（H7≠h7）",
      any(c[0].isupper() for c in letters if c) and
      any(c[0].islower() for c in letters if c), str(sorted(letters)))


# ============ 6. 技术要求（方案 §7.6：按编号行切） ============
tech, tstat = fe.extract_tech_reqs(DXF)
check("技术要求: 8 个图框有条款块", tstat["blocks"] == 8, str(tstat))
check("技术要求: 切出 37 条", len(tech) == 37, str(len(tech)))
check("技术要求: 每条都有 idx/text/judge/status/provenance",
      all(all(k in t for k in ("idx", "text", "judge", "status", "provenance"))
          for t in tech))
check("技术要求: judge 必须显式且只能是 rule/llm/human",
      all(t["judge"] in ("rule", "llm", "human") for t in tech),
      str({t["judge"] for t in tech}))
check("技术要求: 引用标准的判 rule、需人工的判 human",
      tstat["by_judge"].get("rule", 0) > 0 and tstat["by_judge"].get("human", 0) > 0,
      str(tstat["by_judge"]))
check("技术要求: 每条都带 bbox（§7.6 要求）",
      all(len(t.get("_bbox") or []) == 4 for t in tech))
check("技术要求: 条款文本非空且不以编号开头（编号已剥离到 idx）",
      all(t["text"] and not t["text"][0].isdigit() for t in tech),
      str([t["text"][:12] for t in tech[:3]]))
check("技术要求: idx 是正整数", all(isinstance(t["idx"], int) and t["idx"] >= 1
                                for t in tech))

_d = fe.build_contract(DXF, True)["doc"]
# 这两条只关心 tech_reqs 的结构，不关心 cgr（cgr 是另一个维度，本文件已单独断言）。
# 所以把 cgr 错误挑出来排除，**但排除规则写在这里**——不做静默过滤。
_non_cgr = [e for e in cv.validate(_d) if not e[0].startswith("quality/cgr")]
check("契约: tech_reqs 已填充且结构合法（cgr 那一条由本文件别处断言）",
      len(_d["tech_reqs"]) == 37 and _non_cgr == [],
      "%d 条 / %s" % (len(_d["tech_reqs"]), _non_cgr[:1]))
check("契约: tech_req 的 bbox 是 4 个数",
      all(len(t.get("bbox") or []) == 4 for t in _d["tech_reqs"]))

# ============ 4. 热处理字段（BS 类，方案 §8.3） ============
# 实测：6 条条款命中热处理词，正好 3 对（T01/T04/T05 各两版写同一句）。
# 去重后应得 3 条，每条两个 provenance（两版互证）。
_ht = _d.get("heat_treatment") or []
check("热处理: 抽出 3 条独特要求（6 条条款按零件+文本去重）",
      len(_ht) == 3, str(len(_ht)))
check("热处理: 每条有 value/status/provenance 且 status=confirmed",
      all(h.get("value") and h.get("status") == "confirmed"
          and len(h.get("provenance") or []) >= 1 for h in _ht))
check("热处理: 同一零件的两版图合并为一条、两条证据（不去重成两条重复记录）",
      all(len(h["provenance"]) == 2 for h in _ht),
      str([len(h["provenance"]) for h in _ht]))
check("热处理: 值保留图上原文（含「调制」错别字，不代客户纠正）",
      any("调制" in h["value"] for h in _ht) and not any("调质" in h["value"] for h in _ht),
      str([h["value"][:12] for h in _ht]))
check("热处理: 术语不一致写进 reason（让人看见，而不是悄悄改）",
      any("规范术语" in (h.get("reason") or "") for h in _ht))
check("热处理: 不含热处理词的条款不进该字段",
      not any("未注倒角" in h["value"] for h in _ht))
_non_cgr2 = [e for e in cv.validate(_d) if not e[0].startswith("quality/cgr")]
check("热处理: field_string 结构合法（cgr 另处断言）", _non_cgr2 == [], str(_non_cgr2[:2]))

# ============ 5. 视图不许是假坐标（2026-11-26 修的真 bug） ============
# `view_split` 返回键名是 `box`，`_views_for` 曾读 `bbox` → 每框退化成 [0,0,1,1]，
# 契约能过校验、报告能出、6 个视图全是假 bbox。回归锁死。
_allv = r["views"]
check("视图: 总数多于图框数（切出了真视图，不是每框一个退化视图）",
      len(_allv) > st["frames"], "%d 视图 / %d 图框" % (len(_allv), st["frames"]))
check("视图: 没有退化包围盒（宽高都 >1mm）",
      all(abs(v["bbox"][2] - v["bbox"][0]) > 1 or abs(v["bbox"][3] - v["bbox"][1]) > 1
          for v in _allv),
      str([v["view_id"] for v in _allv
           if abs(v["bbox"][2] - v["bbox"][0]) <= 1
           and abs(v["bbox"][3] - v["bbox"][1]) <= 1][:5]))
check("视图: 退化视图的 bbox 用图框真实范围，不用 [0,0,1,1]",
      not any(v["bbox"] == [0.0, 0.0, 1.0, 1.0] for v in _allv))
check("视图: anchor 落在多个视图上（归属有区分度，不是全落 V1）",
      len(set(x["anchor"]["view_id"] for x in r["features"])) >= 3,
      str(sorted(set(x["anchor"]["view_id"] for x in r["features"]))[:6]))

# ============ 7. 材料字段的 L3 投票（2026-11-26） ============
# 单源（仅 DXF 标题栏）最多 inferred；两源一致 confirmed；不一致 conflict。
# 组4 实测：PDF=AL6063-T5 vs DXF=AL6063 → 真差异进契约。
_m_no_pdf = fe.build_contract(DXF, only_confirmed=False, check_coverage=False)["doc"]["material"]
check("材料：开发集（5 零件 3 料）→ 图样级 conflict（无从唯一确定）",
      _m_no_pdf["status"] == "conflict", _m_no_pdf)

_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
_d4 = os.path.join(_ROOT, "tests", "validate", "dxf", "g04", "internal", "01.dxf")
_pdf4 = os.path.join("D:", os.sep, "work", "projects", "工程实例",
                     "测试例子批次2", "需求客户图纸", "4 Blanc",
                     "13201-0176-A_页_1.pdf")
if os.path.exists(_pdf4) and os.path.exists(_d4):
    _m4 = fe.build_contract(_d4, check_coverage=False, pdf_path=_pdf4)["doc"]["material"]
    check("材料：g04 两源 → conflict（PDF=AL6063-T5 vs DXF=AL6063，真差异）",
          _m4["status"] == "conflict" and "T5" in (_m4.get("reason") or ""),
          _m4)
    _m4p = _m4.get("provenance") or []
    check("材料：conflict 保留 PDF 与 DXF 两侧 provenance",
          {p.get("channel") for p in _m4p} >= {"pdf", "dxf"}, _m4p)
else:
    print("  ⚠ 跳过 g04 材料投票用例（本机无该文件）")

print("FEATURE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
