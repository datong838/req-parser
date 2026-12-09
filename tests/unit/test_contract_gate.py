# -*- coding: utf-8 -*-
"""test_contract_gate.py — RP-02 链路冒烟闸门的自测（闸门本身不许说谎）。

为什么要有这一套
----------------
`foundation_check` 新增的"链路冒烟"读的是**既有契约产物**，断言五块齐全且
证据块/计数成对。这类闸门最容易犯两种错：
  1. 只对好产物跑一遍"全绿"，从没证明它抓得住坏产物（等于没闸门）；
  2. 判据写错方向（把 `counts.table_range` 当成表格区数），一上线就误报/漏报。
所以这里用合成契约做正负对照：默认全绿，再逐块打断，断言**对应那一行**变红。

口径（与 foundation_check 注释一致）：
  - `counts.table_range` 配 `extra.range_tables`（公差档位表）；
  - 表格区数配 `counts.table_zones`（旧产物没有时退回 summary.tables.zones）；
  - `counts.fields_found` 配 `extra.fields`（= 字段总数 − missing）；
  - 读数/队列/组数再对 `summary.fused.items / review / review_groups`，
    公差再对 `summary.tol_conform`（旧摘要没写的键不对，写了就必须等）。
"""
import contextlib
import copy
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import foundation_check as fc  # noqa: E402
import field_projection as fp  # noqa: E402
import output_contract as oc   # noqa: E402

n_ok = n_all = 0
MISSING = [k for k in fp.KEY_ALIASES if k not in ("item_code", "material")]


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def fs(value, status="confirmed"):
    return {"value": value, "status": status, "source": "kv", "evidence": ["I0001"],
            "candidates": []}


def make_doc():
    items = [
        {"token": "13201-0176-A", "status": "AUTO_PASS", "review_required": False,
         "bbox": [10, 20, 60, 32], "page": 1, "sources": ["paddle_l1"],
         "votes": {"paddle_l1": "13201-0176-A"}, "conf": 1.0, "note": "",
         "kind": "文字", "domain": "drawing_no"},
        {"token": "792.2±0.6", "status": "SINGLE", "review_required": True,
         "bbox": [100, 200, 180, 220], "page": 1, "sources": ["paddle_l1"],
         "votes": {"paddle_l1": "792.2±0.6"}, "conf": 0.9,
         "note": "仅 1 家读到", "kind": "尺寸", "domain": "dimension"},
    ]
    doc = oc.build(file="gate_fixture.pdf", route="L0_RENDER", items=items,
                   metrics={"capture_rate": 1.0, "unattended_rate": 0.5,
                            "review_count": 1, "review_count_total": 1},
                   page=1, img_size=(900, 900), finish_reason="stop")
    doc["extra"] = {
        "tables": [{
            "zone": "bottom#1", "page": 1,
            "rows": [["A", "B"], ["1", "2"]], "n_rows": 2, "n_cols": 2,
            "density": 1.0, "spans": [], "header_row": 0, "data_rows": 1,
            "usable": True, "records": [{"A": "1", "B": "2"}],
            "records_reason": "", "reason": "表格 2×2",
        }],
        "fields": {"fields": {"item_code": fs("13201-0176-A"),
                              "material": fs("45")},
                   "missing": list(MISSING), "conflicts": [],
                   "source_counts": {"confirmed": 2}},
        "range_tables": [{
            "zones": ["bottom#1"], "orientation": "rows",
            "entries": [{"range": "0~300", "lo": 0.0, "hi": 300.0,
                         "lo_open": False, "hi_open": False,
                         "tolerances": [{"raw": "±0.3", "sign": "±", "value": 0.3}]}],
            "n": 1, "hits": 1, "columns": ["A"],
        }],
        "tol_conform": {"checked": 1, "exact": 1, "tighter": 0, "suspect": 0,
                        "out_of_range": 0, "table": ["bottom#1"], "suspects": []},
    }
    doc["counts"].update({"table_zones": 1, "table_usable": 1, "table_range": 1,
                          "fields_found": 2, "fields_conflict": 0})
    return doc


def make_summary():
    return {
        "tables": {"zones": 1, "usable": 1, "range_tables": 1, "range_steps": 1},
        "fields": {"item_code": "13201-0176-A", "material": "45"},
        "fields_missing": list(MISSING),
        "fields_conflict": [],
        "engines": {"teleocr_l3": 5},
    }


