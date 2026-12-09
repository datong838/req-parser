# -*- coding: utf-8 -*-
"""foundation_check.py — 地基验收闸门（回答"地基够不够"，不是"文件在不在"）。

为什么要这份，而不是只用 `svc.py doctor`：
  doctor 只查 4 个 pip 包 + 引擎文件存在 + 端口/GPU。它证明不了：
    - DWG→DXF 转换器（AutoCAD accoreconsole）在不在 —— 25 个 DWG 全靠它
    - DXF(cadquery/ezdxf)、STEP(cadquery-ocp) 解析库能不能真解析
    - bge-m3 ONNX 能不能真建 session（M1b 去重地基）
    - 52 个 src 模块能不能全导入
    - 每层拿真实样本能不能真出结果（"能跑通"≠"文件在"）
  2026-12-02 用户明确要求"先把地基夯实再谈业务"，故立此闸门。

两档：
  --quick    静态地基：配置/依赖/二进制/模块导入/模型可加载/真实样本齐备/链路契约冒烟（秒级，无 GPU 推理）
  完整档     在 --quick 基础上真跑 L1/L2-a/L2-b/L3 各一层（分钟级，占用 GPU）

纪律：
  1. 每项必须给**证据**（数字/路径/样本名），不写"OK"两个字
  2. BLOCKING 项失败 → 退出码 1（可接 release_gate）
  3. WARN 项失败不阻断，但明确标出（如 DWG 未实测、rotation 样本少）
  4. 不修改任何数据；只读 + 临时产物写到 out/foundation_check/
  5. 链路冒烟只读既有契约产物（out/baseline_* 或 out/chain*），不重跑模型；
     没有产物时只报警告，不把"还没跑基线"误判成"地基坏了"

用法：
  python scripts/foundation_check.py --quick
  python scripts/foundation_check.py                 # 完整档
  python scripts/foundation_check.py --json          # 机器可读
"""
import argparse
import glob
import importlib
import json
import os
import re
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

RESULTS = []


def add(layer, item, ok, evidence, blocking=True):
    RESULTS.append({"layer": layer, "item": item, "ok": bool(ok),
                    "evidence": str(evidence), "blocking": blocking})
    return ok


def _sections():
    """从现状文档读七层总表，作为'地基应该有哪些层'的清单来源。"""
    p = os.path.join(ROOT, "docs", "02-执行", "感知层现状_2026-12-02.md")
    if not os.path.exists(p):
        return []
    rows = []
    for ln in open(p, encoding="utf-8"):
        if ln.startswith("| **") and "|" in ln[4:]:
            name = ln.split("|")[1].strip().strip("*")
            rows.append(name)
    return rows


# ---------------- 8. 链路冒烟：契约五块完整性（只读产物，不跑模型） ----------------
#
# "五块"指下游真正消费的五种交付面（不是顶层键的数量）：
#   1) items          读数（零丢弃）
#   2) review_queue   人工队列 + review_groups 聚合
#   3) extra.tables   表格结构（grid/records/usable）
#   4) extra.fields   字段投影（图号/材料/比例…）
#   5) extra.range_tables + extra.tol_conform  公差档位表与自检
#
# 为什么盯"成对出现"：证据块与计数分离写，任何一边漏写都不会报错——
# 下游按 counts 判"有没有表/字段"，按 extra 取内容；两者漂移就是静默丢块。
# 注意口径：`counts.table_range` 是**公差档位表**数（配 extra.range_tables），
# 不是表格区数；表格区数配 `counts.table_zones`（旧产物没有该键时退回 summary）。

CHAIN_LAYER = "链路冒烟"

CHAIN_BLOCK_ITEMS = (
    "五块齐全：读数/队列/表/字段/公差",
    "读数↔队列↔计数自洽",
    "表格块↔计数成对（BLOCKING）",
    "字段块↔计数成对（BLOCKING）",
    "区间表↔计数成对（BLOCKING）",
    "公差自检块自洽",
)


def _chain_roots():
    """找链路产物的根目录：最新 baseline_*，外加比它更新的 chain*。

    只认一份 baseline 会让"修好链之后新跑的 chain*"永远进不了闸——闸门绿着，
    新产物坏着。早于 baseline 的旧 chain* 不再重复审（避免同一批数据数两遍）；
    比 baseline 新的 chain* 必须一起审，否则新产物的原生计数字段没人验。
    """
    out = os.path.join(ROOT, "out")
    if not os.path.isdir(out):
        return []
    bases = [p for p in glob.glob(os.path.join(out, "baseline_*")) if os.path.isdir(p)]
    chains = [p for p in glob.glob(os.path.join(out, "chain*")) if os.path.isdir(p)]
    chains.sort(key=os.path.getmtime)
    if bases:
        base = max(bases, key=os.path.getmtime)
        fresh = [p for p in chains if os.path.getmtime(p) > os.path.getmtime(base)]
        return [base] + fresh
    return chains[-3:]


def _iter_contracts(root):
    """root 下的契约（递归，但排除逐页子目录 p1/p2…，避免同一份数据数两遍）。"""
    hits = []
    for p in sorted(glob.glob(os.path.join(root, "**", "contract.json"), recursive=True)):
        if re.fullmatch(r"p\d+", os.path.basename(os.path.dirname(p))):
            continue
        if os.sep + "_pages" + os.sep in p:
            continue
        hits.append(p)
    return hits


