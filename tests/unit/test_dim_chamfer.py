# -*- coding: utf-8 -*-
"""dim_chamfer 单测（轮次 35）：倒角 `C#` 的取值，以及 `(h)` 时长的防编造。

## 实测缺口（倒角 12 条）

全批 dimension 域里 `review_required=False`（已放行）但 `nominal=None` 的 51 条中，
有 **12 条是倒角**：`C1 ×4  C2 ×4  C3  C4  C5  C6`。

不是 OCR 噪声：`annot_grammar.parse("C1")` 早就给了 `kind=chamfer, nominal=1.0`，
但交付侧 `output_contract.parse_dimension` 没有这条分支 → `nominal=None`
→ 客户拿到的是"一条没有数值的尺寸"。

## 本轮**否掉**的想法：括号代号 `96(h)` 当尺寸

原以为括号里是公差代号，剥掉就能取值（5 条：`96(h)`×2 / `144(h)`×2 / `24(h)`）。
写测试时既有 `test_output_contract` 的红灯点破：**`(h)` = hours**，
M50 技术要求里就是盐雾/恒温恒湿试验时长（96h / 144h / 240h）。
把它当尺寸 = 把"试验 96 小时"交付成"尺寸 96mm" —— **编造**，不作。
这 4 条的真问题是**域判错**（技术要求时长落在 dimension 域），归 §五 按域重判处理。

## 判据（整串必须被吃掉）

| 形态 | 规则 | 说明 |
|---|---|---|
| `C1` / `C0.5` / `C10` | `^C(\\d+(\\.\\d+)?)$` | 倒角腿长；`mode="plain"`（倒角不带公差），另标 `chamfer=True` |

**刻意不做**（否则就是编造数值，§五 已记的假 nominal 同类）：

| token | 为什么不做 |
|---|---|
| `96(h)` / `144(h)` / `24(h)` | `(h)` = 小时，技术要求试验时长，不是尺寸 |
| `26111A00265-` | 料号。`annot_grammar` 会给出 `nominal=26111`（假值），绝不能进交付 |
| `8-` / `10-` | 数量前缀被切走，后半截数字不在这一条里 |
| `5>` / `10>` / `120<` | 公差表的尺寸分段残片（`≤5`），不是图面尺寸 |
| `0.6M` | 轮廓度值 + MMC 标记，属 form_tol，不是尺寸 |
| `176-07±0.1` | 名义值被污染（`8`+`4-7.2`），`legal()` 本来就该拒 |
"""

import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import output_contract as oc    # noqa: E402
import annot_grammar as ag      # noqa: E402

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def ok_(name, cond, detail=""):
    results.append((name, bool(cond), "" if cond else detail))


# ================================================================ [1] 倒角
print("[1] 倒角 C#")

for tok, nom in (("C1", "1"), ("C2", "2"), ("C0.5", "0.5"), ("C10", "10")):
    d = oc.parse_dimension(tok)
    check("[1] %s nominal" % tok, d.get("nominal"), nom)
    check("[1] %s mode=plain（倒角不带公差）" % tok, d.get("mode"), "plain")
    check("[1] %s raw 保留原串" % tok, d.get("raw"), tok)
    check("[1] %s 标 chamfer" % tok, d.get("chamfer"), True)

check("[1] 星标+倒角 *C1", oc.parse_dimension("*C1").get("nominal"), "1")
check("[1] 前导零 C0.5 不归约错", oc.parse_dimension("C0.5").get("nominal"), "0.5")

# ---- 不许误伤 ----
check("[1] 裸 C 不造值", oc.parse_dimension("C").get("nominal"), None)
check("[1] C+字母不造值", oc.parse_dimension("Cx").get("nominal"), None)
check("[1] 末尾 C 不造值", oc.parse_dimension("6C").get("nominal"), None)
check("[1] C1x45 不造值（尾巴没吃掉）", oc.parse_dimension("C1x45").get("nominal"), None)
check("[1] 基准 B1 不受影响", oc.parse_dimension("B1").get("nominal"), None)

# ================================================================ [2] 括号时长：不许当尺寸
print("[2] `(h)` 时长不许当尺寸（本轮否掉的方向，锁死）")