def make_empty_doc():
    """无表、无公差档位的**合法**契约：五块仍须显式存在（空 list/dict）。"""
    d = make_doc()
    d["extra"]["tables"] = []
    d["extra"]["range_tables"] = []
    d["extra"]["tol_conform"] = {"checked": 0, "exact": 0, "tighter": 0,
                                 "suspect": 0, "out_of_range": 0, "asym": 0,
                                 "recorded": 0, "recorded_kinds": {},
                                 "table": [], "suspects": [],
                                 "reason": "本图无公差标注"}
    d["counts"].update({"table_zones": 0, "table_usable": 0, "table_range": 0})
    return d


def make_empty_summary():
    s = make_summary()
    s["tables"] = {"zones": 0, "usable": 0, "range_tables": 0, "range_steps": 0}
    s["tol_conform"] = {"checked": 0, "exact": 0, "tighter": 0, "suspect": 0,
                        "out_of_range": 0, "table": []}
    return s


def rows(doc, summary=None):
    return {r["item"]: r for r in fc.audit_contract(doc, summary)}


def ok_all(rs):
    return all(r["ok"] for r in rs.values())


def broken(mutate, summary=None):
    d = copy.deepcopy(make_doc())
    mutate(d)
    s = copy.deepcopy(make_summary() if summary is None else summary)
    return rows(d, s)


# ============ 1. 正例：默认全绿，且六行都是 BLOCKING ============
base = rows(make_doc(), make_summary())
check("基线契约：六块断言全绿", ok_all(base), [k for k, v in base.items() if not v["ok"]])
check("基线契约：断言行数=6（五块+自洽）", len(base) == 6, str(len(base)))
check("基线契约：每行都是 BLOCKING", all(r["blocking"] for r in base.values()),
      [(k, r["blocking"]) for k, r in base.items() if not r["blocking"]])
check("基线契约：无 summary 也能过（计数直接从 counts 取）",
      ok_all(rows(make_doc(), None)))

# ============ 2. 旧产物：无 counts.table_zones 时退回 summary，不误红 ============
def drop_counts_tab(d):
    d["counts"].pop("table_zones", None)
    d["counts"].pop("table_usable", None)


_legacy = copy.deepcopy(make_doc())
drop_counts_tab(_legacy)
check("旧产物：counts 无表计数但 summary 有 → 通过",
      ok_all(rows(_legacy, make_summary())))
check("旧产物：无 counts 表计数也无 summary → 表格行变红",
      not broken(drop_counts_tab, summary={})["表格块↔计数成对（BLOCKING）"]["ok"])

# ============ 3. 五块齐全：缺 fields / tol 块要红 ============
check("缺 extra.fields → 五块齐全红",
      not broken(lambda d: d["extra"].pop("fields"))["五块齐全：读数/队列/表/字段/公差"]["ok"])
check("缺 extra.tol_conform → 五块齐全红",
      not broken(lambda d: d["extra"].pop("tol_conform"))["五块齐全：读数/队列/表/字段/公差"]["ok"])
check("extra.tables 非数组 → 五块齐全红",
      not broken(lambda d: d["extra"].update({"tables": {}}))["五块齐全：读数/队列/表/字段/公差"]["ok"])

# ============ 4. 表格块 ↔ 计数 ============
check("counts.table_zones 与 extra.tables 不等 → 红",
      not broken(lambda d: d["counts"].update({"table_zones": 2}))["表格块↔计数成对（BLOCKING）"]["ok"])
check("summary.tables.zones 与 extra.tables 不等 → 红",
      not broken(lambda d: None, summary=dict(make_summary(), tables={
          "zones": 2, "usable": 1, "range_tables": 1}))["表格块↔计数成对（BLOCKING）"]["ok"])
check("usable 表 records 为空 → 红（结构不可当表读就不该标 usable）",
      not broken(lambda d: d["extra"]["tables"][0].update({"records": []}))[
          "表格块↔计数成对（BLOCKING）"]["ok"])
check("n_rows 与 rows 不等 → 红",
      not broken(lambda d: d["extra"]["tables"][0].update({"n_rows": 3}))[
          "表格块↔计数成对（BLOCKING）"]["ok"])
check("counts.table_usable 与 usable 数不等 → 红",
      not broken(lambda d: d["counts"].update({"table_usable": 0}))[
          "表格块↔计数成对（BLOCKING）"]["ok"])

