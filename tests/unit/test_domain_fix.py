# -*- coding: utf-8 -*-
"""domain_fix 单测（轮次 36）。

真样本来自批次契约；合成样本只用于锁住"缺证据不许动"的边界。
"""

import copy
import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import domain_fix as D  # noqa: E402

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def ok_(name, cond, detail=""):
    results.append((name, bool(cond), "" if cond else detail))


def it(tok, dom="dimension", bbox=None, rev=False, votes=None):
    return {"token": tok, "domain": dom, "bbox": bbox or [100, 100, 200, 130],
            "page": 1, "review_required": rev,
            "votes": votes or {"hunyuan_l2": tok, "paddle_l1": tok}}


def doc_of(items, ranges=None):
    d = {"items": items, "review_queue": [], "aux_queue": [],
         "counts": {"items": len(items), "review": 0, "review_annotation": 0,
                    "review_aux": 0, "review_groups": 0, "by_status": {}}}
    if ranges:
        d["extra"] = {"tol_tables": [{"entries": [{"range": r} for r in ranges]}]}
    return d


# ================================================================ [1] 判据：有证据才动
print("[1] 判据（有证据才动）")

# --- ① 公差表区间：字面命中才动 ---
check("[1] 5> 且 tol_tables 有 '5>' → range",
      D.judge(it("5>"), doc_of([it("5>")], ranges=["5>", "6~15"]))[0], "range")
check("[1] 5> 但 tol_tables 没有 → 不动",
      D.judge(it("5>"), doc_of([it("5>")], ranges=["6~15"]))[0], None)
check("[1] 5> 且无 tol_tables → 不动",
      D.judge(it("5>"), doc_of([it("5>")]))[0], None)
check("[1] 120< 字面命中 → range",
      D.judge(it("120<"), doc_of([it("120<")], ranges=["120<"]))[0], "range")
# 子串不算：tol_tables 有 '15' 不能让 '5>' 通过（口径要求字面相等）
check("[1] 子串不算（'5>' vs '15'）",
      D.judge(it("5>"), doc_of([it("5>")], ranges=["15"]))[0], None)

# --- ② 轮廓度：必须邻近 form_tol ---
_near_ft = [it("0.6M", bbox=[100, 100, 200, 130]), it("0.6", "form_tol", bbox=[230, 100, 300, 130])]
check("[1] 0.6M + 邻近 form_tol → form_tol",
      D.judge(_near_ft[0], doc_of(_near_ft))[0], "form_tol")
_far_ft = [it("0.6M", bbox=[100, 100, 200, 130]), it("0.6", "form_tol", bbox=[2000, 2000, 2100, 2030])]
check("[1] 0.6M + form_tol 在 2000px 外 → 不动",
      D.judge(_far_ft[0], doc_of(_far_ft))[0], None)
check("[1] 0.6M 无任何 form_tol → 不动",
      D.judge(it("0.6M"), doc_of([it("0.6M")]))[0], None)
# 同值才算旁证：别的数值的 form_tol 不行
_other_num = [it("0.6M", bbox=[100, 100, 200, 130]), it("0.8", "form_tol", bbox=[230, 100, 300, 130])]
check("[1] form_tol 数值不同 → 不动",
      D.judge(_other_num[0], doc_of(_other_num))[0], None)

# --- ③ 试验时长：必须邻近试验语境 ---
_near_ctx = [it("96（h）", bbox=[100, 100, 200, 130]),
             it("中性盐雾试验", "text", bbox=[210, 100, 400, 130])]
check("[1] 96（h）+ 邻近盐雾语境 → text",
      D.judge(_near_ctx[0], doc_of(_near_ctx))[0], "text")
_far_ctx = [it("96（h）", bbox=[100, 100, 200, 130]),
            it("中性盐雾试验", "text", bbox=[3000, 3000, 3200, 3030])]
check("[1] 96（h）+ 语境在 3000px 外 → 不动",
      D.judge(_far_ctx[0], doc_of(_far_ctx))[0], None)
check("[1] 96（h）无语境 → 不动",
      D.judge(it("96（h）"), doc_of([it("96（h）")]))[0], None)

# --- ④ 序号列表 ---
check("[1] 1、2 → text", D.judge(it("1、2"), doc_of([it("1、2")]))[0], "text")
check("[1] 顿号列表不需要旁证（0 误伤已验证）", D.judge(it("3、4"), doc_of([]))[0], "text")

# --- ⑤ 料号：复用 C026 ---
check("[1] 料号 26111A00265- → aux",
      D.judge(it("26111A00265-"), doc_of([]))[0], "aux")

# ================================================================ [2] 缺证据/域不符：一律不动
print("[2] 必须不动的")

