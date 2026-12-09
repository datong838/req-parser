# -*- coding: utf-8 -*-
"""test_merge_contracts.py — 多页合并：页码保留、id 重编、复核组跨页聚合。

用 oc.build 造两份最小契约，不加载模型。
"""
import contextlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import output_contract as oc  # noqa: E402
import field_projection as fp  # noqa: E402
import foundation_check as fc  # noqa: E402
import chain  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


@contextlib.contextmanager
def case_dir(name):
    """固定到工作区 out/dsh_tmp：本机 tempfile 清理会被沙箱 safe-delete 拦截。"""
    d = os.path.join(ROOT, "out", "dsh_tmp", "merge_contracts_cases", name)
    os.makedirs(d, exist_ok=True)
    yield d


def make(page, tokens):
    items = [{"token": t, "status": "SINGLE", "bbox": [0, 0, 10, 10], "page": page,
              "sources": ["pdf_text"], "review_required": True, "domain": d,
              "note": "单源待核"}          # 契约校验要求：需复核必须带 note
             for t, d in tokens]
    return oc.build(file="x.pdf", route="L0_TEXT", items=items,
                    metrics={"n_items": len(items), "capture_rate": 1.0,
                             "unattended_rate": 0.0, "review_count": len(items),
                             "review_count_total": len(items)},
                    page=page, img_size=(100, 100), finish_reason="stop",
                    quality={"page": page})


with case_dir("main") as td:
    d1 = make(1, [("±0.2", "tolerance"), ("48", "dimension")])
    d2 = make(2, [("±0.2", "tolerance"), ("M6", "symbol")])
    out = os.path.join(td, "merged.json")
    m = chain.merge_contracts([d1, d2], out, "x.pdf", [1, 2])

    check("合并后项数 = 各页之和", m["counts"]["items"] == 4, str(m["counts"]["items"]))
    check("id 全局唯一且重编",
          [i["id"] for i in m["items"]] == ["I0001", "I0002", "I0003", "I0004"],
          str([i["id"] for i in m["items"]]))
    check("页码保留", [i["page"] for i in m["items"]] == [1, 1, 2, 2],
          str([i["page"] for i in m["items"]]))
    check("复核组跨页聚合（±0.2 合成一组）",
          any(g["token"] == "±0.2" and g["count"] == 2 for g in m["review_groups"]),
          str([(g["token"], g["count"]) for g in m["review_groups"]]))
    check("跨页不合并不同页的同一值到 items（各自保留）",
          len([i for i in m["items"] if i["token"] == "±0.2"]) == 2)
    check("metrics 含双口径（validate 未拒）",
          "capture_rate" in m["metrics"] and "unattended_rate" in m["metrics"])
    check("quality 留逐页明细", len(m["quality"]["pages"]) == 2,
          str(len(m["quality"]["pages"])))
    check("source 记录页列表", m["source"]["pages"] == [1, 2], str(m["source"]["pages"]))
    check("落盘可读回", json.load(open(out, encoding="utf-8"))["counts"]["items"] == 4)

# ===== 表格结构透传（2026-12-03：OTSL 扁平化后行/列关系丢失）=====
with case_dir("tables") as td:
    d1 = make(1, [("17", "dimension")])
    d2 = make(2, [("16", "dimension")])
    d1["extra"] = {"tables": [{"zone": "bottom", "page": 1, "rows": [["序号", "项目"], ["17", "耐磨性"]],
                               "n_rows": 2, "n_cols": 2, "density": 1.0, "usable": True}]}
    d2["extra"] = {"tables": [{"zone": "title", "page": 2, "rows": [["A"]], "n_rows": 1,
                               "n_cols": 1, "density": 1.0, "usable": False}]}
    m = chain.merge_contracts([d1, d2], os.path.join(td, "m.json"), "x.pdf", [1, 2])
    tabs = (m.get("extra") or {}).get("tables") or []
    check("表格: 合并后各区都在", len(tabs) == 2, str(len(tabs)))
    check("表格: 行内容不丢", tabs[0]["rows"][1] == ["17", "耐磨性"], str(tabs[0]["rows"]))
    check("表格: 可用状态进计数",
          m["counts"]["table_zones"] == 2 and m["counts"]["table_usable"] == 1,
          str({k: m["counts"][k] for k in ("table_zones", "table_usable")}))