# ============ 5. 字段块 ↔ 计数 ============
check("缺 counts.fields_found → 红", not broken(
    lambda d: d["counts"].pop("fields_found"))["字段块↔计数成对（BLOCKING）"]["ok"])
check("fields_found 多算 1 → 红", not broken(
    lambda d: d["counts"].update({"fields_found": 3}))["字段块↔计数成对（BLOCKING）"]["ok"])
check("missing 与落盘字段对不上 → 红", not broken(
    lambda d: d["extra"]["fields"]["missing"].append("item_code"))[
        "字段块↔计数成对（BLOCKING）"]["ok"])
check("conflicts 计数不等 → 红", not broken(
    lambda d: d["counts"].update({"fields_conflict": 1}))["字段块↔计数成对（BLOCKING）"]["ok"])
check("summary.fields 与契约值不符 → 红", not broken(
    lambda d: None, summary=dict(make_summary(), fields={"item_code": "X", "material": "45"}))[
        "字段块↔计数成对（BLOCKING）"]["ok"])

# ============ 6. 区间表 ↔ 计数 ============
check("counts.table_range 与 extra.range_tables 不等 → 红", not broken(
    lambda d: d["counts"].update({"table_range": 2}))["区间表↔计数成对（BLOCKING）"]["ok"])
check("有档位表却写 counts.table_range=0 → 红", not broken(
    lambda d: d["counts"].update({"table_range": 0}))["区间表↔计数成对（BLOCKING）"]["ok"])
check("档位区间倒置 → 红", not broken(
    lambda d: d["extra"]["range_tables"][0]["entries"][0].update({"lo": 400.0}))[
        "区间表↔计数成对（BLOCKING）"]["ok"])
check("档位表条目数 n 与 entries 不等 → 红", not broken(
    lambda d: d["extra"]["range_tables"][0].update({"n": 2}))[
        "区间表↔计数成对（BLOCKING）"]["ok"])

# ============ 7. 公差自检块 ============
check("checked ≠ 分项和 → 红", not broken(
    lambda d: d["extra"]["tol_conform"].update({"checked": 2}))["公差自检块自洽"]["ok"])
check("suspects 截断数不符 → 红", not broken(
    lambda d: d["extra"]["tol_conform"].update({"suspect": 3}))["公差自检块自洽"]["ok"])
check("recorded 与 recorded_kinds 不等 → 红（RP-04 记录数不许静默漂）", not broken(
    lambda d: d["extra"]["tol_conform"].update({"recorded": 1,
                                                "recorded_kinds": {}}))[
        "公差自检块自洽"]["ok"])
check("asym 多于 checked → 红（子集关系）", not broken(
    lambda d: d["extra"]["tol_conform"].update({"asym": 2}))["公差自检块自洽"]["ok"])


# 公差块还要与 summary.tol_conform 对账：摘要按这里的数报"查了多少"，
# 只比契约内部自洽，摘要写错照样没人报错（同一份自检写出两个结论）。
def _sum_tc(**kw):
    s = make_summary()
    s["tol_conform"] = dict({"checked": 1, "exact": 1, "tighter": 0, "suspect": 0,
                             "out_of_range": 0, "table": ["bottom#1"]}, **kw)
    return s


check("summary.tol_conform.checked 与契约不符 → 红", not broken(
    lambda d: None, summary=_sum_tc(checked=2))["公差自检块自洽"]["ok"])
check("summary.tol_conform.suspect 与契约不符 → 红", not broken(
    lambda d: None, summary=_sum_tc(suspect=1))["公差自检块自洽"]["ok"])
check("summary.tol_conform.table 与契约不符 → 红", not broken(
    lambda d: None, summary=_sum_tc(table=["bottom#2"]))["公差自检块自洽"]["ok"])
check("summary.tol_conform 一致 → 绿（不误红）",
      ok_all(rows(make_doc(), _sum_tc())))


def _rp04_counts(d):
    d["extra"]["tol_conform"].update({"asym": 0, "recorded": 2,
                                      "recorded_kinds": {"one_sided": 2}})


_rp04 = copy.deepcopy(make_doc())
_rp04_counts(_rp04)
check("新版计数：recorded/asym 自洽 → 绿（闸门不许误红）",
      ok_all(rows(_rp04, make_summary())))

def no_range_tables(d):
    d["extra"].pop("range_tables")
    d["counts"].pop("table_range")


check("有检出却删掉档位表 → 红", not broken(no_range_tables)["公差自检块自洽"]["ok"])


