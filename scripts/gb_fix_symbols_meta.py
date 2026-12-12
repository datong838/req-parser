# -*- coding: utf-8 -*-
"""修正 symbols.json 里三处字段语义问题（幂等，可重复跑）。

1) depth 的 never=["↓"] 语义错了
   `↓` 不是「字形误认」（不像 `中` 之于 Ø），它是深度的**合理近似**，
   只是「箭杆上端缺一横」时不能判深度 → 应进 aliases，另用 shape_check 做二次校验。

2) slope（斜度）与 gt_angularity（倾斜度）共用 `∠`
   两者字形相同，区别在「有无 1:n 比例」和「在不在形位框内」→ 必须显式记歧义。

3) 给所有 `never` 标出类别，避免把「误认」和「形态不足」混为一谈。
"""
import json
import os

p = r"D:/work/projects/req-parser/docs/04-国标知识库/symbols.json"
d = json.load(open(p, encoding="utf-8"))
S = d["symbols"]

# 1) 深度
dep = S["depth"]
dep["never"] = []
dep["aliases"] = ["↓", "v"]
dep["shape_check"] = (
    "箭杆上端必须有一横（形如 T 的下伸杆）；只有裸 ↓ 或 v 时**不能判为深度**，"
    "需回看截图确认横线是否存在。"
)

# 2) 斜度 / 倾斜度
S["slope"]["ambiguity"] = (
    "与 GB/T 1182 的「倾斜度」同为 ∠。消歧判据：斜度后面跟比例 `1:n`（如 ∠1:10）；"
    "倾斜度出现在形位公差框第一格内。两者都不带比例也不在框内时需人工核。"
)
S["gt_angularity"]["ambiguity"] = (
    "与 GB/T 4458.4 的「斜度」同为 ∠。倾斜度在形位公差框内，斜度带 `1:n` 比例。"
)

# 3) never 类别标注（只在有 never 的条目上加）
S["dia"]["never_kind"] = "misread"
S["dia"]["never_note"] = "`中` 是 Ø 的字形误认（竖线被读成两条横线），图纸上不存在这种写法。"

d["schema"] = "Symbols/3"
# 幂等：同一天的 changelog 只保留一条（脚本要能反复跑而不堆重复记录）
_entry = {
    "date": "2026-12-13",
    "schema": "Symbols/2 → Symbols/3",
    "changes": [
        "depth: never=[↓] → aliases=[↓,v] + shape_check（↓ 是近似不是误认）",
        "slope / gt_angularity: 补 ambiguity（共用 ∠，靠 1:n 比例与形位框消歧）",
        "dia: 补 never_kind=misread（区分「误认」与「形态不足」）",
    ],
}
_cl = [c for c in d.get("changelog", []) if c.get("date") != _entry["date"]]
d["changelog"] = _cl + [_entry]

json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("修正完成；never 条目：", [k for k, v in S.items() if v.get("never")])
print("aliases 含 ↓ 的条目：", [k for k, v in S.items() if "↓" in v.get("aliases", [])])
print("ambiguous 条目：", [k for k, v in S.items() if v.get("ambiguity")])