# ===== 跨页去重（2026-12-03：761 页脚/续页表头）=====
with case_dir("dedup") as td:
    d1 = make(1, [("技术文件中心", "text"), ("SCALE 2:1", "scale"), ("1", "dimension")])
    d2 = make(2, [("技术文件中心", "text"), ("SCALE 2:1", "scale"), ("1", "dimension")])
    m = chain.merge_contracts([d1, d2], os.path.join(td, "m.json"), "x.pdf", [1, 2])
    by_tok = {}
    for it in m["items"]:
        by_tok.setdefault(it["token"], []).append(it)
    check("跨页去重: 页脚同值标 repeat_of",
          by_tok["技术文件中心"][1].get("repeat_of") == by_tok["技术文件中心"][0]["id"],
          str(by_tok["技术文件中心"]))
    # 2026-12-09 拆双队列：text 域进 aux_queue，断言看两队列并集（零丢弃语义不变）
    _q_ids = {x["id"] for x in m["review_queue"]} | {x["id"] for x in (m.get("aux_queue") or [])}
    check("跨页去重: 重复项不再单独进复核",
          by_tok["技术文件中心"][1]["review_required"] is False
          and all(i["id"] in _q_ids
                  for i in [by_tok["技术文件中心"][0]]),
          str([x["id"] for x in m["review_queue"]]))
    check("跨页去重: 单字符不同页不并（1 仍是两处独立读数）",
          all("repeat_of" not in i for i in by_tok["1"]), str(by_tok["1"]))
    check("跨页去重: 计数进 counts 与 quality",
          m["counts"]["cross_page_repeats"] == 2
          and m["quality"]["cross_page"]["freed_review"] == 2,
          str(m["counts"].get("cross_page_repeats")))
    check("跨页去重: items 一条不少（不删项）", m["counts"]["items"] == 6,
          str(m["counts"]["items"]))


# ===== 版面证据透传（2026-12-03：A21，只作证据不增 items）=====
with case_dir("layout") as td:
    d1 = make(1, [("17", "dimension")])
    d2 = make(2, [("16", "dimension")])
    d1["extra"] = {"layout": [{"zone": "title", "page": 1, "label": "table",
                               "bbox": [10, 20, 30, 40]}]}
    d2["extra"] = {"layout": [{"zone": "top", "page": 2, "label": "text",
                               "bbox": [1, 2, 3, 4]}]}
    m = chain.merge_contracts([d1, d2], os.path.join(td, "m.json"), "x.pdf", [1, 2])
    lays = (m.get("extra") or {}).get("layout") or []
    check("版面: 合并后逐页区域都在", len(lays) == 2, str(len(lays)))
    check("版面: 只进 extra，不增 items",
          m["counts"]["items"] == 2 and m["counts"].get("layout_regions") == 2,
          str(m["counts"]))


def fields_block(found=None):
    """最小合法字段投影块：只落 found，其余进 missing（与 field_projection 同口径）。"""
    found = found or {"item_code": "X"}
    fields = {k: {"value": v, "status": "confirmed", "source": "kv",
                  "evidence": ["I0001"], "candidates": []}
              for k, v in found.items()}
    return {"fields": fields,
            "missing": [k for k in fp.KEY_ALIASES if k not in fields],
            "conflicts": [], "source_counts": {"confirmed": len(fields)}}


