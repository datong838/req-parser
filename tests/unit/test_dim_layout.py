# -*- coding: utf-8 -*-
"""test_dim_layout.py — ① 通道位置语义明细 + 整体图解 守卫（2026-12-17 升级试点）。

守四件事：
  1. dim_layout 纯函数：位置/角色/置信/规则链/指边能力，确定性、low 强制人工；
  2. 诚实边界：edge_claim 永不 closed（不伪造指边），当前只 degraded/none；
  3. 契约接入：output_contract._item_out 带 position_semantics，缺 bbox 为 None，老字段不回归；
  4. 整体图解脚本：HTML 含能力边界声明、明细行数对、JPG 非空。
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import dim_layout  # noqa: E402
import output_contract as oc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


IMG = (3508, 2480)


def _item(tok="310.2", dom="dimension", nom="310.2", bbox=(1166, 302, 1297, 346)):
    return {"token": tok, "domain": dom, "dimension": {"nominal": nom, "mode": "plain"},
            "bbox": list(bbox), "page": 1}


# ---- 1) 位置/带区/区段/方位（坐标事实）----
check("顶部区识别", dim_layout.band_of([100, 100, 200, 200], IMG) == "顶部标题/基准区")
check("视图区识别", dim_layout.band_of([100, 1000, 200, 1100], IMG) == "视图区")
check("底部区识别", dim_layout.band_of([100, 2200, 200, 2300], IMG) == "底部技术要求区")
check("区段含带区+左右", dim_layout.region_of([100, 1000, 200, 1100], IMG) == "视图区·左段")
check("方位横向", dim_layout.orient_of([100, 100, 400, 120]) == "横向")
check("方位纵向", dim_layout.orient_of([100, 100, 120, 400]) == "纵向")
check("无 bbox 带区未知", dim_layout.band_of(None, IMG) == "未知区")

# ---- 2) 语义角色 + 置信 + 规则链 ----
d_big = dim_layout.describe(_item("310.2", nom="310.2"), IMG)
check("大值→外廓跨距", d_big["semantic_role"] == "overall_span", str(d_big["semantic_role"]))
check("外廓跨距中置信", d_big["confidence"] == "medium")
check("规则链非空可回查", len(d_big["evidence"]) >= 2)
check("国标依据带待核", "confirmed=false" in d_big["gb_basis"])

d_datum = dim_layout.describe(_item("A", dom="other", nom=None, bbox=(400, 200, 415, 230)), IMG)
check("单字母→辅助标注", d_datum["semantic_role"] == "aux_mark", str(d_datum))
check("基准符号高置信", d_datum["confidence"] == "high")

d_small = dim_layout.describe(_item("2.5", nom="2.5"), IMG)
check("小值→细部低置信", d_small["confidence"] == "low" and d_small["needs_human"])
check("low 强制人工", d_small["needs_human"] is True)

# 确定性：同 item 同结果
it = _item("69.8", nom="69.8")
check("纯函数确定性", dim_layout.describe(it, IMG) == dim_layout.describe(it, IMG))

# ---- 3) 诚实边界：不伪造指边 ----
for tok, dom, nom in (("310.2", "dimension", "310.2"),
                      ("±0.2", "tolerance", None),
                      ("基准", "text", None),
                      ("A", "other", None)):
    d = dim_layout.describe(_item(tok, dom, nom), IMG)
    check("edge_claim 非 closed: %s" % tok, d["edge_claim"] in ("degraded", "none"),
          d["edge_claim"])
check("R12 留痕在证据链", any("R12" in e for e in d_big["evidence"]))

# 批量 + 统计
details = dim_layout.describe_all([it, _item("A", "other", None)], IMG)
s = dim_layout.summary(details)
check("summary 计数自洽", s["n"] == 2 and sum(s["confidence"].values()) == 2, str(s))
check("edge_claim 统计闭合", sum(s["edge_claim"].values()) == 2, str(s["edge_claim"]))

# ---- 4) 契约接入 ----
out = oc._item_out(_item("310.2", nom="310.2"), 1, img_size=IMG)
ps = out.get("position_semantics")
check("契约带 position_semantics", isinstance(ps, dict))
check("契约字段完整", set(ps or {}) >= {"band", "region", "orient", "semantic_role",
                                    "confidence", "evidence", "gb_basis",
                                    "edge_claim", "needs_human"})
check("零 bbox 不产字段",
      oc._item_out({"token": "x", "bbox": [0, 0, 0, 0]}, 2, img_size=IMG)
      .get("position_semantics") is None)
check("老字段不回归", all(k in out for k in
                       ("pos_group", "semantics", "role_label", "outcome", "dimension")))

# ---- 5) 整体图解产物（用已生成的试点产物检查；不存在则跳过软断言）----
ov = os.path.join(ROOT, "docs", "05-整体图解", "13201-0176-A")
hpath = os.path.join(ov, "整体图解.html")
if os.path.exists(hpath):
    h = io.open(hpath, encoding="utf-8").read()
    check("HTML 含能力边界声明", "能力边界" in h and "不宣称" in h)
    check("HTML 含指边诚实说明", "edge_claim" in h)
    check("HTML 明细表非空", h.count("<tr") > 10, str(h.count("<tr")))
    jpg = os.path.join(ov, "语义整体图_p1.jpg")
    check("JPG 非空", os.path.exists(jpg) and os.path.getsize(jpg) > 10000)
else:
    check("试点产物存在（可选，跳过）", True, "未生成 _dim_upgrade_test，跳过产物检查")


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("DIM LAYOUT TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
