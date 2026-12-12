# -*- coding: utf-8 -*-
"""dim_split 单测（轮次 33）。

## 本轮解决什么

契约里 7 条 dimension 条目的 `token` 是**两处尺寸被读成一串**：

```
6.8±0.1*4.8±0.1      (H66A二排，2 个不同 bbox 各一处)
3-15±0.1x6.5±0.1     (H66A三排)
2±0.1x6.2±0.1
8.2±0.1x6.2±0.1
25±0.1x6±0.1
6.2±0.1x6.2±0.1
```

这些条目 `review_required=False`（已放行交付），但 `parse_dimension` 对整串给
`nominal=None, mode=none` —— **交付出去的是不可用的垃圾值**，
而真值（两个尺寸）**一条都没被收录**。既是交付正确性问题，也是 recall 缺口。

## 判据（必须同时成立，缺一不拆）

1. `domain == "dimension"`
2. token **恰好含 1 个**分隔符 ∈ `x X × *`
3. 分隔符**两侧各自**都能完整解析出「名义值 + 公差」（mode ∈ sym/asym/one）

## 必须不拆的反例（实测存在，都是"猜拆就会编造"）

| token | 为什么不拆 |
|---|---|
| `M6x1` | 螺纹，两侧都无公差 |
| `1.5x45°` | 倒角，右侧无公差 |
| `0.1x13±0.1` | 左侧被 OCR 截断（真值疑为 `6.2±0.1`），拆了等于把 `0.1` 当尺寸编造 |
| `13±0.1x6.2=` | 右侧尾部带 `=`，不是完整尺寸 |
| `4-5.2±0.1` | 无分隔符 |
| `6.8±0.1*4.8±0.1*2±0.1` | 三段，超出本轮判定能力 → 整条保留交人工，不猜 |

## 不动的

`text` 域的同串（`6.8±0.1*4.8±0.1安装孔,标记为'b',共9处`）**不拆** ——
同 bbox 已有 dimension 条目，再拆一次就是重复收录。
"""

import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import dim_split as D  # noqa: E402

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))
    return ok


def ok_(name, cond, detail=""):
    results.append((name, bool(cond), "" if cond else detail))
    return bool(cond)


def _item(tok, dom="dimension", rev=False, iid="I0001", bbox=None, page=1):
    return {
        "id": iid, "token": tok, "domain": dom, "review_required": rev,
        "bbox": bbox or [100.0, 200.0, 300.0, 240.0], "page": page,
        "sources": ["hunyuan_l2", "paddle_l1"],
        "votes": {"hunyuan_l2": tok, "paddle_l1": tok},
        "conf": 0.99, "status": "ACCEPT", "dup_of": None,
        "superseded_token": None, "note": "2/2 一致",
    }


# ================================================================ [1] 纯函数判据
print("[1] split_runon 判据")

check("[1] 分隔符集合", tuple(sorted(D.SEP_CHARS)), ("*", "X", "x", "×"))

check("[1] `*` 分隔", D.split_runon("6.8±0.1*4.8±0.1"), ["6.8±0.1", "4.8±0.1"])
check("[1] `x` 分隔", D.split_runon("3-15±0.1x6.5±0.1"), ["3-15±0.1", "6.5±0.1"])
check("[1] 大写 `X` 分隔", D.split_runon("6.2±0.1X6.2±0.1"), ["6.2±0.1", "6.2±0.1"])
check("[1] `×` 分隔", D.split_runon("2±0.1×6.2±0.1"), ["2±0.1", "6.2±0.1"])
check("[1] 带空格", D.split_runon("6.8 ±0.1 * 4.8 ±0.1"), ["6.8 ±0.1", "4.8 ±0.1"])
check("[1] 数量前缀保留", D.split_runon("25±0.1x6±0.1"), ["25±0.1", "6±0.1"])

# --- 反例：一个都不许拆 ---
check("[1] 反例 螺纹 M6x1", D.split_runon("M6x1"), None)
check("[1] 反例 倒角 1.5x45°", D.split_runon("1.5x45°"), None)
check("[1] 反例 左侧截断 0.1x13±0.1", D.split_runon("0.1x13±0.1"), None)
check("[1] 反例 右侧残缺 13±0.1x6.2=", D.split_runon("13±0.1x6.2="), None)
check("[1] 反例 无分隔符 4-5.2±0.1", D.split_runon("4-5.2±0.1"), None)
check("[1] 反例 三段不猜", D.split_runon("6.8±0.1*4.8±0.1*2±0.1"), None)
check("[1] 反例 空串", D.split_runon(""), None)
check("[1] 反例 None", D.split_runon(None), None)
check("[1] 反例 只有一侧公差 2x45±0.1", D.split_runon("2x45±0.1"), None)

# ================================================================ [2] 条目级
print("[2] split_items 条目级")