def silent_skip(d):
    d["extra"]["tol_conform"] = {"checked": 0, "exact": 0, "tighter": 0,
                                 "suspect": 0, "out_of_range": 0, "suspects": []}
    d["extra"].pop("range_tables")
    d["counts"].pop("table_range")


check("0 检出且无档位表也无原因 → 红（静默跳过）",
      not broken(silent_skip)["公差自检块自洽"]["ok"])

# ============ 8. 读数/队列/计数 ============
check("counts.review 与 review_queue 不等 → 红", not broken(
    lambda d: d["counts"].update({"review": 0}))["读数↔队列↔计数自洽"]["ok"])
check("review_queue 漏掉需复核项 → 红", not broken(
    lambda d: d["review_queue"].clear())["读数↔队列↔计数自洽"]["ok"])
check("review_groups 计数不等 → 红", not broken(
    lambda d: d["counts"].update({"review_groups": 9}))["读数↔队列↔计数自洽"]["ok"])


def dup_queue(d):
    """同一 id 重复入队：len(queue)/counts.review/组数一起涨，集合仍相等。

    这正是"只比集合"抓不到的一类：人工会白看第二遍，却没有任何一行报错。
    """
    d["review_queue"].append(copy.deepcopy(d["review_queue"][0]))
    d["counts"]["review"] = 2


check("review_queue 重复 id（计数跟着涨）→ 红",
      not broken(dup_queue)["读数↔队列↔计数自洽"]["ok"])


def drift_group(d):
    """组数、组内条目都对，只有组内容被改（同 count 变了）：下游客按组看人。"""
    d["review_groups"][0]["count"] = 2


check("review_groups 存储内容与重算不符 → 红",
      not broken(drift_group)["读数↔队列↔计数自洽"]["ok"])


def truncate_groups(d):
    """存下来的 review_groups 被截空，但 counts.review_groups 仍是正确组数。"""
    d["review_groups"] = []


check("review_groups 存空但 counts 说还有组 → 红",
      not broken(truncate_groups)["读数↔队列↔计数自洽"]["ok"])


# 读数/队列/组数再与 summary 对账（交付摘要给人看的总数，不能另写一套口径）。
def _sum_read(**kw):
    s = make_summary()
    s.update({"fused": {"items": 2}, "review": 1, "review_groups": 1})
    s.update(kw)
    return s


check("summary.fused.items 与契约 items 不符 → 红", not broken(
    lambda d: None, summary=_sum_read(fused={"items": 3}))["读数↔队列↔计数自洽"]["ok"])
check("summary.review 与队列不符 → 红", not broken(
    lambda d: None, summary=_sum_read(review=0))["读数↔队列↔计数自洽"]["ok"])
check("summary.review_groups 与重算组数不符 → 红", not broken(
    lambda d: None, summary=_sum_read(review_groups=2))["读数↔队列↔计数自洽"]["ok"])
check("summary 读数一致 → 绿（不误红）", ok_all(rows(make_doc(), _sum_read())))
check("旧 summary 无 fused/review 键 → 不假装对过、不误红",
      ok_all(rows(make_doc(), make_summary())))

# ============ 9. 基线汇总 ↔ 逐件求和 ============
doc, summary = make_doc(), make_summary()
declared = {"files": 1, "items": 2, "review": 1, "fields_hit": 2,
            "fields_missing": len(MISSING), "fields_conflict": 0,
            "range_tables": 1, "table_zones": 1, "table_usable": 1,
            "l3_tokens": 5}
tot = fc.audit_baseline_totals(declared, [(doc, summary)])[0]
check("基线汇总：逐件求和一致 → 绿", tot["ok"], tot["evidence"])
bad_tot = fc.audit_baseline_totals(dict(declared, items=3), [(doc, summary)])[0]
check("基线汇总：items 对不上 → 红", not bad_tot["ok"], bad_tot["evidence"])
check("基线汇总：只比声明里有的键（缺 l3_tokens 不报）",
      fc.audit_baseline_totals({k: v for k, v in declared.items() if k != "l3_tokens"},
                               [(doc, summary)])[0]["ok"])

# ============ 10. 闸门接线：check_chain_contract 的目录发现/聚合/告警级别 ============
# 前九节只测纯函数；这里测第 8 节真正挂进 foundation_check --quick 的那层接线。
# 接线错的表现：目录找错、坏件不聚合、该 BLOCKING 的只 WARN——纯函数全绿也照样漏报。
BASE_TOTALS = {"files": 1, "items": 2, "review": 1, "fields_hit": 2,
               "fields_missing": len(MISSING), "fields_conflict": 0,
               "range_tables": 1, "table_zones": 1, "table_usable": 1,
               "l3_tokens": 5}