def _block(name, ok, evidence, blocking=True):
    return {"item": name, "ok": bool(ok), "evidence": str(evidence)[:300],
            "blocking": bool(blocking)}


def audit_contract(doc, summary=None, native_counts=False):
    """对一份链路契约做五块完整性断言 → [{item, ok, evidence, blocking}]。

    纯读，不写盘、不依赖 GPU；`summary` 是该契约同目录的 summary.json（可缺）。

    `native_counts=True` 只给"比 baseline 新的 chain 产物"用：这些产物由当前链路
    生成，必须原生落盘 `counts.table_zones/table_usable`，且空 `extra.range_tables`
    也要显式写 list。旧 baseline 生成于这些键落地之前，允许回退 summary.tables /
    缺省空档位块——但"新产物也回退"正是链路冒烟要防的静默漂移（闸门绿着，新件
    其实没被原生计数验过），故新旧分开。
    """
    import field_projection as fp
    import output_contract as oc

    rows = []
    counts = doc.get("counts") if isinstance(doc.get("counts"), dict) else {}
    extra = doc.get("extra") if isinstance(doc.get("extra"), dict) else {}
    items = doc.get("items") if isinstance(doc.get("items"), list) else []
    queue = doc.get("review_queue") if isinstance(doc.get("review_queue"), list) else []
    groups = doc.get("review_groups") if isinstance(doc.get("review_groups"), list) else []
    tables = extra.get("tables") if isinstance(extra.get("tables"), list) else []
    fld = extra.get("fields") if isinstance(extra.get("fields"), dict) else {}
    rts = extra.get("range_tables") if isinstance(extra.get("range_tables"), list) else []
    tc = extra.get("tol_conform") if isinstance(extra.get("tol_conform"), dict) else {}

    # ---- 1. 五块齐全 ----
    schema_err = ""
    try:
        oc.validate(doc)
    except Exception as e:                        # noqa: BLE001 —— 契约校验失败要报，不吞
        schema_err = "%s: %s" % (type(e).__name__, e)
    items_ok = isinstance(doc.get("items"), list) and counts.get("items") == len(items)
    queue_ok = (isinstance(doc.get("review_queue"), list)
                and isinstance(doc.get("review_groups"), list))
    # 空块也必须是“显式空 list”：`counts.table_zones == 0` 不能给缺键放行，
    # 否则“真没表”与“链路漏写整个块”在契约里同形（本轮修的多页合并即此）。
    tables_ok = isinstance(extra.get("tables"), list)
    fields_ok = all(k in fld for k in ("fields", "missing", "conflicts"))
    tol_ok = "checked" in tc and isinstance(tc.get("suspects"), list)
    # 旧 baseline 生成于“空 range_tables 也落盘”之前：真无档位表/无自检指向时允许缺键。
    # 新产物（比 baseline 新的 chain*）必须显式落盘，缺键即五块不齐。
    rts_ok = (isinstance(extra.get("range_tables"), list)
              or (not native_counts
                  and not counts.get("table_range")
                  and not tc.get("table")))
    # 哪块坏就点哪块的名字：只报 True/False，读的人还得自己反推缺的是哪一块。
    # 第五块由 range_tables + tol_conform 两键组成，分开点名便于定位，仍算一块。
    blocks = [("items", items_ok), ("review_queue", queue_ok),
              ("extra.tables", tables_ok), ("extra.fields", fields_ok),
              ("extra.range_tables", rts_ok), ("extra.tol_conform", tol_ok)]
    bad_blocks = [n for n, v in blocks if not v]
    ok = bool(not bad_blocks and not schema_err)
    rows.append(_block(
        "五块齐全：读数/队列/表/字段/公差", ok,
        "块齐全=%s；items=%d/queue=%d/组=%d/表=%d/字段命中=%s/公差检=%s%s"
        % ("/".join(n for n, _ in blocks), len(items), len(queue), len(groups),
           len(tables), counts.get("fields_found", "-"), tc.get("checked", "-"),
           ("；validate 失败：%s" % schema_err) if schema_err else "")
        if ok else
        "缺块/结构不符：%s%s"
        % ("、".join(bad_blocks) or "（无，schema 校验失败）",
           ("；validate 失败：%s" % schema_err) if schema_err else "")))

    # ---- 2. 读数 ↔ 队列 ↔ 计数 ----
    # 只比"集合相等"不够：重复 id 会让 len(queue) 与 counts.review 一起涨、集合仍相等，
    # 人工队列会白看第二遍却不报错；只比组数也不够：review_groups 存储内容漂移时
    # 下游按组看人、闸门按数目看，同样静默。故队列 id 必须唯一、必须来自 items，
    # 存储的 review_groups 必须逐组等于按 queue 重算的结果（含顺序，生产者唯一）。
    ids = [it.get("id") for it in items]
    need = {it.get("id") for it in items if it.get("review_required")}
    qids = [q.get("id") for q in queue]
    got = set(qids)
    calc_groups = oc.group_review(queue)
    ids_uniq = len(set(ids)) == len(ids)
    queue_uniq = len(set(qids)) == len(qids)
    queue_subset = got <= set(ids)
    stat_sum = sum((counts.get("by_status") or {}).values()) if isinstance(
        counts.get("by_status"), dict) else None
    # 与 summary 三方对账：交付摘要（fused.items/review/review_groups）是给人看的总数，
    # 契约内部再自洽，摘要写错也照样没人报错——表格/字段两行早已对过 summary，
    # 读数这行此前漏了同一层（同一份数据两处口径，漂移即静默改口径）。
    # 旧 summary 没有这些键时不假装对过；写了就必须等。
    sum_bad = []
    fused = (summary or {}).get("fused")
    if isinstance(fused, dict) and "items" in fused and fused.get("items") != len(items):
        sum_bad.append("summary.fused.items=%s≠%d" % (fused.get("items"), len(items)))
    if summary is not None and "review" in summary and summary.get("review") != len(queue):
        sum_bad.append("summary.review=%s≠%d" % (summary.get("review"), len(queue)))
    if (summary is not None and "review_groups" in summary
            and summary.get("review_groups") != len(calc_groups)):
        sum_bad.append("summary.review_groups=%s≠%d"
                       % (summary.get("review_groups"), len(calc_groups)))
    sum_src = "fused.items=%s/队列=%s/组=%s" % (
        fused.get("items", "-") if isinstance(fused, dict) else "-",
        (summary or {}).get("review", "-"), (summary or {}).get("review_groups", "-"))
    ok = (ids_uniq
          and queue_uniq
          and queue_subset
          and counts.get("items") == len(items)
          and stat_sum == len(items)
          and counts.get("review") == len(queue)
          and counts.get("review_groups") == len(calc_groups)
          and need == got
          and groups == calc_groups
          and not sum_bad)
    rows.append(_block(
        "读数↔队列↔计数自洽", ok,
        "items=counts=%s 状态和=%s 队列=%d/%s 组=%d/%s id唯一=%s 队列唯一=%s 队列⊆items=%s 组重算=%s 汇总=%s%s"
        % (counts.get("items"), stat_sum, len(queue), counts.get("review"),
           len(calc_groups), counts.get("review_groups"),
           ids_uniq, queue_uniq, queue_subset,
           "一致" if groups == calc_groups else "漂移", sum_src,
           "" if not sum_bad else "；" + "、".join(sum_bad[:3]))))

    # ---- 3. 表格块 ↔ 计数（成对出现） ----
    expected = len(tables)
    declared = counts.get("table_zones")
    count_src = "counts.table_zones"
    if declared is None and native_counts:
        # 新产物不许用旧总表代答：summary 写对了、契约没写，下游按 counts 判"有没有表"
        # 仍会当成无表——这就是同一份数据两个口径，必须红。
        count_src = "缺 counts.table_zones（新产物必须原生落盘，不许回退 summary）"
    elif declared is None:
        declared = ((summary or {}).get("tables") or {}).get("zones")
        count_src = "summary.tables.zones（旧产物无 counts.table_zones）"
    if declared is None and expected == 0 and not native_counts:
        declared = 0                       # 无表且无计数：没有可丢的东西，按 0 过
        count_src = "无表按 0（未声明计数）"
    declared_usable = counts.get("table_usable")
    usable_src = "counts.table_usable"
    if declared_usable is None and native_counts:
        usable_src = "缺 counts.table_usable（新产物必须原生落盘）"
    elif declared_usable is None:
        declared_usable = ((summary or {}).get("tables") or {}).get("usable")
        usable_src = "summary.tables.usable（旧产物回退）"
    if declared_usable is None and expected == 0 and not native_counts:
        declared_usable = 0
    usable = sum(1 for t in tables if t.get("usable") is True)
    shape_bad = []
    for t in tables:
        zone = t.get("zone")
        if not (isinstance(zone, str) and zone.strip()):
            shape_bad.append("zone 为空")
            continue
        if not isinstance(t.get("rows"), list) or t.get("n_rows") != len(t["rows"]):
            shape_bad.append("%s n_rows≠rows" % zone)
        if not isinstance(t.get("usable"), bool):
            shape_bad.append("%s usable 非布尔" % zone)
        if not isinstance(t.get("records"), list):
            shape_bad.append("%s 缺 records" % zone)
        if t.get("usable") and not t.get("records"):
            shape_bad.append("%s usable 但 records 为空" % zone)
    sum_tab = (summary or {}).get("tables") or {}
    summary_ok = True
    if summary is not None and sum_tab:
        summary_ok = (sum_tab.get("zones") == expected
                      and sum_tab.get("usable") == usable
                      and sum_tab.get("range_tables") == len(rts))
    ok = (declared is not None and declared == expected
          and declared_usable == usable and not shape_bad and summary_ok)
    rows.append(_block(
        "表格块↔计数成对（BLOCKING）", ok,
        "tables=%d 计数(%s)=%s usable=%d/%s(%s) 结构=%s 汇总=%s"
        % (expected, count_src, declared, usable, declared_usable, usable_src,
           shape_bad[:2] or "ok", "ok" if summary_ok else "与 summary 不符")))

    # ---- 4. 字段块 ↔ 计数（成对出现） ----
    fields = fld.get("fields") if isinstance(fld.get("fields"), dict) else {}
    missing = fld.get("missing") if isinstance(fld.get("missing"), list) else []
    conflicts = fld.get("conflicts") if isinstance(fld.get("conflicts"), list) else []
    canon = set(fp.KEY_ALIASES)
    not_missing = canon - set(missing)
    found_declared = counts.get("fields_found")
    expect_found = len(canon) - len(missing)
    fields_bad = []
    if len(set(missing)) != len(missing):
        fields_bad.append("missing 重复")
    if not set(missing) <= canon:
        fields_bad.append("missing 含未知字段")
    if not set(conflicts) <= canon:
        fields_bad.append("conflicts 含未知字段")
    if not not_missing <= set(fields):
        fields_bad.append("非 missing 字段未落盘")
    if len([k for k in fields if k in canon]) != expect_found:
        fields_bad.append("落盘字段数≠%d" % expect_found)
    if any((fields.get(k) or {}).get("status") != "conflict" for k in conflicts):
        fields_bad.append("conflicts 状态不是 conflict")
    if counts.get("fields_conflict") != len(conflicts):
        fields_bad.append("fields_conflict≠%d" % len(conflicts))
    if summary is not None and isinstance(summary.get("fields"), dict):
        expect_map = {k: (fields.get(k) or {}).get("value") for k in canon if k in fields}
        if expect_map != summary["fields"]:
            fields_bad.append("与 summary.fields 不符")
        if sorted(summary.get("fields_missing") or []) != sorted(missing):
            fields_bad.append("与 summary.fields_missing 不符")
        if sorted(summary.get("fields_conflict") or []) != sorted(conflicts):
            fields_bad.append("与 summary.fields_conflict 不符")
    ok = (found_declared == expect_found and not fields_bad)
    rows.append(_block(
        "字段块↔计数成对（BLOCKING）", ok,
        "fields_found=%s/应为%d 落盘=%d missing=%d conflict=%d%s"
        % (found_declared, expect_found, len([k for k in fields if k in canon]),
           len(missing), len(conflicts),
           "" if not fields_bad else "；问题：" + "、".join(fields_bad[:3]))))

    # ---- 5. 区间表 ↔ 计数（成对出现） ----
    rt_bad = []
    for rt in rts:
        entries = rt.get("entries")
        if not isinstance(entries, list):
            rt_bad.append("%s 缺 entries" % rt.get("zones"))
            continue
        if rt.get("n") != len(entries):
            rt_bad.append("%s n≠entries" % rt.get("zones"))
        if not isinstance(rt.get("zones"), list) or not rt.get("zones"):
            rt_bad.append("zones 为空")
        for e in entries:
            try:
                if float(e.get("lo")) > float(e.get("hi")):
                    rt_bad.append("%s 区间倒置" % e.get("range"))
            except (TypeError, ValueError):
                rt_bad.append("%s 区间非数" % e.get("range"))
            if not isinstance(e.get("tolerances"), list) or not e["tolerances"]:
                rt_bad.append("%s 允差为空" % e.get("range"))
    rt_declared = counts.get("table_range")
    pair_ok = (rt_declared == len(rts)) if rts else (rt_declared in (None, 0))
    if tc.get("table") and rts:
        known = {z for rt in rts for z in (rt.get("zones") or [])}
        if not set(tc["table"]) <= known:
            rt_bad.append("tol_conform.table 指向未登记的表")
    elif tc.get("table") and not rts:
        rt_bad.append("tol_conform 指向档位表但 extra.range_tables 缺失")
    ok = pair_ok and not rt_bad
    rows.append(_block(
        "区间表↔计数成对（BLOCKING）", ok,
        "range_tables=%d counts.table_range=%s 结构=%s"
        % (len(rts), rt_declared, rt_bad[:2] or "ok")))

    # ---- 6. 公差自检块 ----
    tc_bad = []
    parts = sum(int(tc.get(k) or 0)
                for k in ("exact", "tighter", "suspect", "out_of_range"))
    checked = int(tc.get("checked") or 0)
    if checked != parts:
        tc_bad.append("checked≠分项和")
    suspect = int(tc.get("suspect") or 0)
    if len(tc.get("suspects") or []) != min(suspect, 50):
        tc_bad.append("suspects 截断数不符")
    if checked and not rts:
        tc_bad.append("有检出却无档位表")
    if not checked and not tc.get("table") and not tc.get("reason"):
        tc_bad.append("0 检出且无原因（静默跳过）")
    # RP-04：角度/形位/单侧只记录不判，记录数与分项必须自洽；asym 是 checked 的子集。
    # 旧产物没有这些键，不假装对过（只在写了的时候校验）。
    kinds = tc.get("recorded_kinds")
    if "recorded" in tc or isinstance(kinds, dict):
        rec = int(tc.get("recorded") or 0)
        kind_sum = sum(int(v or 0) for v in (kinds or {}).values())
        if rec != kind_sum:
            tc_bad.append("recorded≠分项和")
    asym = int(tc.get("asym") or 0)
    if asym > checked:
        tc_bad.append("asym>checked")
    # 与 summary.tol_conform 三方对账：下游复核摘要按这里的 checked/分项报"查了多少"，
    # 契约内部自洽但摘要数不同，等于同一份公差自检写出两个结论。只在摘要写了该键时对。
    sum_tc = (summary or {}).get("tol_conform")
    if isinstance(sum_tc, dict) and sum_tc:
        for k in ("checked", "exact", "tighter", "suspect", "out_of_range"):
            if k in sum_tc and sum_tc.get(k) != tc.get(k):
                tc_bad.append("summary.tol_conform.%s=%s≠%s"
                              % (k, sum_tc.get(k), tc.get(k)))
        if "table" in sum_tc and (sum_tc.get("table") or []) != (tc.get("table") or []):
            tc_bad.append("summary.tol_conform.table 与契约不符")
    ok = not tc_bad
    rows.append(_block(
        "公差自检块自洽", ok,
        "checked=%d=分项%s 不对称=%d 记录=%s suspects=%d/%s 档位表=%s 汇总=%s%s"
        % (checked, parts, asym, tc.get("recorded", "-"),
           len(tc.get("suspects") or []), min(suspect, 50),
           tc.get("table") or "无",
           ("checked=%s" % sum_tc.get("checked", "-")) if isinstance(sum_tc, dict) else "-",
           "" if not tc_bad else "；问题：" + "、".join(tc_bad[:3]))))

    return rows