for tok in ("1 0  8", "F299.5", "0.1x13±0.1", "176-07±0.1", "196-16±0.3", "23", "6~15"):
    check("[2] %r 不动" % tok, D.judge(it(tok), doc_of([it(tok)]))[0], None)

# 非 dimension 域一律不动（C026 在全批会命中 20 条 date/label）
for dom in ("date", "label", "aux", "text", "other", "form_tol"):
    check("[2] %s 域不动" % dom,
          D.judge(it("26111A00265-", dom=dom), doc_of([]))[0], None)

# ================================================================ [3] 只改 domain
print("[3] 只改 domain，不碰别的")

d3 = doc_of([it("26111A00265-", rev=False)])
_before = copy.deepcopy(d3["items"][0])
D.apply(d3)
_after = d3["items"][0]
check("[3] domain 变了", _after["domain"], "aux")
check("[3] review_required 不变", _after["review_required"], _before["review_required"])
check("[3] status 不变", _after.get("status"), _before.get("status"))
check("[3] votes 不变", _after["votes"], _before["votes"])
check("[3] 留痕 domain_fix.from", _after["domain_fix"]["from"], "dimension")
check("[3] 留痕 domain_fix.why", _after["domain_fix"]["why"], "meta_label_c026")

# rev=True 的条目移出标注域后，队列同步（重建）且**总数不变**
d4 = doc_of([it("24(h)", rev=True),
             it("中性盐雾试验", "text", bbox=[210, 100, 400, 130], rev=False)])
d4["items"][1]["bbox"] = [210, 100, 400, 130]
d4["review_queue"] = [d4["items"][0]]
n4 = D.apply(d4)
check("[3] 时长移出标注域", n4, 1)
check("[3] 移出后不在标注队列", len(d4["review_queue"]), 0)
check("[3] 但进了 aux 队列（人仍能看到）", len(d4["aux_queue"]), 1)
check("[3] review_required 仍是 True", d4["items"][0]["review_required"], True)
check("[3] counts 已同步", d4["counts"]["review_annotation"], 0)

# ================================================================ [4] 幂等
print("[4] 幂等")

d5 = doc_of([it("5>"), it("1、2")], ranges=["5>"])
check("[4] 首轮移动 2 条", D.apply(d5), 2)
check("[4] 次轮 0 条", D.apply(d5), 0)
check("[4] 条数不变", len(d5["items"]), 2)

# ================================================================ [5] 真实契约不变量
print("[5] 真实契约")

_pend, _scanned = [], 0
if os.path.isdir(BASE):
    for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
        try:
            doc = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        dem = cp.replace(BASE + os.sep, "").split(os.sep)[0]
        for x in doc.get("items") or []:
            _scanned += 1
            nd, why = D.judge(x, doc)
            if nd:
                _pend.append((dem, x.get("token"), x.get("domain"), nd))

ok_("[5] 扫到真实条目", _scanned > 2000, "scanned=%d" % _scanned)
check("[5] dimension 域里已无「该移未移」的条目", _pend, [])

# 目标条目必须已经落到正确域
_expect = {"26111A00265-": "aux", "23192A01657-": "aux", "5>": "range",
           "10>": "range", "120<": "range", "96（h）": "text", "144（h）": "text",
           "1、2": "text"}
_wrong = []
for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
    try:
        doc = json.load(open(cp, encoding="utf-8"))
    except Exception:
        continue
    for x in doc.get("items") or []:
        t = (x.get("token") or "").strip()
        if t in _expect and x.get("domain") != _expect[t]:
            _wrong.append((t, x.get("domain"), _expect[t]))
check("[5] 目标条目都已落到正确域", _wrong, [])

# 负向：被证据挡掉的必须**仍在** dimension 域
_kept = {}
for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
    if "10 L97" not in cp and "5 H67A" not in cp and "2 M50" not in cp:
        continue
    try:
        doc = json.load(open(cp, encoding="utf-8"))
    except Exception:
        continue
    for x in doc.get("items") or []:
        t = (x.get("token") or "").strip()
        if t in ("0.6M", "1 0  8", "F299.5"):
            _kept.setdefault(t, []).append(x.get("domain"))
check("[5] L97 0.6M 仍在 dimension（无邻近旁证，不许动）", _kept.get("0.6M"), ["dimension"])
check("[5] 1 0  8 仍在 dimension", _kept.get("1 0  8"), ["dimension"])
check("[5] F299.5 仍在 dimension", _kept.get("F299.5"), ["dimension"])

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, oke, detail in results:
    if not oke:
        print("  FAIL %s  %s" % (name, detail))
print("\nDOMAIN_FIX TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                     "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