def _dump(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def _case(root, name, doc=None, summary=None, totals=None):
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    if doc is not None:
        _dump(os.path.join(d, "contract.json"), doc)
    if summary is not None:
        _dump(os.path.join(d, "summary.json"), summary)
    if totals is not None:
        _dump(os.path.join(d, "baseline_summary.json"), totals)
    return d


def chain_rows(roots):
    """直接调闸门入口，拿它这一轮追加的 RESULTS（不污染模块全局）。"""
    saved_roots, saved = fc._chain_roots, fc.RESULTS
    fc._chain_roots = lambda: roots
    fc.RESULTS = []
    try:
        fc.check_chain_contract()
        return list(fc.RESULTS)
    finally:
        fc._chain_roots, fc.RESULTS = saved_roots, saved


@contextlib.contextmanager
def _cases():
    """固定临时目录：本机 tempfile 清理会被沙箱 safe-delete 拦截，改为覆盖写。"""
    d = os.path.join(ROOT, "out", "dsh_tmp", "contract_gate_cases")
    os.makedirs(d, exist_ok=True)
    yield d


with _cases() as td:
    ok_dir = _case(td, "ok", make_doc(), make_summary(), BASE_TOTALS)
    rs = chain_rows([ok_dir])
    check("接线：真实目录布局 → 7 行（六块+基线汇总）全绿",
          len(rs) == 7 and all(r["ok"] for r in rs),
          [(r["item"], r["ok"]) for r in rs if not r["ok"]])

    bad = copy.deepcopy(make_doc())
    bad["counts"]["fields_found"] = 3
    bad_dir = _case(td, "bad", bad, make_summary(), BASE_TOTALS)
    rs = chain_rows([bad_dir])
    red = [r for r in rs if not r["ok"]]
    check("接线：单点破坏 → 恰一行红且点名该件",
          len(red) == 1
          and red[0]["item"] == "字段块↔计数成对（BLOCKING）"
          and "bad" in red[0]["evidence"]
          and red[0]["blocking"] is True,
          [(r["item"], r["evidence"]) for r in red])

    nb_dir = _case(td, "no_baseline", make_doc(), make_summary())
    rs = chain_rows([nb_dir])
    nb = [r for r in rs if r["item"] == "基线汇总↔逐件求和"]
    check("接线：缺基线总表 → 只 WARN（不把缺总表当闸门失败）",
          len(nb) == 1 and not nb[0]["ok"] and nb[0]["blocking"] is False,
          nb)

    rs = chain_rows([])
    check("接线：无链路产物 → 只 WARN 且点名先跑基线",
          len(rs) == 1 and not rs[0]["ok"] and rs[0]["blocking"] is False
          and "先跑" in rs[0]["evidence"], rs)

# ============ 11. 真产物直配预演：counts.table_zones/table_usable ============
# 第 2/4 节用合成 doc 覆盖直配，但"夹具比真产物干净"会掩盖形状问题。
# 这里取最新 baseline 契约的真实形状，只补 counts 两键（值由 extra.tables 推导），
# 不重跑模型、不改产物：预演 RP-01 重跑后真产物走直配路径时的闸门行为。
# 没有 baseline 产物就明说跳过，不假装通过。
def _latest_baseline_contract():
    hits = glob.glob(os.path.join(ROOT, "out", "baseline_*", "*", "contract.json"))
    return max(hits, key=os.path.getmtime) if hits else None


_real_contract = _latest_baseline_contract()
if _real_contract:
    with open(_real_contract, encoding="utf-8") as f:
        _rdoc = json.load(f)
    _rtabs = _rdoc.get("extra", {}).get("tables") or []
    _rdoc["counts"]["table_zones"] = len(_rtabs)
    _rdoc["counts"]["table_usable"] = sum(1 for t in _rtabs if t.get("usable") is True)
    _rrows = rows(_rdoc, None)
    check("真产物直配：补 counts 两键后六块全绿", ok_all(_rrows),
          [(k, v["evidence"]) for k, v in _rrows.items() if not v["ok"]])
    check("真产物直配：证据点名 counts.table_zones（不是 summary 回退）",
          "计数(counts.table_zones)" in _rrows["表格块↔计数成对（BLOCKING）"]["evidence"],
          _rrows["表格块↔计数成对（BLOCKING）"]["evidence"])
    _rbad = copy.deepcopy(_rdoc)
    _rbad["counts"]["table_zones"] += 1
    check("真产物直配：只改 table_zones +1 → 表格行红",
          not rows(_rbad, None)["表格块↔计数成对（BLOCKING）"]["ok"])
else:
    print("  ⚠ 无 out/baseline_* 真产物，跳过直配预演（不假装通过）")

# ============ 12. 目录发现：baseline + 比它新的 chain* ============
# 只认一份 baseline，会让"修好链后新跑的 chain*"永远进不了闸：闸门绿着、新产物
# 没被验过。这里用临时 ROOT 造目录，证明新 chain 会进、旧 chain 不重复进，
# 且多根聚合时 baseline_summary 仍只对 baseline 根求和（不被新件对红）。
import time


def _tree(root, name, stamp, totals=None):
    d = os.path.join(root, "out", name, "case")
    os.makedirs(d, exist_ok=True)
    _dump(os.path.join(d, "contract.json"), make_doc())
    _dump(os.path.join(d, "summary.json"), make_summary())
    if totals is not None:
        _dump(os.path.join(root, "out", name, "baseline_summary.json"), totals)
    os.utime(os.path.join(root, "out", name), (stamp, stamp))
    return os.path.join(root, "out", name)


with _cases() as td:
    troot = os.path.join(td, "discovery")
    now = time.time()
    d_base = _tree(troot, "baseline_old", now - 100, BASE_TOTALS)
    d_stale = _tree(troot, "chain_stale", now - 200)
    d_fresh = _tree(troot, "chain_fresh", now + 100)
    saved_root = fc.ROOT
    fc.ROOT = troot
    try:
        got = fc._chain_roots()
    finally:
        fc.ROOT = saved_root
    check("发现：baseline + 比它新的 chain* 都进闸", got == [d_base, d_fresh], got)
    check("发现：早于 baseline 的旧 chain* 不重复进闸", d_stale not in got, got)
    rs = chain_rows([d_base, d_fresh])
    tot = [r for r in rs if r["item"] == "基线汇总↔逐件求和"]
    check("发现：多根聚合仍按 baseline 逐件对总表（新 chain 不参与）",
          len(tot) == 1 and tot[0]["ok"], tot)

# ============ 13. 真产物原生计数：新 chain* 直接审，不补键 ============
# 第 11 节是"给旧 baseline 补 counts 两键"的预演。若修好链后真跑过 chain*，
# 这里直接审原生落盘的 counts.table_zones/table_usable——预演再真也不如真件。
# 没有新产物就明说跳过，不假装通过。
def _native_contract():
    hits = []
    for p in glob.glob(os.path.join(ROOT, "out", "chain*", "*", "contract.json")):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:                          # noqa: BLE001
            continue
        if "table_zones" in (d.get("counts") or {}):
            sp = os.path.join(os.path.dirname(p), "summary.json")
            s = None
            if os.path.exists(sp):
                with open(sp, encoding="utf-8") as f:
                    s = json.load(f)
            hits.append((os.path.getmtime(p), p, d, s))
    return max(hits) if hits else None


_nat = _native_contract()
if _nat:
    _npath, _ndoc, _nsum = _nat[1], _nat[2], _nat[3]
    _nrows = rows(_ndoc, _nsum)
    check("真产物原生：六块全绿（counts 两键由链路落盘）", ok_all(_nrows),
          [(k, v["evidence"]) for k, v in _nrows.items() if not v["ok"]])
    check("真产物原生：证据点名 counts.table_zones（不是 summary 回退）",
          "计数(counts.table_zones)" in _nrows["表格块↔计数成对（BLOCKING）"]["evidence"],
          _nrows["表格块↔计数成对（BLOCKING）"]["evidence"])
    check("真产物原生：摘要读数已对账（fused.items 进证据）",
          isinstance(_nsum, dict) and isinstance(_nsum.get("fused"), dict)
          and "fused.items" in _nrows["读数↔队列↔计数自洽"]["evidence"],
          _nrows["读数↔队列↔计数自洽"]["evidence"])
    _nbad = copy.deepcopy(_ndoc)
    _nbad["counts"]["table_zones"] += 1
    check("真产物原生：只改 table_zones +1 → 表格行红",
          not rows(_nbad, _nsum)["表格块↔计数成对（BLOCKING）"]["ok"])
    if isinstance(_nsum, dict) and isinstance(_nsum.get("fused"), dict):
        _nsbad = copy.deepcopy(_nsum)
        _nsbad["fused"]["items"] += 1
        check("真产物原生：只改 summary.fused.items +1 → 读数行红",
              not rows(_ndoc, _nsbad)["读数↔队列↔计数自洽"]["ok"])
    else:
        print("  ⚠ 原生 chain 无 summary 读数键，跳过摘要负例（不假装通过）")
else:
    print("  ⚠ 无带原生 counts.table_zones 的 chain* 产物，跳过（不假装通过）")

# ============ 14. 五块完整性负例矩阵：删哪一块，闸门必须点到哪一块 ============
# 第 3 节只测了 fields/tol/表非数组三种；items、review_queue、extra.range_tables
# 三块"删了会不会红"从没证明过。缺一块仍 38/38 的闸门等于没这个断言。
FIVE = "五块齐全：读数/队列/表/字段/公差"
FIVE_CASES = [
    ("items", lambda d: d.pop("items"), FIVE),
    ("review_queue", lambda d: d.pop("review_queue"), FIVE),
    ("extra.tables", lambda d: d["extra"].pop("tables"), FIVE),
    ("extra.fields", lambda d: d["extra"].pop("fields"), FIVE),
    ("extra.range_tables", lambda d: d["extra"].pop("range_tables"), FIVE),
    ("extra.tol_conform", lambda d: d["extra"].pop("tol_conform"), FIVE),
]
for _name, _mutate, _want in FIVE_CASES:
    _rs = broken(_mutate)
    check("五块齐全：删 %s → 该行红且点名该块" % _name,
          not _rs[_want]["ok"] and _name in _rs[_want]["evidence"],
          _rs[_want]["evidence"])

_rt_rs = broken(lambda d: d["extra"].pop("range_tables"))
_rt_row = "区间表↔计数成对（BLOCKING）"
check("五块齐全：删 extra.range_tables（counts.table_range 仍为 1）→ 区间行红并点名",
      not _rt_rs[_rt_row]["ok"] and "range_tables" in _rt_rs[_rt_row]["evidence"],
      _rt_rs[_rt_row]["evidence"])

# ===== 空块显式存在：counts==0 不再给“缺键”放行 =====
_empty_sum = make_empty_summary()
_empty_rows = fc.audit_contract(make_empty_doc(), _empty_sum, native_counts=True)
check("空块：无表/无公差但五块显式存在 → 六行全绿（新产物口径）",
      ok_all({r["item"]: r for r in _empty_rows}),
      [(r["item"], r["evidence"]) for r in _empty_rows if not r["ok"]])

_empty_no_tab = copy.deepcopy(make_empty_doc())
_empty_no_tab["extra"].pop("tables")
_ent = {r["item"]: r for r in fc.audit_contract(
    _empty_no_tab, _empty_sum, native_counts=True)}
check("空块：counts.table_zones=0 也不再豁免缺 extra.tables",
      not _ent[FIVE]["ok"] and "extra.tables" in _ent[FIVE]["evidence"],
      _ent[FIVE]["evidence"])

_empty_no_rt = copy.deepcopy(make_empty_doc())
_empty_no_rt["extra"].pop("range_tables")
_enr = {r["item"]: r for r in fc.audit_contract(
    _empty_no_rt, _empty_sum, native_counts=True)}
check("空块：新产物真无公差也必须显式写 extra.range_tables（缺键 → 五块红）",
      not _enr[FIVE]["ok"] and "extra.range_tables" in _enr[FIVE]["evidence"],
      _enr[FIVE]["evidence"])
check("空块：旧 baseline 同类缺键（真无公差）→ 不误红",
      ok_all({r["item"]: r for r in fc.audit_contract(_empty_no_rt, _empty_sum)}),
      [(r["item"], r["evidence"]) for r in fc.audit_contract(
          _empty_no_rt, _empty_sum) if not r["ok"]])


def _no_tol(d):
    """真·无公差档位：块、计数、摘要三处一起为 0，闸门不许误红。"""
    d["extra"].pop("range_tables")
    d["counts"].pop("table_range", None)
    d["extra"]["tol_conform"] = {"checked": 0, "exact": 0, "tighter": 0,
                                 "suspect": 0, "out_of_range": 0,
                                 "table": [], "suspects": [],
                                 "reason": "本图无公差标注"}


_no_tol_sum = make_summary()
_no_tol_sum["tables"] = {"zones": 1, "usable": 1, "range_tables": 0, "range_steps": 0}
check("无公差档位：块/计数/摘要都为 0 → 不误红",
      ok_all(broken(_no_tol, summary=_no_tol_sum)),
      [(k, v["evidence"]) for k, v in broken(_no_tol, summary=_no_tol_sum).items()
       if not v["ok"]])

# ============ 15. 新 chain 禁用旧总表回退（baseline 仍允许回退） ============
# 旧 baseline 生成于 counts.table_zones/table_usable 落盘之前，回退 summary 是既定口径；
# 但若新 chain 也回退，"表格块↔计数成对"就被旧总表代答了——闸门绿着、新件没验原生计。
with _cases() as td:
    _legacy = copy.deepcopy(make_doc())
    drop_counts_tab(_legacy)
    _d_base = _case(td, "baseline_probe", _legacy, make_summary(), BASE_TOTALS)
    _d_chain = _case(td, "chain_probe", copy.deepcopy(_legacy), make_summary())
    _rs = chain_rows([_d_base, _d_chain])
    _tab = [r for r in _rs if r["item"] == "表格块↔计数成对（BLOCKING）"][0]
    check("新 chain 缺 counts 两键 → 表格行红、点名该件、不许 summary 代答",
          not _tab["ok"] and "chain_probe" in _tab["evidence"]
          and "counts.table_zones" in _tab["evidence"], _tab["evidence"])
    _rs = chain_rows([_d_base])
    check("baseline 缺 counts 两键 → 仍按 summary 回退（旧产物不误红）",
          all(r["ok"] for r in _rs), [(r["item"], r["evidence"]) for r in _rs if not r["ok"]])

# 真实产物接线：旧 baseline + 原生新 chain 必须全绿（本机有产物才跑，不假装通过）。
_bases = glob.glob(os.path.join(ROOT, "out", "baseline_*"))
_nat = _native_contract()
if _bases and _nat:
    _bdir = max(_bases, key=os.path.getmtime)
    _cdir = os.path.dirname(os.path.dirname(_nat[1]))
    _rs = chain_rows([_bdir, _cdir])
    check("真实产物接线：旧 baseline（回退）+ 原生新 chain（直读）→ 全绿",
          all(r["ok"] for r in _rs),
          [(r["item"], r["evidence"]) for r in _rs if not r["ok"]])
else:
    print("  ⚠ 无 baseline 或原生 chain，跳过新产物接线复核（不假装通过）")

# ============ 16. --quick 纳入：链路冒烟必须真挂在 quick 入口上 ============
# 前十五节都直接调 audit_contract / check_chain_contract：把 check_quick 里那一行调用
# 删掉，78 条仍会全绿，但 `--quick` 只是安静少掉七行（report 只数失败，32/32 也"绿"）——
# 这正是"闸门绿着、其实没验"的老毛病。Todo 要的是"纳入"，接线本身必须被机器钉住。
_saved_results = fc.RESULTS
fc.RESULTS = []
_quick_err = ""
try:
    fc.check_quick()
    _quick_rows = list(fc.RESULTS)
except Exception as e:                             # noqa: BLE001
    _quick_rows = list(fc.RESULTS)
    _quick_err = "%s: %s" % (type(e).__name__, e)
finally:
    fc.RESULTS = _saved_results

EXPECT_CHAIN = {FIVE, "读数↔队列↔计数自洽", "表格块↔计数成对（BLOCKING）",
                "字段块↔计数成对（BLOCKING）", "区间表↔计数成对（BLOCKING）",
                "公差自检块自洽", "基线汇总↔逐件求和"}
_chain = [r for r in _quick_rows if r["layer"] == fc.CHAIN_LAYER]
if fc._chain_roots():
    _miss = EXPECT_CHAIN - {r["item"] for r in _chain}
    check("接线：check_quick 真跑产出全部七条链路冒烟行",
          not _quick_err and not _miss,
          [_quick_err] if _quick_err else sorted(_miss))
else:
    check("接线：无产物时 check_quick 仍产出链路冒烟 WARN 行（证明调用在）",
          not _quick_err and len(_chain) == 1 and "先跑" in _chain[0]["evidence"],
          [_quick_err] if _quick_err else [(r["item"], r["evidence"]) for r in _chain])

print("CONTRACT_GATE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
