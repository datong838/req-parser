# -*- coding: utf-8 -*-
"""覆盖度自检 + 交付闸门（方案 §8.3 / §8.2 约束①）。

两条路径都要被真实执行过：
  - PASS  → 写得进 out/deliver/（否则闸门会把正确的东西也拦死，等于没说）
  - BLOCK → 一个字节都写不出去（否则"不许交付"只是一句注释）

本文件用**构造契约**验证闸门逻辑本身。真实图纸跑出来的结论见
`scripts/make_v2_sample.py` 的输出——那张图是 BLOCKED（21 条孔未接地、
T04 两版材料冲突），这是实情，不是测试数据能替代的。
"""

import copy
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import cov_check as cc  # noqa: E402
import deliver  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def prov():
    return [{"channel": "dxf", "ref": "dxf:dim@1F3", "activity": "normalize", "agent": "t"}]


def fs(value, status="confirmed"):
    return {"value": value, "status": status, "provenance": prov()}


def make_doc():
    return {
        "schema_version": "1.1.0",
        "doc_id": "deadbeefcafe0001-p1",
        "unit": "mm",
        "frame_policy": "WCS",
        "parts": [{"part_id": "T01", "drawing_no": fs("T01"), "name": fs("轴套"),
                   "frames": [1], "bbox": [0, 0, 420, 297], "material": fs("45")}],
        "deferred": ["projection_inference", "shape_semantics"],
        "features": [{
            "fid": "F001", "part_id": "T01", "kind": "hole",
            "field_status": {"dia": "confirmed", "kind": "confirmed", "tol": "confirmed"},
            "params": {"dia": 20.0},
            "tolerance": {"kind": "letter", "code": "H7", "up": None, "low": None,
                          "status": "confirmed", "provenance": prov()},
            "anchor": {"view_id": "V1", "page": 1, "bbox": [10, 20, 30, 40]},
            "status": "confirmed", "provenance": prov(),
        }],
        "material": fs("45"),
        "heat_treatment": [],
        "tech_reqs": [{"idx": 1, "part_id": "T01", "frame": 1, "text": "未注倒角C1.5。",
                       "judge": "human", "status": "confirmed", "provenance": prov(),
                       "bbox": [1, 2, 3, 4]}],
        "views": [{"view_id": "V1", "type": "front", "page": 1,
                   "bbox": [0, 0, 420, 297], "role": "display_only"}],
        "relations": [],
        "provenance_meta": {"parser_version": "0.10.0", "cfg_hash": "x",
                            "ts": "2026-11-26T20:00:00+08:00"},
        "quality": {"blocked": False, "cgr": 1.0, "cgr_delivered": 1.0,
                    "channels": ["dxf"],
                    "decode": {"parser_version": "0.10.0", "cfg_hash": "x",
                               "ts": "2026-11-26T20:00:00+08:00"}},
    }


def run(doc=None, all_features=None, probe=None):
    d = doc or make_doc()
    feats = all_features if all_features is not None else d["features"]
    return cc.build(d, all_features=feats, probe=probe or {})


# ============ 1. PASS 路径 ============
rep = run()
check("全 confirmed + probe 无该字段 → PASS", rep["verdict"] == "PASS", str(rep["blocking"]))
check("PASS 时 blocking 为空", rep["blocking"] == [])
check("probe=0 的行判 n/a（图上本来没有 ≠ 漏取）",
      [r["status"] for r in rep["rows"] if r["row"] == "几何公差框格与基准"] == ["n/a"])

# ============ 2. 全量 vs 裁剪 ============
_d = make_doc()
_unk = copy.deepcopy(_d["features"][0])
_unk["fid"] = "F002"
_unk["status"] = "unknown"
# 只改 status 不够：覆盖度按 field_status 判（dia/kind/tol 三叶子）
_unk["field_status"]["kind"] = "unknown"
_unk["reason"] = "无几何佐证"
rep_full = run(_d, all_features=_d["features"] + [_unk])
check("传全量（含 1 条 unknown）→ BLOCKED",
      rep_full["verdict"] == "BLOCKED", str(rep_full["verdict"]))
# 字段级：2 条 × 3 叶子 = 6，确认 5（只有第二条的 kind 是 unknown）
check("全量的 cgr=5/6≈0.8333（字段级，不是裁剪后的 1.0）",
      abs(rep_full["stats"]["cgr_full"] - 5 / 6.0) < 1e-3,
      str(rep_full["stats"]))
rep_cut = cc.build(_d, all_features=None, probe={})   # 只传交付内容（模拟"裁剪后自评"）
check("只传裁剪内容 → cgr=1.0，但 scope 标 delivered_only（看得见这是裁剪口径）",
      rep_cut["stats"]["cgr_full"] == 1.0 and rep_cut["stats"]["scope"] == "delivered_only",
      str(rep_cut["stats"]))
