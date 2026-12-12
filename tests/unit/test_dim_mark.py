# -*- coding: utf-8 -*-
"""dim_mark 单测（轮次 34）：前导 `*` 星标尺寸的回收。

## 实测缺口（Blanc，3 条）

```
*9.2±0.15    bbox [1158.6, 2895.7, 1422.0, 2938.9]  page 1
*10.4±0.1    bbox [4157.8,  378.0, 4421.2,  421.2]
*10.2±0.1    bbox [4277.7,  592.9, 4541.1,  636.1]
```

三条全部 `sources=['pdf_text']` / `status=DIRECT` / `conf≈1.0` ——
**L0 文本层确定性直读**，字面证据最强的一档（不经互证、不是概率值）。
但旧链路两处都不认它：

1. `crosscheck._DOMAIN_PATTERNS` 的 dimension 正则前缀只允许 `[A-ZφΦØø∅Rr]`
   → `*` 开头的串落到 `other` 域
2. `output_contract.parse_dimension` 也是从数字开头匹配 → `nominal=None / mode=none`

结果：**3 条真尺寸既不在尺寸域、也没有名义值**，等于完全没收录（recall 缺口）。
同页实测 0 条 dimension 条目含这些数值，故不是重复收录。

## 判据与边界

- 只剥**开头连续**的 `*`，`raw` 保留原串（标记信息不丢）
- 中间的 `*` 不动：`6.8±0.1*4.8±0.1` 仍由 `dim_split`（轮次 33）负责
- 剥完仍解析不出的（`*备注`）保持 `mode=none`，不硬造 nominal
- 不做的事：761 `-35±0.2` 虽然同形态，但 `bbox=[0,0,0,0]`（零框）且同页已有
  `24-35±0.2`，无法证伪是否为残片 → **不动**（D-01/D-16：宁可留给人工，不编造）
"""

import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import output_contract as oc   # noqa: E402
import crosscheck as cc        # noqa: E402

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def ok_(name, cond, detail=""):
    results.append((name, bool(cond), "" if cond else detail))


# ================================================================ [1] parse_dimension
print("[1] parse_dimension 星标剥离")

d = oc.parse_dimension("*9.2±0.15")
check("[1] nominal", d.get("nominal"), "9.2")
check("[1] mode", d.get("mode"), "sym")
check("[1] upper", d.get("upper"), "+0.15")
check("[1] lower", d.get("lower"), "-0.15")
check("[1] raw 保留原串（星标不丢）", d.get("raw"), "*9.2±0.15")

check("[1] *10.4±0.1", oc.parse_dimension("*10.4±0.1").get("nominal"), "10.4")
check("[1] *10.2±0.1", oc.parse_dimension("*10.2±0.1").get("nominal"), "10.2")

# 连续多个星标
check("[1] **9.2±0.15 仍可解析", oc.parse_dimension("**9.2±0.15").get("nominal"), "9.2")
check("[1] 星标+空格", oc.parse_dimension("  * 9.2±0.15").get("nominal"), "9.2")

# 星标在数量前缀之前
d2 = oc.parse_dimension("*3-15±0.1")
check("[1] 星标+数量前缀 nominal", d2.get("nominal"), "15")
check("[1] 星标+数量前缀 count", d2.get("count"), 3)
check("[1] 星标+数量前缀 raw", d2.get("raw"), "*3-15±0.1")

# ---- 必须不变的 ----
check("[1] 无星标 raw 不变", oc.parse_dimension("9.2±0.15").get("raw"), "9.2±0.15")
check("[1] 中间星标仍不剥（归 dim_split）",
      oc.parse_dimension("6.8±0.1*4.8±0.1").get("mode"), "none")
check("[1] 只有星标不造名义值", oc.parse_dimension("*").get("nominal"), None)
check("[1] 星标+汉字不造名义值", oc.parse_dimension("*备注").get("nominal"), None)
check("[1] 星标+字母不造名义值", oc.parse_dimension("*NOTE").get("nominal"), None)
check("[1] None 输入不崩", oc.parse_dimension(None).get("nominal"), None)

# ================================================================ [2] 域判定
print("[2] crosscheck 形态域")

check("[2] *9.2±0.15 → dimension", cc.domain_of("*9.2±0.15"), "dimension")
check("[2] *10.4±0.1 → dimension", cc.domain_of("*10.4±0.1"), "dimension")
check("[2] 无星标不变", cc.domain_of("9.2±0.15"), "dimension")
check("[2] 中间星标不因此进尺寸域", cc.domain_of("6.8±0.1*4.8±0.1"), "other")
check("[2] *NOTE 仍是 other", cc.domain_of("*NOTE"), "other")
check("[2] * 单独仍是 other", cc.domain_of("*"), "other")
check("[2] 公差表单元格不变", cc.domain_of("±0.1"), "tolerance")
check("[2] 日期不变", cc.domain_of("2026.10.20"), "date")
check("[2] 比例不变", cc.domain_of("1:4") != "dimension", True)

# ================================================================ [3] 真实契约
print("[3] 真实契约（Blanc 3 条）")

_hit, _bad = [], []
for cp in sorted(glob.glob(os.path.join(BASE, "4 Blanc", "解析", "*", "contract.json"))):
    doc = json.load(open(cp, encoding="utf-8"))
    for it in doc.get("items") or []:
        tok = it.get("token") or ""
        if not tok.lstrip().startswith("*"):
            continue
        dm = oc.parse_dimension(tok)
        _hit.append((tok, dm.get("nominal"), cc.domain_of(tok), it.get("sources")))
        if dm.get("nominal") is None or cc.domain_of(tok) != "dimension":
            _bad.append(tok)

check("[3] Blanc 星标条目 3 条", len(_hit), 3)
check("[3] 三条都能解析出名义值且进尺寸域", _bad, [])
ok_("[3] 三条都是 pdf_text 直读（最强证据档）",
    all(h[3] == ["pdf_text"] for h in _hit), detail=str(_hit))

# 同页无「别的」dimension 条目含同值（确认不是重复收录）。
# 注意：这 3 条修好后**自己就在** dimension 域，比数时必须排除自己（否则自证重复）。
_dupe = []
for cp in sorted(glob.glob(os.path.join(BASE, "4 Blanc", "解析", "*", "contract.json"))):
    doc = json.load(open(cp, encoding="utf-8"))
    for it in doc.get("items") or []:
        tok = it.get("token") or ""
        if not tok.lstrip().startswith("*"):
            continue
        n = oc.parse_dimension(tok).get("nominal")
        if not n:
            continue
        others = [oc.parse_dimension(o.get("token") or "").get("nominal")
                  for o in doc.get("items") or []
                  if o is not it and (o.get("domain") or "") == "dimension"]
        if n in others:
            _dupe.append(tok)
check("[3] 不与别的 dimension 条目重值（非重复收录）", _dupe, [])

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, oke, detail in results:
    if not oke:
        print("  FAIL %s  %s" % (name, detail))
print("\nDIM_MARK TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                   "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
