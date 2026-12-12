# -*- coding: utf-8 -*-
"""dim_split — 连读串拆分（轮次 33）。

## 为什么需要

契约里有 7 条 dimension 条目的 `token` 是**两处尺寸被读成一串**：

```
6.8±0.1*4.8±0.1       H66A二排（2 个不同 bbox 各一处，共 2 条）
3-15±0.1x6.5±0.1      H66A三排
2±0.1x6.2±0.1         H66A三排
8.2±0.1x6.2±0.1       H66A三排
25±0.1x6±0.1          H66A三排
6.2±0.1x6.2±0.1       H66A三排
```

它们全部 `review_required=False`（**已放行交付**），而 `output_contract.parse_dimension`
对整串只能给出 `nominal=None / mode=none` —— 交付出去的是**不可用值**；
同时真值（每处两个尺寸）**一条都没进 items**（recall 缺口）。

r17 只解决了"别把它当一条尺寸交付"（把 `...安装孔,共9处` 那类移到 text 域），
**里面的真尺寸从来没拆出来**。

## 判据（必须同时成立，缺一不拆）

1. `domain == "dimension"`（text 域同串不拆：同 bbox 已有 dimension 条目，再拆即重复收录）
2. token **恰好含 1 个**分隔符 ∈ `x X × *`
3. 分隔符**两侧各自**都能完整解析出「名义值 + 公差」（`mode ∈ sym/asym/one`）

第 3 条是本模块的全部安全性所在：它不是"看起来像两个数就拆"，
而是"两侧都带公差才算两处独立标注"。实测反例全部落在这一条：

| token | 为什么不拆 | 命中哪一条 |
|---|---|---|
| `M6x1` | 螺纹 | 两侧 mode=plain/none |
| `1.5x45°` | 倒角 | 右侧 mode=none |
| `0.1x13±0.1` | 左侧 OCR 截断（真值疑为 `6.2±0.1`） | 左侧 mode=plain |
| `13±0.1x6.2=` | 右侧尾部带 `=` | 右侧 mode=none |
| `4-5.2±0.1` | 无分隔符 | 第 2 条 |
| `6.8±0.1*4.8±0.1*2±0.1` | 三段，超出判定能力 → 整条留人工 | 第 2 条（要求恰好 1 个） |

## 不编造的三件事

- **bbox 不按字数比例切**：父条 bbox 原样继承给每个子项，并记 `extra.split.bbox_shared`。
  按字数估算切割位置是我编的几何，比"两个子项同框"更误导（r29 已证 bbox 本身就不总准）。
- **votes 不改造**：引擎当初读到的是整串，那是历史证据；改造它等于伪造逐引擎读数。
  原串同时写进 `superseded_token` 与 `extra.split.from`，可反查。
- **id 不改名（part0 保留原 id）**：契约里已有 `dup_of` 指向这些 id
  （如 H66A二排 `I0213`），换 id 会让引用悬挂。part1+ 用 `<id>s2`/`<id>s3`。
- **`dup_of` / `assembled_from` 原样继承**：本轮 7 条实测这两项都是 `None`/`[]`，
  继承无副作用。若将来出现「父条既是 dup 又含两个尺寸」，两个子项会同时挂同一个主
  → 该父条整体不进主条目竞争，行为偏保守（不会多造主条目），但需人工确认一次。

## 与别的后处理的关系

- 拆分后必须 `blank_scan.rebuild_queues`（队列是快照，不同步则 `queue_metrics` 立刻报不自洽）
- `counts` 会漂（items / review / by_status）→ `refresh_counts` 统一重算，
  口径与 `output_contract.build()` 一致（D-07：改 token 必须重算派生量）
"""

import copy
import re

SEP_CHARS = ("x", "X", "×", "*")
_SEP_RE = re.compile(r"[xX×*]")

# 带公差的三种形态（range/plain 不算：range 是 `6~15` 这种一个值，plain 是裸数）
TOL_MODES = ("sym", "asym", "one")


def _mode_of(text):
    """该段文本能解析成什么形态（返回 parse_dimension 的 mode）。"""
    import output_contract as oc
    try:
        return (oc.parse_dimension(text) or {}).get("mode")
    except Exception:
        return "none"


def _is_tol_dim(text):
    """这一段是不是「一个完整尺寸（名义值 + 公差）」。"""
    import output_contract as oc
    try:
        d = oc.parse_dimension(text) or {}
    except Exception:
        return False
    if d.get("nominal") is None:
        return False
    return d.get("mode") in TOL_MODES


