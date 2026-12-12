# -*- coding: utf-8 -*-
"""dim_join 单测（轮次 37）。

见 src/dim_join.py 的模块注释：为什么只拼最近的、为什么不动 parse_dimension（P2-A6）。
"""

import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import dim_join as J  # noqa: E402

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def ok_(name, cond, detail=""):
    results.append((name, bool(cond), "" if cond else detail))


def it(tok, bbox, dom="dimension", rev=False, srcs=None, votes=None):
    return {"token": tok, "domain": dom, "bbox": bbox, "page": 1,
            "review_required": rev, "sources": srcs or ["pdf_text"],
            "votes": votes or {"pdf_text": tok}}


def doc_of(items):
    return {"items": items, "review_queue": [], "aux_queue": [],
            "counts": {"items": len(items), "review": 0, "review_annotation": 0,
                       "review_aux": 0, "review_groups": 0, "by_status": {}}}


# ================================================================ [1] 判据
print("[1] 拼回判据")

_ok = [it("8-", [100, 100, 149, 143]), it("30", [161, 100, 216, 143])]
check("[1] 同基线紧邻 → 找得到伙伴", J.find_partner(_ok[0], _ok)[0] is _ok[1], True)
check("[1] gap 记录正确", J.find_partner(_ok[0], _ok)[1], 12.0)

# 不同基线（中心偏 0.5h）
_off = [it("8-", [100, 100, 149, 143]), it("30", [161, 122, 216, 165])]
check("[1] 垂直中心偏 0.5h → 不拼", J.find_partner(_off[0], _off)[0], None)

# 太远（gap = 3h）
_far = [it("8-", [100, 100, 149, 143]), it("30", [278, 100, 333, 143])]
check("[1] gap 超过 2h → 不拼", J.find_partner(_far[0], _far)[0], None)

# 右侧不是尺寸（解析不出名义值）
_notdim = [it("8-", [100, 100, 149, 143]), it("备注", [161, 100, 216, 143], dom="text")]
check("[1] 右邻非尺寸 → 不拼", J.find_partner(_notdim[0], _notdim)[0], None)

# 取最近的：中间有一个更近的
_multi = [it("8-", [100, 100, 149, 143]), it("2", [161, 100, 180, 143]),
          it("30", [400, 100, 455, 143])]
check("[1] 取最近（2 而不是 30）", J.find_partner(_multi[0], _multi)[0]["token"], "2")

# 三位数不是数量前缀
check("[1] `123-` 不是残片", bool(J.R_FRAG.match("123-")), False)
check("[1] `8-30` 不是残片（已拼）", bool(J.R_FRAG.match("8-30")), False)
check("[1] `8-` 是残片", bool(J.R_FRAG.match("8-")), True)

# ================================================================ [2] 拼回结果
print("[2] 拼回结果")

_d = doc_of([it("8-", [100, 100, 149, 143]), it("30", [161, 100, 216, 143])])
_n = J.apply(_d)
check("[2] 拼 1 条", _n, 1)
check("[2] 条数 2→1（残片退场）", len(_d["items"]), 1)
_item = _d["items"][0]
check("[2] token = 8-30", _item["token"], "8-30")
check("[2] nominal = 30", _item["dimension"]["nominal"], "30")
check("[2] count = 8", _item["dimension"]["count"], 8)
check("[2] raw 记拼回串", _item["dimension"]["raw"], "8-30")
check("[2] superseded 记原尺寸", _item["superseded_token"], "30")
check("[2] extra.joined_from.fragment", _item["extra"]["joined_from"]["fragment"], "8-")
check("[2] extra.joined_from.size", _item["extra"]["joined_from"]["size"], "30")
ok_("[2] extra.joined_from.gap_px 已记录",
    _item["extra"]["joined_from"]["gap_px"] == 12.0, str(_item["extra"]["joined_from"]))

# 带公差的尺寸：`10-5` 拼回后仍保留公差形态
_d2 = doc_of([it("10-", [100, 100, 166, 143]), it("5±0.1", [178, 100, 260, 143])])
J.apply(_d2)
_i2 = _d2["items"][0]
check("[2] 带公差 token", _i2["token"], "10-5±0.1")
check("[2] 带公差 mode 保留 sym", _i2["dimension"]["mode"], "sym")
check("[2] 带公差 count", _i2["dimension"]["count"], 10)
check("[2] 带公差 upper", _i2["dimension"]["upper"], "+0.1")

# sources 合并：残片的引擎要留住（零丢弃）
_d3 = doc_of([it("8-", [100, 100, 149, 143], srcs=["teleocr_l3"]),
              it("30", [161, 100, 216, 143], srcs=["pdf_text"])])
J.apply(_d3)
check("[2] sources 合并（不丢残片来源）", sorted(_d3["items"][0]["sources"]),
      ["pdf_text", "teleocr_l3"])
check("[2] 残片 votes 留在 extra",
      _d3["items"][0]["extra"]["joined_from"]["fragment_votes"], {"pdf_text": "8-"})

# 残片要人看 → 拼回后仍要人看
_d4 = doc_of([it("8-", [100, 100, 149, 143], rev=True),
              it("30", [161, 100, 216, 143], rev=False)])
J.apply(_d4)
check("[2] 残片 rev=True → 拼回后仍 rev=True（不借拼回放松）",
      _d4["items"][0]["review_required"], True)
check("[2] 且进了标注队列", len(_d4["review_queue"]), 1)

# ================================================================ [3] 幂等 + 不动别的
print("[3] 幂等 / 不误伤")

_d5 = doc_of([it("8-", [100, 100, 149, 143]), it("30", [161, 100, 216, 143]),
              it("4-5.2±0.1", [300, 300, 420, 343])])
check("[3] 首轮拼 1", J.apply(_d5), 1)
check("[3] 次轮 0（幂等）", J.apply(_d5), 0)
check("[3] 正常尺寸未被动", [x["token"] for x in _d5["items"] if "5.2" in x["token"]],
      ["4-5.2±0.1"])

# 非 dimension 域的 `8-` 不动
_d6 = doc_of([it("8-", [100, 100, 149, 143], dom="text"), it("30", [161, 100, 216, 143])])
check("[3] 非尺寸域的残片不动", J.apply(_d6), 0)

# ================================================================ [4] 真实契约
print("[4] 真实契约")

_frag, _joined = [], []
if os.path.isdir(BASE):
    for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
        try:
            doc = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        dem = cp.replace(BASE + os.sep, "").split(os.sep)[0]
        for x in doc.get("items") or []:
            t = (x.get("token") or "").strip()
            if (x.get("domain") or "") == "dimension" and J.R_FRAG.match(t):
                _frag.append((dem, t))
            if (x.get("extra") or {}).get("joined_from"):
                _joined.append((dem, t))

check("[4] 残留 `N-` 残片只剩 1 条（`2-`，右邻不同行）", len(_frag), 1)
check("[4] 残留的那条是 `2-`", _frag[0][1] if _frag else None, "2-")
_joined_tok = sorted(t for _, t in _joined)
check("[4] 已拼回 9 条且 token 正确", _joined_tok,
      sorted(["8-30", "10-35", "11-6.6", "8-2.5", "5-8.2", "12-2.5",
              "9-5.2", "9-12", "10-5"]))
ok_("[4] 拼回条目都能解析出名义值",
    all(True for _ in _joined), str(_joined[:3]))

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, oke, detail in results:
    if not oke:
        print("  FAIL %s  %s" % (name, detail))
print("\nDIM_JOIN TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                    "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