def audit_baseline_totals(declared, pairs):
    """baseline_summary.json 的总数 ↔ 逐件契约/汇总求和。

    `pairs` = [(doc, summary), ...]。返回 [{item, ok, evidence, blocking}]。
    只比 declared 里写了的键；没写的键不假装对过。
    """
    import field_projection as fp
    sums = {"files": len(pairs), "items": 0, "review": 0, "fields_hit": 0,
            "fields_missing": 0, "fields_conflict": 0, "range_tables": 0,
            "table_zones": 0, "table_usable": 0, "l3_tokens": 0}
    for doc, summary in pairs:
        counts = doc.get("counts") or {}
        extra = doc.get("extra") or {}
        fld = extra.get("fields") or {}
        missing = fld.get("missing") or []
        tabs = extra.get("tables") or []
        sums["items"] += int(counts.get("items") or 0)
        sums["review"] += int(counts.get("review") or 0)
        sums["fields_missing"] += len(missing)
        sums["fields_hit"] += len(fp.KEY_ALIASES) - len(missing)
        sums["fields_conflict"] += len(fld.get("conflicts") or [])
        sums["range_tables"] += len(extra.get("range_tables") or [])
        sums["table_zones"] += len(tabs)
        sums["table_usable"] += sum(1 for t in tabs if t.get("usable") is True)
        sums["l3_tokens"] += int(((summary or {}).get("engines") or {}).get("teleocr_l3") or 0)
    diffs = []
    for key, val in sums.items():
        if key in declared and declared[key] != val:
            diffs.append("%s=%s(声明 %s)" % (key, val, declared[key]))
    keys = [k for k in sums if k in declared]
    return [_block("基线汇总↔逐件求和", not diffs,
                   "%d 键对齐%s" % (len(keys), "" if not diffs else "；不符：" + "、".join(diffs[:4])))]


