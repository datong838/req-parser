# -*- coding: utf-8 -*-
"""四态出口（outcome）—— TDD 先行测试。

四态语义（D-20/D-21）：
  extracted    机器自证通过（多源一致 / 确定性直读 / 几何唯一命中）
  need_confirm 单源无佐证 / 几何冲突 / 单侧公差，fail-closed
  conflict     真冲突（多家读出不同值）
  aux          非标注域（文字/结构/序号/碎片）

**权威来源是注册表 schema/reason_codes.json 的 disposition 字段，不是码名。**
探针（2026-12-10）实测纠错三例：
  ① `C014_GEOM_AUTHORITY_CONFLICT` 名字带 CONFLICT，disposition 却是 **need_confirm**
  ② `C009_OFFSET_AMBIGUOUS` 是「存原值 + 换算责任在 KB」，也是 need_confirm，不是 conflict
  ③ `C015_GRANULARITY_DIFF` 是 `accept(provisional)` —— 19 条 `ACCEPT+C015` 判 conflict 是误判
  → 按码名猜 = 冲突 71 条；按 disposition = 真冲突只有 C004 那几十条。

纪律：本函数**只读**，不改 domain / status / review_required。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import outcome as O  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def it(tok="10", dom="dimension", status="SINGLE", review=True, reason=None, decision=None):
    return {"token": tok, "domain": dom, "status": status, "review_required": review,
            "l4": ({"reason_code": reason, "decision": decision}
                   if (reason or decision) else {})}


# ================================================================ 域边界
print("[1] 非标注域一律 aux")
for dom in ("text", "aux", "seq_mark", "label", "kv", "other", "date", "scale",
            "text_en", "view_mark", "datum"):
    check("%s -> aux" % dom, O.classify(it(dom=dom)) == "aux", O.classify(it(dom=dom)))

# ================================================================ 注册表驱动
print("[2] 按 disposition 映射（不是按码名猜）")
check("C004_CONTRADICT -> conflict（唯一真冲突码）",
      O.classify(it(reason="C004_CONTRADICT")) == "conflict",
      O.classify(it(reason="C004_CONTRADICT")))
check("① C014 名字带 CONFLICT 但 disposition=need_confirm",
      O.classify(it(tok="876.5±0.5", reason="C014_GEOM_AUTHORITY_CONFLICT")) == "need_confirm",
      O.classify(it(reason="C014_GEOM_AUTHORITY_CONFLICT")))
check("② C009 单侧公差 disposition=存原值 -> need_confirm（不是 conflict）",
      O.classify(it(reason="C009_OFFSET_AMBIGUOUS")) == "need_confirm",
      O.classify(it(reason="C009_OFFSET_AMBIGUOUS")))
check("③ C015 粒度差异 disposition=accept -> extracted（19 条实测不误判）",
      O.classify(it(status="ACCEPT", review=False,
                    reason="C015_GRANULARITY_DIFF", decision="accept")) == "extracted")

print("[3] 其余 need_confirm 码")
for rc in ("C001_SINGLE_SOURCE", "C002_TWO_SOURCE_NO_ARB", "C003_L4_NO_DECISION",
           "C005_OCR_GAP_VALUE", "C006_THREAD_GENDER_INFERRED", "C007_UNIT_OUT_OF_RANGE",
           "C010_TOL_UNPARSED", "C011_KB_REJECTED", "C012_AMBIGUOUS_REF",
           "C019_GRAMMAR_ILLEGAL", "C022_FOCUS_SYMBOL_SINGLE"):
    check("%s -> need_confirm" % rc.split("_")[0],
          O.classify(it(reason=rc)) == "need_confirm", O.classify(it(reason=rc)))

print("[4] 其余 accept 码")
for rc in ("C013_GEOM_AUTHORITY_MATCH", "C016_STRUCT_CORROBORATION",
           "C017_NUM_TRUNCATED", "C018_CONTAINER_READ", "C020_GRAMMAR_FILTER",
           "C021_FOCUS_SYMBOL_REFILL"):
    check("%s -> extracted" % rc.split("_")[0],
          O.classify(it(status="ACCEPT", reason=rc)) == "extracted", O.classify(it(reason=rc)))

print("[5] aux 码（域重判类）")
for rc in ("C023_OCR_NOISE_FRAGMENT", "C024_SEQ_INDEX_AUX", "C025_NON_DIMENSION_TEXT",
           "C026_META_LABEL", "C027_ORPHAN_TOL_FRAGMENT", "C008_FIELD_NOT_IN_CONTRACT"):
    check("%s -> aux" % rc.split("_")[0],
          O.classify(it(reason=rc)) == "aux", O.classify(it(reason=rc)))

# ================================================================ 无码兜底（按 status）
print("[6] 无 reason_code 时按 status 兜底")
for st in ("ACCEPT", "AUTO_PASS", "DIRECT", "GEOM_ACCEPT"):
    check("%s -> extracted" % st, O.classify(it(status=st, review=False)) == "extracted",
          O.classify(it(status=st, review=False)))
for st in ("SINGLE", "ASYM_TOLERANCE", "SYMBOL_SUSPECT"):
    check("%s -> need_confirm" % st, O.classify(it(status=st)) == "need_confirm",
          O.classify(it(status=st)))
check("CONFLICT 状态无码 -> conflict", O.classify(it(status="CONFLICT")) == "conflict")
for st in ("NOISE", "OCR_NOISE", "STRUCT_EVIDENCE"):
    check("%s -> aux" % st, O.classify(it(status=st)) == "aux", O.classify(it(status=st)))

print("[7] form_tol + ACCEPT 无 l4（53 条实测）")
check("form_tol/ACCEPT/无 l4 -> extracted",
      O.classify(it(dom="form_tol", status="ACCEPT", review=False)) == "extracted")

# ================================================================ 兜底与纪律
print("[8] fail-closed 兜底")
check("未知 status -> need_confirm", O.classify(it(status="ZZZ")) == "need_confirm",
      O.classify(it(status="ZZZ")))
check("空 status -> need_confirm", O.classify(it(status="")) == "need_confirm")
check("空 item -> need_confirm", O.classify({}) == "need_confirm", O.classify({}))
check("未知 reason_code 不猜成 extracted",
      O.classify(it(status="SINGLE", reason="C999_NOT_EXIST")) == "need_confirm",
      O.classify(it(status="SINGLE", reason="C999_NOT_EXIST")))

print("[9] 只读：不许改 domain/status/review_required")
x = it(tok="2026.0", dom="dimension", status="SINGLE", review=True)
before = dict(x)
O.classify(x)
check("domain 未改", x["domain"] == before["domain"])
check("status 未改", x["status"] == before["status"])
check("review_required 未改", x["review_required"] == before["review_required"])
check("无新增键", set(x) == set(before), str(set(x) - set(before)))

print("[10] 注册表覆盖：C 段每个码都必须有 outcome")
missing = O.missing_codes()
check("C 段 27 个码全部登记了 outcome", not missing, str(missing))

print("[11] 完备性：域 × 状态 × 决策 全组合都有值")
ALLOWED = {"extracted", "need_confirm", "conflict", "aux"}
doms = ["dimension", "form_tol", "tolerance", "range", "datum", "text", "aux", "seq_mark"]
sts = ["ACCEPT", "AUTO_PASS", "DIRECT", "GEOM_ACCEPT", "SINGLE", "ASYM_TOLERANCE",
       "SYMBOL_SUSPECT", "CONFLICT", "C014_CONFLICT", "STRUCT_EVIDENCE", "OCR_NOISE",
       "NOISE", "", "ZZZ"]
bad = []
for d in doms:
    for s in sts:
        for dc in (None, "accept", "need_confirm", "not_required"):
            v = O.classify(it(dom=d, status=s, decision=dc))
            if v not in ALLOWED:
                bad.append((d, s, dc, v))
check("8 域 × 14 状态 × 4 决策 全部合法", not bad, str(bad[:5]))

print("[12] 幂等")
check("幂等", O.classify(it(status="SINGLE")) == O.classify(it(status="SINGLE")))

# ================================================================ 汇总
badr = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("FAIL %s  %s" % (name, detail))
print("OUTCOME TEST %d/%d" % (len(results) - len(badr), len(results)))
sys.exit(1 if badr else 0)