check("同一张图：全量 BLOCKED、裁剪 PASS —— 证明覆盖度必须看全量",
      rep_full["verdict"] == "BLOCKED" and rep_cut["verdict"] == "PASS")

# ============ 3. 各类 CS 违规 ============
_d = make_doc()
_d["parts"][0]["material"] = {"value": None, "status": "conflict",
                              "reason": "两版不一致", "provenance": prov()}
_d["material"] = {"value": None, "status": "conflict", "reason": "x", "provenance": prov()}
_r = run(_d)
check("零件材料 conflict → CS 材料行 fail",
      any(r["row"] == "材料牌号" and r["status"] == "fail" for r in _r["rows"]))
check("conflict 叶子 → 多源冲突项 fail（不许被 expected=0 吞成 n/a）",
      any(r["row"] == "多源冲突项" and r["status"] == "fail" for r in _r["rows"]))

_d = make_doc()
_d["tech_reqs"] = [_d["tech_reqs"][0],
                   {"idx": 3, "part_id": "T01", "frame": 1, "text": "第三条。",
                    "judge": "human", "status": "confirmed", "provenance": prov()}]
check("条款缺号（1、3 缺 2）→ CS 条款行 fail",
      any(r["row"] == "技术要求条款" and r["status"] == "fail"
          for r in run(_d)["rows"]))

check("probe 说图上有 2 处几何公差、契约 0 处 → CS fail",
      any(r["row"] == "几何公差框格与基准" and r["status"] == "fail"
          for r in run(probe={"gt_frames": 2})["rows"]))

_r = run(probe={"surface_marks": 3})
check("probe 说图上有 3 处 Ra、契约 0 处 → BS 缺口率 100% → BLOCKED",
      _r["verdict"] == "BLOCKED" and any("BS 缺口" in b for b in _r["blocking"]),
      str(_r["blocking"]))

_d = make_doc()
_d["tech_reqs"][0]["text"] = "调制处理后硬度为190~230HBW。"
_r = run(_d)
check("条款里有热处理要求但 heat_treatment 为空 → BS fail（图写「调制」，识别不纠正）",
      any(r["row"] == "热处理" and r["status"] == "fail" for r in _r["rows"]))

# ============ 4. 交付闸门：PASS 写得进 ============
tmp = tempfile.mkdtemp(prefix="deliver_ok_")
try:
    p = deliver.write_deliverable(make_doc(), run(), tmp)
    check("PASS → 交付目录里有 parsed_requirement.json", os.path.exists(p))
    check("PASS → 交付目录里有覆盖率旁挂 coverage.json",
          os.path.exists(os.path.join(os.path.dirname(p), "coverage.json")))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 5. 交付闸门：BLOCK 一个字节都写不出去 ============
tmp = tempfile.mkdtemp(prefix="deliver_block_")
try:
    blocked_rep = run(make_doc(), all_features=make_doc()["features"] + [_unk])
    raised = None
    try:
        deliver.write_deliverable(make_doc(), blocked_rep, tmp)
    except deliver.DeliveryRefused as e:
        raised = e
    check("BLOCKED → 抛 DeliveryRefused", raised is not None)
    check("BLOCKED → 交付目录里没有任何文件（不是写了再删）",
          os.listdir(tmp) == [], str(os.listdir(tmp)))
    check("拒绝理由可核对（≥1 条且含具体字段）",
          raised is not None and len(raised.reasons) >= 1
          and any("覆盖度" in r or "blocked" in r for r in raised.reasons))

    base = deliver.write_review(make_doc(), blocked_rep, [], tmp)
    check("BLOCKED → needs_review 里契约名叫 contract_draft.json",
          os.path.exists(os.path.join(base, "contract_draft.json")))
    check("BLOCKED → needs_review 里同时有 coverage.json",
          os.path.exists(os.path.join(base, "coverage.json")))
    with open(os.path.join(base, "needs_review.json"), encoding="utf-8") as f:
        payload = json.load(f)
    check("needs_review.json 带 coverage_verdict 与 blocking",
          payload["coverage_verdict"] == "BLOCKED" and payload["blocking"])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 6. 其它绕过路径都要被挡 ============
tmp = tempfile.mkdtemp(prefix="deliver_bypass_")
try:
    r1 = None
    try:
        deliver.write_deliverable(make_doc(), None, tmp)
    except deliver.DeliveryRefused as e:
        r1 = e
    check("没有覆盖度报告 → 拒绝（『没人判过』不许当它过了）",
          r1 is not None and any("覆盖度报告" in x for x in r1.reasons))

    d = make_doc()
    d["quality"]["blocked"] = True
    r2 = None
    try:
        deliver.write_deliverable(d, run(), tmp)
    except deliver.DeliveryRefused as e:
        r2 = e
    check("quality.blocked=true → 拒绝", r2 is not None
          and any("blocked" in x for x in r2.reasons))
    check("被挡的两次都没有留下文件", os.listdir(tmp) == [], str(os.listdir(tmp)))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