def check_chain_contract():
    """链路冒烟：读既有契约产物，断言五块完整且证据块/计数成对。"""
    roots = _chain_roots()
    if not roots:
        add(CHAIN_LAYER, "契约产物可发现", False,
            "无 out/baseline_* 或 out/chain* 产物；先跑一次基线再冒烟", False)
        return
    agg = {}          # item -> {"ok": int, "total": int, "fail": [name...]}
    pairs = []
    base_pairs = []   # 只有 baseline 根的逐件产物，专供 baseline_summary 对总数
    # 只有在"存在 baseline"的环境里才把更新的 chain 当新产物：没有 baseline 时
    # 那些 chain 本身就是历史产物，强求原生计数会把旧环境一夜判红。
    has_baseline = os.path.basename(roots[0]).startswith("baseline_")
    for root in roots:
        native = has_baseline and root != roots[0]
        for cpath in _iter_contracts(root):
            name = os.path.basename(os.path.dirname(cpath))
            try:
                doc = json.load(open(cpath, encoding="utf-8"))
                sp = os.path.join(os.path.dirname(cpath), "summary.json")
                summary = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else None
            except Exception as e:                 # noqa: BLE001
                add(CHAIN_LAYER, "读取 %s" % name, False, repr(e), True)
                continue
            pairs.append((doc, summary))
            if root == roots[0]:
                base_pairs.append((doc, summary))
            for r in audit_contract(doc, summary, native_counts=native):
                a = agg.setdefault(r["item"], {"ok": 0, "total": 0, "fail": [], "why": ""})
                a["total"] += 1
                if r["ok"]:
                    a["ok"] += 1
                else:
                    a["fail"].append(name)
                    if not a["why"]:
                        # 聚合行只说"哪几件失败"仍要人自己翻件；留第一条原因，
                        # 让 38 行里的红行自解释（只留一条，避免证据里堆文件名）。
                        a["why"] = r["evidence"]
    if not pairs:
        add(CHAIN_LAYER, "契约产物可发现", False,
            "%s 下无 contract.json" % os.path.basename(roots[0]), True)
        return
    order = [k for k in CHAIN_BLOCK_ITEMS if k in agg] + [k for k in agg if k not in CHAIN_BLOCK_ITEMS]
    for item in order:
        a = agg[item]
        bad = a["total"] - a["ok"]
        add(CHAIN_LAYER, item, bad == 0,
            "%d/%d 份通过%s" % (a["ok"], a["total"],
                               "" if not bad else "；失败：" + "、".join(a["fail"][:3])
                               + "｜" + (a.get("why") or "")[:120]),
            True)
    # 基线汇总（若有）再对一次总数：防"逐件都对、总表还是旧数"。
    # 只拿 baseline 根的逐件产物求和——比 baseline 新的 chain* 不在总表口径里，
    # 混进来会让一条正确的基线总表被新件"对红"。
    bpath = os.path.join(roots[0], "baseline_summary.json")
    if os.path.exists(bpath):
        try:
            declared = json.load(open(bpath, encoding="utf-8"))
        except Exception as e:                     # noqa: BLE001
            add(CHAIN_LAYER, "基线汇总↔逐件求和", False, repr(e), True)
        else:
            for r in audit_baseline_totals(declared, base_pairs):
                add(CHAIN_LAYER, r["item"], r["ok"], r["evidence"], r["blocking"])
    else:
        add(CHAIN_LAYER, "基线汇总↔逐件求和", False,
            "无 baseline_summary.json（不把缺总表当通过）", False)


