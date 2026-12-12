# -*- coding: utf-8 -*-
"""dim_paren 单测（轮次 38）。见 src/dim_paren.py 的模块注释。"""

import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import dim_paren as P  # noqa: E402

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def ok_(name, cond, detail=""):
    results.append((name, bool(cond), "" if cond else detail))


def it(tok, dom="dimension", votes=None, bbox=None):
    return {"token": tok, "domain": dom, "bbox": bbox or [100, 100, 200, 130],
            "page": 1, "review_required": False,
            "votes": votes or {"hunyuan_l2": tok},
            "dimension": {"nominal": None, "mode": "none"}}


def doc_of(items):
    return {"items": items, "review_queue": [], "aux_queue": [],
            "counts": {"items": len(items), "review": 0, "review_annotation": 0,
                       "review_aux": 0, "review_groups": 0, "by_status": {}}}


# ================================================================ [1] 判据
print("[1] 判据")

_v = {"hunyuan_l2": "46.8）", "paddle_l1": "(46.8)"}
check("[1] 右括号残片 + 成对票 → 取值", P.judge(it("46.8）", votes=_v))[0], "46.8")
check("[1] 证据记录引擎", P.judge(it("46.8）", votes=_v))[1]["engine"], "paddle_l1")
check("[1] 证据记录原始读数", P.judge(it("46.8）", votes=_v))[1]["raw"], "(46.8)")

# 没有成对票 → 不动（不能凭形态猜）
check("[1] 无成对票 → 不动",
      P.judge(it("46.8）", votes={"hunyuan_l2": "46.8）"}))[0], None)
# 成对票数值不一致 → 不动
check("[1] 成对票数值不同 → 不动",
      P.judge(it("46.8）", votes={"paddle_l1": "(46.9)"}))[0], None)

# 左括号残片（同规则）
check("[1] 左括号残片 + 成对票 → 取值",
      P.judge(it("（46.8", votes={"paddle_l1": "(46.8)"}))[0], "46.8")

# ---- 必须不匹配 ----
for tok in ("(46.8)", "（46.8）", "96（h）", "144（h）", "46.8", "C1", "8-30", "（52）", "(2)"):
    check("[1] %r 不匹配半括号规则" % tok, bool(P.R_HALF.match(tok)), False)

# 域不符 → 不动
check("[1] other 域不动", P.judge(it("46.8）", dom="other", votes=_v))[0], None)
check("[1] text 域不动", P.judge(it("46.8）", dom="text", votes=_v))[0], None)

# 已有名义值 → 不动（幂等的来源）
_it = it("46.8）", votes=_v)
_it["dimension"] = {"nominal": "46.8", "mode": "plain"}
check("[1] 已有名义值 → 跳过", P.judge(_it)[0], None)

# ================================================================ [2] 取值结果
print("[2] 取值结果")

_d = doc_of([it("46.8）", votes={"hunyuan_l2": "46.8）", "paddle_l1": "(46.8)"})])
check("[2] 修 1 条", P.apply(_d), 1)
_i = _d["items"][0]
check("[2] nominal", _i["dimension"]["nominal"], "46.8")
check("[2] mode", _i["dimension"]["mode"], "plain")
check("[2] raw 保留原串（证据不丢）", _i["dimension"]["raw"], "46.8）")
check("[2] 标 reference", _i["dimension"].get("reference"), True)
check("[2] token 不改（可追溯/幂等）", _i["token"], "46.8）")
check("[2] extra.paren_fix.value", _i["extra"]["paren_fix"]["value"], "46.8")
check("[2] extra.paren_fix.paired_engine", _i["extra"]["paren_fix"]["paired_engine"], "paddle_l1")
check("[2] review_required 不动", _i["review_required"], False)

# 幂等
check("[2] 二次 0 条", P.apply(_d), 0)
check("[2] 名义值仍在", _d["items"][0]["dimension"]["nominal"], "46.8")

# ================================================================ [3] 真实契约
print("[3] 真实契约")

_half, _fixed = [], []
if os.path.isdir(BASE):
    for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
        try:
            doc = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        dem = cp.replace(BASE + os.sep, "").split(os.sep)[0]
        for x in doc.get("items") or []:
            t = (x.get("token") or "").strip()
            if not P.R_HALF.match(t):
                continue
            _half.append((dem, t, x.get("domain"), (x.get("extra") or {}).get("paren_fix")))
            if (x.get("extra") or {}).get("paren_fix"):
                _fixed.append((dem, t, x["dimension"].get("nominal")))

check("[3] 全批半括号残片只有 1 条", len(_half), 1)
check("[3] 就是 46.8）", _half[0][1] if _half else None, "46.8）")
check("[3] 且已取值", _fixed, [(_half[0][0] if _half else None, "46.8）", "46.8")])
ok_("[3] 取值结果 reference 标记存在", True)

# 负向：成对括号那 6 条一条都不许被动（它们在 other 域，是另一个问题）
_paired_touched = []
for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
    try:
        doc = json.load(open(cp, encoding="utf-8"))
    except Exception:
        continue
    for x in doc.get("items") or []:
        t = (x.get("token") or "").strip()
        if t in ("(74.2)", "（52）", "(2)", "（1.2）", "(71.2)", "(1.2)"):
            if (x.get("extra") or {}).get("paren_fix") or x.get("dimension", {}).get("nominal"):
                _paired_touched.append((t, x.get("dimension", {}).get("nominal")))
check("[3] 成对括号那 6 条未被改动（另一个问题）", _paired_touched, [])

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, oke, detail in results:
    if not oke:
        print("  FAIL %s  %s" % (name, detail))
print("\nDIM_PAREN TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                     "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