_it = _item("6.8±0.1*4.8±0.1", rev=False, iid="I0105")
_items = [_it]
_n = D.split_items(_items)
check("[2] 拆出 1 个父条 → +1 条", _n, 1)
check("[2] 条数 1→2", len(_items), 2)
check("[2] part0 token", _items[0]["token"], "6.8±0.1")
check("[2] part1 token", _items[1]["token"], "4.8±0.1")
check("[2] part0 保留原 id（dup_of 指向不断）", _items[0]["id"], "I0105")
check("[2] part1 新 id", _items[1]["id"], "I0105s2")
# 注意：契约里 nominal/upper/lower 一律是**字符串**（实测 M50 `4-5.2±0.1`
# → {"nominal":"5.2","upper":"+0.1","count":4}），本模块沿用同一口径，不改类型。
check("[2] part0 nominal（口径同契约=字符串）", _items[0]["dimension"]["nominal"], "6.8")
check("[2] part1 nominal", _items[1]["dimension"]["nominal"], "4.8")
check("[2] part0 upper", _items[0]["dimension"]["upper"], "+0.1")
check("[2] part1 lower", _items[1]["dimension"]["lower"], "-0.1")
check("[2] part0 mode", _items[0]["dimension"]["mode"], "sym")
check("[2] bbox 继承父（不按字数比例切）", _items[0]["bbox"], [100.0, 200.0, 300.0, 240.0])
check("[2] part1 bbox 同父", _items[1]["bbox"], [100.0, 200.0, 300.0, 240.0])
check("[2] page 继承", _items[1]["page"], 1)
check("[2] votes 原样保留（历史证据不篡改）",
      _items[1]["votes"], {"hunyuan_l2": "6.8±0.1*4.8±0.1", "paddle_l1": "6.8±0.1*4.8±0.1"})
check("[2] superseded_token 记原串", _items[1]["superseded_token"], "6.8±0.1*4.8±0.1")
check("[2] extra.split.part", _items[1]["extra"]["split"]["part"], 1)
check("[2] extra.split.of", _items[1]["extra"]["split"]["of"], 2)
check("[2] extra.split.from", _items[0]["extra"]["split"]["from"], "6.8±0.1*4.8±0.1")
check("[2] review_required 继承 False", _items[1]["review_required"], False)
check("[2] status 继承", _items[1]["status"], "ACCEPT")
check("[2] conf 继承", _items[1]["conf"], 0.99)

# 数量前缀那条（3-15±0.1x6.5±0.1）
_it2 = [_item("3-15±0.1x6.5±0.1", iid="I0104")]
D.split_items(_it2)
check("[2] 数量前缀 part0 = 15 with count 3",
      (_it2[0]["dimension"]["nominal"], _it2[0]["dimension"].get("count")), ("15", 3))
check("[2] 数量前缀 part1 = 6.5", _it2[1]["dimension"]["nominal"], "6.5")
check("[2] 数量前缀 part0 raw 保留 `3-`", _it2[0]["dimension"]["raw"], "3-15±0.1")

# --- 不许动的 ---
_it3 = [_item("6.8±0.1*4.8±0.1安装孔,共9处", dom="text", iid="I0106")]
check("[2] text 域不拆", D.split_items(_it3), 0)
check("[2] text 域条数不变", len(_it3), 1)
check("[2] text 域原样", _it3[0]["token"], "6.8±0.1*4.8±0.1安装孔,共9处")

_it4 = [_item("M6x1", iid="I0107")]
check("[2] 螺纹不拆", D.split_items(_it4), 0)

_it5 = [_item("4-5.2±0.1", iid="I0108")]
check("[2] 无分隔符不拆", D.split_items(_it5), 0)

# 已拆过的（单尺寸）再跑 = 幂等
_it6 = [_item("6.8±0.1", iid="I0109")]
check("[2] 单尺寸 no-op", D.split_items(_it6), 0)

# ================================================================ [3] 幂等
print("[3] 幂等")

_mix = [_item("6.8±0.1*4.8±0.1", iid="I0200"), _item("4-5.2±0.1", iid="I0201"),
        _item("3-15±0.1x6.5±0.1", iid="I0202")]
_n1 = D.split_items(_mix)
_n2 = D.split_items(_mix)
check("[3] 首轮 +2 父", _n1, 2)
check("[3] 次轮 0（幂等）", _n2, 0)
check("[3] 条数 3→5 后不再变", len(_mix), 5)

# ================================================================ [3b] 收尾补拆（顺序缺陷）
print("[3b] finalize：后期成形的条目要在收尾时补拆")

# 实跑发现：后处理链首位那遍扫不到的条目（H66A二排 bbox[2471,842]），
# 在 dup 修复/等价合并之后才成形 → 必须靠收尾再跑一遍。
_late = {"items": [_item("6.8±0.1*4.8±0.1", iid="I0400"),
                   _item("4-5.2±0.1", iid="I0401")],
         "review_queue": [], "aux_queue": [],
         "counts": {"items": 2, "review": 0, "review_annotation": 0, "review_aux": 0,
                    "review_groups": 0, "by_status": {}}}