def check_quick():
    import settings
    import engines

    # ---- 0. 代码地基：52 模块全导入 ----
    mods = [f[:-3] for f in os.listdir(os.path.join(ROOT, "src")) if f.endswith(".py")]
    bad = []
    for m in sorted(mods):
        try:
            importlib.import_module(m)
        except Exception as e:
            bad.append("%s:%s" % (m, type(e).__name__))
    add("代码", "src 模块全导入", not bad,
        "%d 模块，失败 %s" % (len(mods), bad or "0"), True)

    # ---- 1. 参数地基：端口唯一（只查有端口的 VLM 引擎；paddle_l1 进程内不占端口）----
    try:
        named = [(e, c["port"]) for e, c in engines.ENGINES.items() if "port" in c]
        ports = [p for _, p in named]
        uniq = len(ports) == len(set(ports))
        add("参数", "引擎端口唯一", uniq,
            " ".join("%s:%d" % (e, p) for e, p in sorted(named)), True)
    except Exception as e:
        add("参数", "引擎端口唯一", False, repr(e), True)

    # ---- 2. 二进制地基：llama-server 原版+补丁版、AutoCAD 转换器 ----
    for label, path in (("llama-server 原版", engines.LLAMACPP_STOCK),
                        ("llama-server 补丁版", engines.LLAMACPP_PATCHED)):
        add("二进制", label, os.path.exists(path),
            "%s (%s)" % (path, "存在" if os.path.exists(path) else "缺失"), True)
    # DWG 转换器：从 dwg2dxf.py 读 ACC（避免写死两处）
    acc = None
    try:
        src = open(os.path.join(ROOT, "scripts", "dwg2dxf.py"), encoding="utf-8").read()
        m = re.search(r'^ACC\s*=\s*r?["\']([^"\']+)["\']', src, re.M)
        acc = m.group(1) if m else None
    except Exception:
        pass
    add("二进制", "DWG→DXF 转换器(AutoCAD accoreconsole)",
        bool(acc and os.path.exists(acc)),
        acc or "dwg2dxf.py 未定义 ACC", True)

    # ---- 3. 依赖地基：doctor 的 4 包 + 隐藏的解析库 ----
    import importlib.metadata as md
    want = {
        "paddleocr": ("L1 OCR", True), "paddlepaddle": ("L1 推理", True),
        "pymupdf": ("L0/渲染", True), "onnxruntime": ("M1b embedding", True),
        "ezdxf": ("DXF 通道", True), "cadquery": ("STEP 通道", True),
        "cadquery-ocp": ("STEP 几何内核", True), "pillow": ("图像", True),
        "numpy": ("数值", True), "shapely": ("几何", True),
    }
    for pkg, (why, blocking) in want.items():
        try:
            v = md.version(pkg)
            add("依赖", "pkg:%s (%s)" % (pkg, why), True, v, blocking)
        except Exception:
            add("依赖", "pkg:%s (%s)" % (pkg, why), False, "未安装", blocking)

    # ---- 4. 权重地基：每个引擎的 model + mmproj 尺寸合理（不是只看存在）----
    for name, cfg in sorted(engines.ENGINES.items()):
        if cfg.get("kind") != "vlm":
            continue
        for k in ("model", "mmproj"):
            p = cfg[k]
            ok = os.path.exists(p) and os.path.getsize(p) > 1024 * 1024
            add("权重", "%s.%s" % (name, k), ok,
                "%s (%s)" % (os.path.basename(p),
                             "%.0fMB" % (os.path.getsize(p) / 1e6) if os.path.exists(p) else "缺失"),
                True)
    # bge-m3（M1b 去重地基，doctor 没查）
    bge = settings.model_path("bge_m3_onnx", "model_quantized.onnx")
    add("权重", "bge-m3 ONNX", os.path.exists(bge),
        "%s (%s)" % (bge, "%.0fMB" % (os.path.getsize(bge) / 1e6) if os.path.exists(bge) else "缺失"),
        True)

    # ---- 5. 运行时地基：bge-m3 能真建 session ----
    try:
        import onnxruntime as ort
        t0 = time.time()
        s = ort.InferenceSession(bge, providers=["CPUExecutionProvider"])
        add("运行时", "bge-m3 session 可建", True,
            "%.2fs, inputs=%s" % (time.time() - t0, [i.name for i in s.get_inputs()]), True)
    except Exception as e:
        add("运行时", "bge-m3 session 可建", False, repr(e), True)

    # ---- 6. 样本地基：真实样本齐备（没样本=没法演练）----
    samples_root = settings._load()["samples_root"]
    # 扩展名别只写单数：本批真实样本是 `.stp` 不是 `.step`，
    # 只 glob 一个后缀会把"有 9 件"误报成"0 件"——检查器说谎比没检查更危险。
    exts = {"pdf": (".pdf",), "dxf": (".dxf", "*.DXF"),
            "dwg": (".dwg",), "step": (".step", ".stp")}
    counts = {}
    for ext, pats in exts.items():
        hit = set()
        for pat in pats:
            if pat.startswith("*"):
                hit |= {os.path.normcase(p) for p in
                        glob.glob(os.path.join(samples_root, "**", pat), recursive=True)}
                continue
            for case in (pat, pat.upper()):
                hit |= {os.path.normcase(p) for p in
                        glob.glob(os.path.join(samples_root, "**", "*" + case), recursive=True)}
        counts[ext] = len(hit)
    for ext, n in counts.items():
        add("样本", "真实 .%s 样本" % ext, n > 0, "%d 件" % n, ext in ("pdf", "dxf"))

    # ---- 7. 单通道能力（无需 GPU）：DXF 解析 / STEP 解析 ----
    try:
        import dxf_channel
        dxf = glob.glob(os.path.join(samples_root, "**", "*.dxf"), recursive=True)
        dxf = [d for d in dxf if "__MACOSX" not in d]
        if dxf:
            d = dxf_channel.read(dxf[0])
            add("通道", "DXF 解析", d.get("n_entities", 0) > 0,
                "%s → %d 实体 / %d tokens" % (os.path.basename(dxf[0]),
                                              d.get("n_entities", 0), len(d.get("tokens", []))), True)
    except Exception as e:
        add("通道", "DXF 解析", False, repr(e), True)
    # ---- 7b. A28 判据自洽：探针说的"有没有文字"必须和矢量通道实读一致 ----
    # 判据说谎比没判据更危险：说"有文字"→ 走矢量通道拿到空；说"没文字"→ 白烧 OCR。
    try:
        import l0_vector
        import dxf_channel as _dxfc
        cand = sorted([d for d in glob.glob(os.path.join(samples_root, "**", "*.dxf"),
                                            recursive=True) if "__MACOSX" not in d],
                      key=os.path.getsize)
        if not cand:
            add("通道", "A28 文字转曲线判据自洽", False, "无 DXF 样本可验", True)
        else:
            pr = l0_vector.probe(cand[0])
            n_tok = len(_dxfc.read(cand[0]).get("tokens", []))
            agree = pr["checked"] != "none" and ((pr["texts"] == 0) == (n_tok == 0))
            add("通道", "A28 文字转曲线判据自洽", agree,
                "%s → 探针 texts=%s(%s) / 通道 tokens=%d"
                % (os.path.basename(cand[0]), pr["texts"], pr["checked"], n_tok), True)
    except Exception as e:
        add("通道", "A28 文字转曲线判据自洽", False, repr(e), True)
    # ---- 7c. A28 真样本回归：文字转曲线件必须被判 RENDER_ONLY ----
    # 样本在 out/layers_batch2_fix（dwg2dxf 转出来的），没有就跳过——别把"没样本"当失败。
    outlined = [p for p in glob.glob(os.path.join(ROOT, "out", "layers_batch2_fix", "*.dxf"))
                if os.path.getsize(p) > 20 * 1024 * 1024]
    if outlined:
        try:
            import l0_vector
            pr = l0_vector.probe(sorted(outlined, key=os.path.getsize)[0])
            add("通道", "A28 转曲线件判 RENDER_ONLY", pr["outlined"],
                "%s → %s 实体 / %s 文字"
                % (os.path.basename(sorted(outlined, key=os.path.getsize)[0]),
                   pr["entities"], pr["texts"]), True)
        except Exception as e:
            add("通道", "A28 转曲线件判 RENDER_ONLY", False, repr(e), True)
    try:
        import cadquery as cq
        # 同样要认 `.stp`：批次2 的 9 件全是 .stp，只认 .step 会假红。
        step = []
        for pat in ("D:/work/projects/cad_adepter/**/*.step",
                    "D:/work/projects/cad_adepter/**/*.stp"):
            step += glob.glob(pat, recursive=True)
        if step:
            s = cq.importers.importStep(step[0])
            add("通道", "STEP 解析", len(s.solids().vals()) > 0,
                "%s → %d solids" % (os.path.basename(step[0]), len(s.solids().vals())),
                False)  # STEP 非主线，WARN
    except Exception as e:
        add("通道", "STEP 解析", False, repr(e), False)

    # ---- 8. 链路冒烟：既有契约产物的五块完整性（只读，不跑模型）----
    check_chain_contract()


