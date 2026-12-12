# -*- coding: utf-8 -*-
"""dim_paren 单测（轮次 38）：括号残片 `46.8）` 取回名义值。

## 问题

H66A二排 有一条 `46.8）`：`domain=dimension`、`review_required=False`（**已放行**），
但 `nominal=None` —— 客户拿到一条没有数值的尺寸。

## 证据（探针：`tmp/probe_r38_paren.py`）

| 项 | 全批 |
|---|---|
| 右括号残片 `^\\d+(\\.\\d+)?[）)]$` | **1 条**（就是它） |
| 左括号残片 | 0 条 |
| 该条各引擎读数 | hunyuan `46.8）`、paddle **`(46.8)`** ← 成对 |
| 同页同值 dimension | **无**（不会撞重复） |

括号在工程图里表示**参考尺寸**（不检验，但数值是真的）。所以取值 + 标 `reference`。

## 判据（必须同时成立）

1. `domain == "dimension"` 且 `nominal` 为空
2. token 是**只有一侧**括号的纯数字：`46.8）` / `（46.8`
3. **另有引擎的读数给出成对括号**，且数值与残片一致

第 3 条是全部安全性所在：不能凭"看起来像参考尺寸"就剥括号 ——
必须有第二个引擎在**同一位置**把两边括号都读出来了。

## 不动的

- 已成对的 `(74.2)` / `（52）` / `(2)` 等 6 条：它们在 `other` 域，
  要连**域**一起改（会新增交付条目），且 `(2)`/`（52）` 有歧义（可能是注释编号/序号）。
  已记进台账 §五，另立一项。
- `96（h）` / `144（h）`：括号里是 `h`（小时），不匹配纯数字规则。
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 只有一侧括号的纯数字：`46.8）` 或 `（46.8`
R_HALF = re.compile(r"^(?:[（(]\s*(?P<l>\d+(?:\.\d+)?)|(?P<r>\d+(?:\.\d+)?)\s*[）)])$")


def _paired(value):
    """成对括号的正则（同一数值）。"""
    return re.compile(r"^[（(]\s*%s\s*[)）]$" % re.escape(value))


def judge(item):
    """返回 (value, 证据) 或 (None, None)。只看 dimension 域 + 空名义值。"""
    if (item.get("domain") or "") != "dimension":
        return None, None
    dm = item.get("dimension") or {}
    if dm.get("nominal") is not None:
        return None, None
    m = R_HALF.match((item.get("token") or "").strip())
    if not m:
        return None, None
    val = m.group("l") or m.group("r")
    pat = _paired(val)
    for eng, v in (item.get("votes") or {}).items():
        if pat.match(str(v).strip()):
            return val, {"engine": eng, "raw": str(v).strip()}
    return None, None


def apply(doc, log=None):
    """就地取值 + 重算 counts。返回修好的条数。幂等（修完 nominal 非空即跳过）。"""
    import dim_split as ds
    import output_contract as oc

    n = 0
    for it in doc.get("items") or []:
        val, ev = judge(it)
        if val is None:
            continue
        dm = oc.parse_dimension(val)
        dm["raw"] = it.get("token")            # 证据留原串
        dm["reference"] = True                 # 括号 = 参考尺寸
        it["dimension"] = dm
        ex = dict(it.get("extra") or {})
        ex["paren_fix"] = {"from": it.get("token"), "value": val,
                           "paired_engine": ev["engine"], "paired_raw": ev["raw"],
                           "why": "参考尺寸：另一引擎读到成对括号"}
        it["extra"] = ex
        _n = (it.get("note") or "").strip()
        it["note"] = ("%s | 括号参考尺寸取值 %s（%s 读到 %s）"
                      % (_n, val, ev["engine"], ev["raw"])).strip(" |")
        n += 1
        if log:
            log("      · 括号参考尺寸 %r → nominal=%s（%s 读到 %s）"
                % (it.get("token"), val, ev["engine"], ev["raw"]))
    ds.refresh_counts(doc)                     # 队列不变（只改 dimension），但 counts 要对齐
    return n


__all__ = ["judge", "apply", "R_HALF"]