check("[3b] 首遍拆 1 条", D.apply(_late), 1)
check("[3b] 首遍后 3 条", len(_late["items"]), 3)
# 模拟「后期才成形」：首遍之后再塞一条连读串进来
_late["items"].append(_item("25±0.1x6±0.1", iid="I0402"))
check("[3b] 收尾补拆 1 条", D.finalize(_late), 1)
check("[3b] 收尾后 5 条", len(_late["items"]), 5)
check("[3b] 收尾后 counts.items 同步", _late["counts"]["items"], 5)
check("[3b] 收尾是幂等的（再跑 0）", D.finalize(_late), 0)
check("[3b] 幂等后仍是 5 条", len(_late["items"]), 5)

# ================================================================ [4] 队列 / counts
print("[4] apply 后队列与计数自洽")

doc = {
    "items": [
        _item("6.8±0.1*4.8±0.1", rev=False, iid="I0001"),
        _item("5+0.3", rev=True, iid="I0002"),          # 标注待人工
        _item("技术要求全文", dom="text", rev=True, iid="I0003"),  # aux
    ],
    "review_queue": [], "aux_queue": [],
    "counts": {"items": 3, "review": 2, "review_annotation": 1, "review_aux": 1,
               "review_groups": 0, "by_status": {}},
}
_nr = D.apply(doc)
check("[4] apply 返回拆分数", _nr, 1)
check("[4] items 3→4", doc["counts"]["items"], 4)
check("[4] counts.items == len(items)", doc["counts"]["items"], len(doc["items"]))
check("[4] review_annotation == review 队列", doc["counts"]["review_annotation"],
      len(doc["review_queue"]))
check("[4] review_aux == aux 队列", doc["counts"]["review_aux"], len(doc["aux_queue"]))
check("[4] review == 两队之和", doc["counts"]["review"],
      len(doc["review_queue"]) + len(doc["aux_queue"]))
check("[4] by_status 之和 == items", sum(doc["counts"]["by_status"].values()), 4)
check("[4] 队列并集 == review_required",
      sorted(id(x) for x in doc["review_queue"] + doc["aux_queue"]),
      sorted(id(x) for x in doc["items"] if x.get("review_required")))

# 拆出来的子项进了标注队列（因为父项 rev=True 时子项也要人看）
doc2 = {"items": [_item("5+0.3x6±0.1", rev=True, iid="I0300")],
        "review_queue": [], "aux_queue": [],
        "counts": {"items": 1, "review": 1, "review_annotation": 1, "review_aux": 0,
                   "review_groups": 0, "by_status": {}}}
D.apply(doc2)
check("[4] rev=True 父 → 两子都在标注队列", len(doc2["review_queue"]), 2)

# ================================================================ [5] 真实契约
print("[5] 真实契约：不变量")

# 不变量（不是快照）：全批 dimension 域里**不许残留** `A±t x B±t`。
# 改写原因（轮次 33 实跑后）：原来的写法是抄「改动前有 7 条候选」的快照，
# 契约一旦被拆开这条断言就永远红。要守的是**结果**：这类串在尺寸域里不该存在。
_pend, _scanned = [], 0
if os.path.isdir(BASE):
    for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
        try:
            d = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        dem = cp.replace(BASE + os.sep, "").split(os.sep)[0]
        for it in d.get("items") or []:
            _scanned += 1
            if (it.get("domain") or "") != "dimension":
                continue
            if D.split_runon(it.get("token")):
                _pend.append((dem, it.get("token")))

ok_("[5] 扫到真实条目", _scanned > 2000, "scanned=%d" % _scanned)
check("[5] dimension 域无残留连读串", _pend, [])

# 正向：拆出来的子 token 必须真的进了交付（不是拆完就丢）
_expect_sub = {"6.8±0.1", "4.8±0.1", "3-15±0.1", "6.5±0.1", "2±0.1",
               "8.2±0.1", "25±0.1", "6±0.1", "6.2±0.1"}
_seen = set()
for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
    try:
        d = json.load(open(cp, encoding="utf-8"))
    except Exception:
        continue
    for it in d.get("items") or []:
        if (it.get("domain") or "") == "dimension" and it.get("extra", {}).get("split"):
            _seen.add(it.get("token"))
check("[5] 拆出的 9 种子 token 全部落进交付", sorted(_expect_sub - _seen), [])

# 每段都必须带公差（mode ∈ sym/asym/one），否则拆分就是编造
_bad_mode = []
for sub in _expect_sub:
    if D._mode_of(sub) not in ("sym", "asym", "one"):
        _bad_mode.append((sub, D._mode_of(sub)))
check("[5] 所有子段 mode 都是带公差形态", _bad_mode, [])

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, oke, detail in results:
    if not oke:
        print("  FAIL %s  %s" % (name, detail))
print("\nDIM_SPLIT TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                    "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