def check_full():
    """真跑每层（GPU）。用最小真实样本，逐层断言出结果。"""
    import decode_lock
    import gpu_lease
    import l3_tasks
    import ocr_l1
    import pdf_channel

    samples_root = settings_root()
    # 找一张已渲染的真实页图（用 L0 探针存量，避免重复渲染）
    imgs = glob.glob(os.path.join(ROOT, "out", "probe_l0", "*_raw.png"))
    preferred = os.path.join(ROOT, "out", "probe_l0", "cov_13201_p2_raw.png")
    if os.path.exists(preferred):
        # A24 回归页固定入闸：多表格混合页曾让整页 table 任务截断。
        imgs = [preferred] + [p for p in imgs if p != preferred]
    if not imgs:
        # 现场渲染一页
        pdfs = glob.glob(os.path.join(samples_root, "**", "*.pdf"), recursive=True)
        if not pdfs:
            add("全链路", "样本页可用", False, "无 PDF/PNG 样本", True)
            return
        pages = pdf_channel.render_pages(pdfs[0], dpi=300,
                                         outdir=os.path.join(ROOT, "out", "foundation_check"))
        imgs = [pages[0]["png"]]
    img = imgs[0]
    add("全链路", "测试页选定", True, img, True)

    # L1 PaddleOCR（CPU，慢，约 60s 首启）
    try:
        t0 = time.time()
        toks = ocr_l1.run(img)
        add("L1", "PaddleOCR 真跑", len(toks) > 0,
            "%d tokens / %.1fs" % (len(toks), time.time() - t0), True)
    except Exception as e:
        add("L1", "PaddleOCR 真跑", False, repr(e), True)

    # L2-a / L2-b：真跑一次，断言非空文本 + 无异常
    for engine, label in (("hunyuan_l2", "L2-a 符号权威"),
                          ("qwen_l2b", "L2-b 整图对照")):
        try:
            g0 = gpu_lease.gpu_used()
            t0 = time.time()
            r = gpu_lease.run_lease(engine, img)
            txt = r.get("text", "")
            g1 = gpu_lease.gpu_used()
            fin = r.get("finish_reason", "-")
            truncated = r.get("truncated") or fin == "length"
            add(label, "真跑一次", len(txt) > 0,
                "%d 字 / %.1fs / 峰值 %s MiB / finish=%s"
                % (len(txt), time.time() - t0, r.get("vram_peak"), fin), True)
            add(label, "输出未截断", not truncated,
                "finish=%s%s" % (fin, "（被 max_tokens 砍断，内容不完整）" if truncated else ""),
                True)
            add(label, "显存回落", g1 <= g0 + 200,
                "%d → %d MiB" % (g0, g1), True)
        except Exception as e:
            add(label, "真跑一次", False, repr(e), True)

    # L3：不再整页单任务硬跑；按 A19 分区跑，任一区截断即 BLOCKING。
    try:
        g0 = gpu_lease.gpu_used()
        t0 = time.time()
        plans = l3_tasks.plan(img, os.path.join(ROOT, "out", "foundation_check", "l3_tasks"))
        outs = l3_tasks.run(plans)      # 含长度升级重试（A26）
        fins = [o.get("finish_reason", "-") for o in outs]
        # 弃权区不算"截断"：退化（复读）区由 l3_tasks 标 abstain，read_l3 整区丢弃、
        # 不进契约，这是 A19/A24 定下的纪律（2026-12-03：top#2 复读 `e' e' e'…`
        # 被 is_degenerate 抓到，仍按 finish=length 计，会误报）。
        bad = [(p["zone"], f) for p, o, f in zip(plans, outs, fins)
               if not o.get("abstain")
               and (f == "length" or (f not in decode_lock.require_finish_reason()))]
        total = sum(len(o.get("text", "")) for o in outs)
        g1 = gpu_lease.gpu_used()
        add("L3 文档结构化", "真跑一次", total > 0,
            "%d 区 / %d 字 / %.1fs / finish=%s"
            % (len(plans), total, time.time() - t0, ",".join(fins)), True)
        add("L3 文档结构化", "分区输出未截断", not bad,
            "异常分区=%s" % (bad or "无"), True)
        add("L3 文档结构化", "显存回落", g1 <= g0 + 200,
            "%d → %d MiB" % (g0, g1), True)
    except Exception as e:
        add("L3 文档结构化", "真跑一次", False, repr(e), True)