def range_table_block(zone="bottom"):
    return {"zones": [zone], "orientation": "rows",
            "entries": [{"range": "0~300", "lo": 0.0, "hi": 300.0,
                         "lo_open": False, "hi_open": False,
                         "tolerances": [{"raw": "±0.3", "sign": "±", "value": 0.3}]}],
            "n": 1, "hits": 1, "columns": ["A"]}


def gate_rows(doc):
    return {r["item"]: r for r in fc.audit_contract(doc, None, native_counts=True)}


# ===== 五块完整性：无表页合并不得丢块，也不得 KeyError（RP-02 收尾）=====
with case_dir("five_blocks_empty") as td:
    d1 = make(1, [("17", "dimension")])
    d2 = make(2, [("16", "dimension")])
    d1["extra"] = {"fields": fields_block({"item_code": "X"})}
    d2["extra"] = {"fields": fields_block({"item_code": "X"})}
    m = chain.merge_contracts([d1, d2], os.path.join(td, "m.json"), "x.pdf", [1, 2])
    ex = m.get("extra") or {}
    c = m.get("counts") or {}
    check("五块: 无表页合并后 extra.tables 显式为空", ex.get("tables") == [], ex.get("tables"))
    check("五块: 无表页合并后 range_tables/tol_conform 显式存在",
          ex.get("range_tables") == [] and isinstance(ex.get("tol_conform"), dict))
    check("五块: 字段块取首页并落计数",
          ex.get("fields", {}).get("fields", {}).get("item_code", {}).get("value") == "X"
          and c.get("fields_found") == 1 and c.get("fields_conflict") == 0,
          (ex.get("fields"), c.get("fields_found"), c.get("fields_conflict")))
    _rs = gate_rows(m)
    check("五块: 空表/空档位合并件六行全绿（新产物口径）",
          all(r["ok"] for r in _rs.values()),
          [(k, v["evidence"]) for k, v in _rs.items() if not v["ok"]])

# ===== 五块完整性：公差逐页汇总 + 可疑 id 重映射 =====
with case_dir("five_blocks_tol") as td:
    d1 = make(1, [("17", "dimension")])
    d2 = make(2, [("16", "dimension")])
    d1["extra"] = {"fields": fields_block({"item_code": "X"}),
                   "range_tables": [range_table_block()],
                   "tol_conform": {"checked": 1, "exact": 1, "tighter": 0,
                                   "suspect": 0, "out_of_range": 0, "asym": 0,
                                   "recorded": 0, "recorded_kinds": {},
                                   "table": ["bottom"], "suspects": [],
                                   "reason": ""}}
    d2["extra"] = {"fields": fields_block({"item_code": "X"}),
                   "range_tables": [range_table_block()],
                   "tol_conform": {"checked": 1, "exact": 0, "tighter": 0,
                                   "suspect": 1, "out_of_range": 0, "asym": 0,
                                   "recorded": 0, "recorded_kinds": {},
                                   "table": ["bottom"],
                                   "suspects": [{"id": "I0000", "token": "16",
                                                 "note": "比标准松"}]}}
    m = chain.merge_contracts([d1, d2], os.path.join(td, "m.json"), "x.pdf", [1, 2])
    tc = (m.get("extra") or {}).get("tol_conform") or {}
    check("五块: 公差 checked/分项跨页求和",
          tc.get("checked") == 2 and tc.get("exact") == 1 and tc.get("suspect") == 1,
          tc)
    check("五块: suspects 的 id 重映射到合并后 id（I0002）",
          [s.get("id") for s in tc.get("suspects") or []] == ["I0002"]
          and m["counts"].get("table_range") == 2,
          (tc.get("suspects"), m["counts"].get("table_range")))
    _rs = gate_rows(m)
    check("五块: 带公差合并件六行全绿（新产物口径）",
          all(r["ok"] for r in _rs.values()),
          [(k, v["evidence"]) for k, v in _rs.items() if not v["ok"]])


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("MERGE_CONTRACTS TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