for tok in ("96（h）", "144（h）", "24(h)", "96(H)", "96（h)"):
    check("[2] %r 不造名义值（(h)=小时）" % tok,
          oc.parse_dimension(tok).get("nominal"), None)
check("[2] 24(h) 与既有测试口径一致",
      oc.parse_dimension("24(h)").get("nominal"), None)
# 反向：不带括号的数字仍正常
check("[2] 96 正常解析不受影响", oc.parse_dimension("96").get("nominal"), "96")

# ================================================================ [3] 刻意不做（假 nominal 防线）
print("[3] 不许造出假 nominal")

check("[3] 料号不给 26111", oc.parse_dimension("26111A00265-").get("nominal"), None)
check("[3] 数量前缀残片不给 8", oc.parse_dimension("8-").get("nominal"), None)
check("[3] 公差表残片 5> 不给 5", oc.parse_dimension("5>").get("nominal"), None)
check("[3] 公差表残片 120< 不给 120", oc.parse_dimension("120<").get("nominal"), None)
check("[3] 轮廓度 0.6M 不给 0.6", oc.parse_dimension("0.6M").get("nominal"), None)
check("[3] 污染名义值 176-07±0.1 不给 176",
      oc.parse_dimension("176-07±0.1").get("nominal"), None)
check("[3] 基准序列 40.6ABMCM 不给 40.6",
      oc.parse_dimension("40.6ABMCM").get("nominal"), None)

# ================================================================ [4] 真实契约（倒角 12 条）
print("[4] 真实契约")

_chamfer, _paren = [], []
for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
    doc = json.load(open(cp, encoding="utf-8"))
    for it in doc.get("items") or []:
        if (it.get("domain") or "") != "dimension":
            continue
        tok = it.get("token") or ""
        t = tok.strip()
        if t.startswith("C") and t[1:].replace(".", "").isdigit() and t[1:]:
            _chamfer.append((tok, oc.parse_dimension(tok).get("nominal"),
                             it.get("review_required")))
        elif t and t[0].isdigit() and ("（" in t or "(" in t):
            _paren.append((tok, oc.parse_dimension(tok).get("nominal"),
                           it.get("review_required")))

check("[4] 倒角条目 12 条", len(_chamfer), 12)
check("[4] 倒角全部取到值", [x[0] for x in _chamfer if not x[1]], [])
ok_("[4] 倒角取值 == 原文数字",
    all(x[1] and x[0].strip()[1:] == x[1] for x in _chamfer), detail=str(_chamfer))

# 括号时长：轮次 36 起已由 `domain_fix` 移出 dimension 域（`(h)`=小时，不是尺寸）。
# 这里锁两件事：① 不在尺寸域了 ② **解析层仍然不许给它名义值**（防止"移出去"变成"换个地方交付"）。
_dur = [x for x in _paren if x[0].strip().startswith(("96", "144", "24"))]
check("[4] 括号时长已不在 dimension 域（r36 移出）", len(_dur), 0)
check("[4] 解析层仍拒绝给时长名义值（防换个地方交付）",
      [t for t in ("96（h）", "144（h）", "24(h)")
       if oc.parse_dimension(t).get("nominal") is not None], [])

# 交付面：改动前这 12 条倒角全是 nominal=None —— 这是**探针记录的历史事实**，
# 不能用现实现自证（`_parse_dimension_raw` 已经含新分支，拿它回测等于自指）。
# 历史证据：轮次 35 探针 `tmp/probe_r35_chamfer.py` 在改动前的契约上跑出
# 「dimension 域 rev=False 且 nominal=None 共 58 条，其中 chamfer 12」。

# annot_grammar 与 output_contract 对倒角的判断必须一致（同一事实不许两套结论）
_mismatch = [x[0] for x in _chamfer if ag.parse(x[0]).get("kind") != "chamfer"]
check("[4] annot_grammar 与 output_contract 对倒角判断一致", _mismatch, [])

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, oke, detail in results:
    if not oke:
        print("  FAIL %s  %s" % (name, detail))
print("\nDIM_CHAMFER TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                      "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