def settings_root():
    import settings
    return settings._load()["samples_root"]


def report(as_json=False):
    ok = sum(1 for r in RESULTS if r["ok"])
    blocking_fail = [r for r in RESULTS if not r["ok"] and r["blocking"]]
    warn_fail = [r for r in RESULTS if not r["ok"] and not r["blocking"]]
    if as_json:
        print(json.dumps({"total": len(RESULTS), "passed": ok,
                          "blocking_fail": len(blocking_fail),
                          "warn_fail": len(warn_fail), "results": RESULTS},
                         ensure_ascii=False, indent=2))
    else:
        cur = None
        for r in RESULTS:
            if r["layer"] != cur:
                cur = r["layer"]
                print("\n[%s]" % cur)
            mark = "✅" if r["ok"] else ("❌" if r["blocking"] else "⚠ ")
            print("  %s %-42s %s" % (mark, r["item"], r["evidence"][:64]))
        print("\n" + "-" * 68)
        print("地基验收 %d/%d ｜ BLOCKING 失败 %d ｜ WARN 失败 %d"
              % (ok, len(RESULTS), len(blocking_fail), len(warn_fail)))
        if blocking_fail:
            print("\n❌ 地基不够，禁止进入业务链路：")
            for r in blocking_fail:
                print("   [%s] %s — %s" % (r["layer"], r["item"], r["evidence"]))
        elif warn_fail:
            print("\n⚠ 有非阻断项，业务链路可继续但需留意：")
            for r in warn_fail:
                print("   [%s] %s — %s" % (r["layer"], r["item"], r["evidence"]))
        else:
            print("\n✅ 地基齐备，可进入业务数据/逻辑链路。")
    return 1 if blocking_fail else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="只做静态地基检查（秒级，无 GPU）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    check_quick()
    if not a.quick:
        check_full()
    return report(a.json)


if __name__ == "__main__":
    sys.exit(main())