def split_runon(token):
    """连读串 → 两段尺寸原文；不是连读串返回 None。

    只在**判据全部成立**时返回列表，任何一条不成立都返回 None（＝整条保留）。
    """
    if not token:
        return None
    t = str(token)
    hits = _SEP_RE.findall(t)
    if len(hits) != 1:          # 0 个 → 不是连读串；≥2 个 → 三段以上，不猜
        return None
    left, right = _SEP_RE.split(t, maxsplit=1)
    left, right = left.strip(), right.strip()
    if not left or not right:
        return None
    if not _is_tol_dim(left) or not _is_tol_dim(right):
        return None
    return [left, right]


def is_candidate(item):
    """该条目是否该拆（域 + 判据）。"""
    if (item.get("domain") or "") != "dimension":
        return False
    return split_runon(item.get("token")) is not None


def split_items(items, log=None):
    """就地拆分 items，返回被拆的父条数。幂等（拆完的子项无分隔符，再跑为 0）。"""
    import output_contract as oc

    out, n = [], 0
    for it in items:
        parts = split_runon(it.get("token")) if (it.get("domain") or "") == "dimension" else None
        if not parts:
            out.append(it)
            continue
        n += 1
        orig = it.get("token")
        base_id = it.get("id") or ""
        for k, p in enumerate(parts):
            c = copy.deepcopy(it)
            c["token"] = p
            c["dimension"] = oc.parse_dimension(p)
            c["id"] = base_id if k == 0 else "%ss%d" % (base_id, k + 1)
            c["superseded_token"] = orig
            _n = (it.get("note") or "").strip()
            c["note"] = ("%s | 连读串拆分 %s → %s（%d/%d）"
                         % (_n, orig, p, k + 1, len(parts))).strip(" |")
            ex = dict(c.get("extra") or {})
            ex["split"] = {"from": orig, "part": k, "of": len(parts),
                           "bbox_shared": True}
            c["extra"] = ex
            out.append(c)
        if log:
            log("      · 连读串拆分 %r → %s" % (orig, parts))
    if n:
        items[:] = out
    return n


def _by_status(items):
    d = {}
    for it in items:
        k = str(it.get("status"))
        d[k] = d.get(k, 0) + 1
    return dict(sorted(d.items()))


def refresh_counts(doc):
    """按 items / 队列重算 counts（口径同 output_contract.build）。

    为什么必须做：`output_contract.validate` 断言 `counts.items == len(items)`、
    `counts.review == 队列和`。拆分会改 items，`blank_scan` / `xengine_refill`
    改 review 却不改 counts —— 不重算就会留下自相矛盾的契约。
    """
    items = doc.get("items") or []
    rev = doc.get("review_queue") or []
    aux = doc.get("aux_queue") or []
    c = doc.setdefault("counts", {})
    c["items"] = len(items)
    c["review"] = len(rev) + len(aux)
    c["review_annotation"] = len(rev)
    c["review_aux"] = len(aux)
    try:
        import output_contract as oc
        c["review_groups"] = len(oc.group_review(rev))
    except Exception:
        pass
    c["by_status"] = _by_status(items)
    return c


def apply(doc, log=None):
    """契约后处理入口：拆连读串 → 重建队列 → 重算 counts。返回拆分父条数。"""
    items = doc.setdefault("items", [])
    n = split_items(items, log=log)
    if n:
        try:
            import blank_scan as bs
            bs.rebuild_queues(doc)
        except Exception as e:      # pragma: no cover - 依赖缺失时不许炸链路
            if log:
                log("      (重建队列跳过：%s)" % e)
    refresh_counts(doc)
    return n


def finalize(doc, log=None):
    """契约后处理**收尾**：再拆一次 + 重算 counts。返回本次补拆条数。

    ## 为什么必须跑两次（2026-12-12 轮次 33 实跑发现）

    计划是把拆分放在后处理链**首位**（这样拆出来的子项还能被
    `blank_scan` / `xengine_refill` 看见）。实跑对比才发现：
    H66A二排 bbox[2471,842] 那条 `6.8±0.1*4.8±0.1` 在首位**还不存在**——
    它是后处理后期（dup 修复 / 等价合并）才成形的，首位那遍扫不到它。
    结果实跑 items=292，而按最终契约离线应用是 293，差的就是这一条。

    这正是 chain.py 里 `blank_scan` 那条注释踩过的同一个坑：
    **后处理步骤只对"当时的 items"负责，后期成形的条目会漏掉**。
    解法不是猜哪一步该排最后，而是**首尾各跑一遍**（本函数幂等，
    已拆过的子项没有分隔符，第二遍 n=0，成本是几百次字符串匹配）。
    """
    return apply(doc, log=log)