_d = make_doc()
_d["views"][0]["bbox"] = [0, 0, 1, 1]
_r = run(_d)
check("退化视图 bbox（[0,0,1,1]）→ AS 行 fail（假坐标必须可见）",
      any(r["row"] == "视图role与bbox" and r["status"] == "fail" for r in _r["rows"]))
# 退化视图本身是 AS 级（不设阈值），但它会让 anchor.bbox 落在 view 之外 →
# 连带触发 CS 级"anchor 自相矛盾"→ BLOCKED。这是对的：假坐标必须挡住交付。
check("退化视图连带 anchor 不自洽 → BLOCKED（AS 不设阈值，但 CS 会接住）",
      _r["verdict"] == "BLOCKED"
      and any("anchor" in b for b in _r["blocking"]), str(_r["blocking"]))

# ============ 6b. 判据收口：唯一一条 fail 判据 ============
# 方案 §8.3 原话：「任何一行 unknown+conflict>0 且等级为 CS 的，BLOCKED」。
# 原实现还有第二条 `found < expected`，它不把缺口计入 unknown，
# 于是报告里会出现"unknown=0 却 fail"。现在缺口统一补进 unknown。
_r = run()
fail_rows = [x for x in _r["rows"] if x["status"] == "fail"]
check("不变式：所有 fail 行都有 unknown+conflict>0（判据只有一条）",
      all((x["unknown"] or 0) + (x["conflict"] or 0) > 0 for x in fail_rows),
      str([(x["row"], x["unknown"], x["conflict"]) for x in fail_rows]))

_d = make_doc()
_d["tech_reqs"] = [{"idx": 1, "part_id": "T01", "frame": 1, "text": "a",
                    "judge": "human", "status": "confirmed", "provenance": prov()}]
# 让 anchor 行出现"缺口"：把 anchor.view_id 删掉（= 这一条没有位置锚）。
# 注意 R9 判的是"anchor 存在且自洽"，与 feature.status 无关——
# "几何未接地"由 R1（field_status.kind）体现，两件事不能混在一个行里数。
_d["features"][0]["anchor"]["view_id"] = None
_d["features"][0]["field_status"]["kind"] = "unknown"
_d["features"][0]["status"] = "unknown"
_d["features"][0]["reason"] = "无位置锚 + 类型未定"
_rr = run(_d)
row9 = next(x for x in _rr["rows"] if x["row"] == "anchor.bbox与view_id")
check("漏取计入 unknown：expected=1 / found=0 → unknown=1（不是 unknown=0 却 fail）",
      row9["expected"] == 1 and row9["found"] == 0 and row9["unknown"] == 1,
      str((row9["expected"], row9["found"], row9["unknown"])))
check("每行的 expected == found+unknown+conflict（三个数自洽）",
      all(x["expected"] == (x["found"] + (x["unknown"] or 0) + (x["conflict"] or 0))
          for x in _rr["rows"] if x["status"] != "n/a"),
      str([(x["row"], x["expected"], x["found"], x["unknown"], x["conflict"])
           for x in _rr["rows"]
           if x["status"] != "n/a"
           and x["expected"] != x["found"] + (x["unknown"] or 0) + (x["conflict"] or 0)]))

# BS 缺口率按条目算（方案口径），不按行数
_d = make_doc()
_d["tech_reqs"][0]["text"] = "调制处理后硬度为190~230HBW。"   # 期望来自条款，不是 heat_treatment
_d["heat_treatment"] = [{"value": "调制处理后硬度为190~230HBW。", "status": "confirmed",
                         "provenance": prov()}]
_bs = run(_d)
r7 = next(x for x in _bs["rows"] if x["row"] == "热处理")
check("BS 条目级：1/1 有值 → gap=0，pass",
      r7["status"] == "pass" and _bs["stats"]["bs_gap_n"] == 0
      and _bs["stats"]["bs_expected"] == 1, str(_bs["stats"]))

_d = make_doc()
_d["tech_reqs"][0]["text"] = "调制处理后硬度为190~230HBW。"
_d["heat_treatment"] = []
_bs2 = run(_d)
check("BS 条目级：1 条要求 0 条落实 → 100% > 2% → BLOCKED",
      _bs2["verdict"] == "BLOCKED" and _bs2["stats"]["bs_gap_n"] == 1
      and _bs2["stats"]["bs_expected"] == 1, str(_bs2["stats"]))

# ============ 7. 确定性 ============
check("同一输入两次报告逐字相同",
      json.dumps(run(), sort_keys=True, ensure_ascii=False)
      == json.dumps(run(), sort_keys=True, ensure_ascii=False))

print("COV_DELIVER TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
