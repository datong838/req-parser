# -*- coding: utf-8 -*-
"""完整性守卫（report_check 的通用化 + 转主线，2026-11-26）。

清点结论先写在这里，免得下次重新推一遍：

| 模块 | 判据来源 | 开发集真值 | 结论 |
|---|---|---|---|
| `selfcheck`（图内自洽） | HATCH 角度一致 | **T03-1 独占检出**（check 明写"图内自洽（单版可检）"） | 保留（audit） |
| `report_check`（报告自检） | 行字段 / 统计对账 / 写盘复核 | 不产 findings，对真值零贡献 | **转 mainline**：判据与图纸无关，已被 deliver 用作写盘前守卫 |

转分类的依据不是"占比不够"，是它真的进了链路：`deliver.write_deliverable`
现在会调 `check_contract`，契约缺字段就拒绝写盘。
"""

import copy
import io
import os
import shutil
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import deliver  # noqa: E402
import feature_extract as fe  # noqa: E402
import report_check as rc  # noqa: E402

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


def make_doc():
    return {
        "schema_version": "1.1.0", "doc_id": "abc123def4567890-p1",
        "unit": "mm", "frame_policy": "WCS",
        "parts": [{"part_id": "T01", "drawing_no": {"value": "T01", "status": "confirmed",
                                                    "provenance": prov()},
                   "name": {"value": "件", "status": "confirmed", "provenance": prov()},
                   "frames": [1], "bbox": [0, 0, 420, 297],
                   "material": {"value": "45", "status": "confirmed", "provenance": prov()}}],
        "features": [{"fid": "F001", "part_id": "T01", "kind": "hole",
                      "field_status": {"dia": "confirmed", "kind": "confirmed",
                                       "tol": "unknown"},
                      "params": {"dia": 20.0},
                      "anchor": {"view_id": "V1", "page": 1, "bbox": [0, 0, 10, 10]},
                      "status": "unknown", "provenance": prov()}],
        "material": {"value": "45", "status": "confirmed", "provenance": prov()},
        "heat_treatment": [],
        "tech_reqs": [{"idx": 1, "part_id": "T01", "frame": 1, "text": "未注倒角C1。",
                       "judge": "human", "status": "confirmed", "provenance": prov(),
                       "bbox": [1, 2, 3, 4]}],
        "views": [{"view_id": "V1", "type": "front", "page": 1,
                   "bbox": [0, 0, 420, 297], "role": "display_only"}],
        "deferred": ["projection_inference", "shape_semantics"],
        "relations": [],
        "provenance_meta": {"parser_version": "0.10.0", "cfg_hash": "x",
                            "ts": "2026-11-26T19:00:00+08:00"},
        "quality": {"blocked": False, "cgr": 1.0, "channels": ["dxf"],
                    "decode": {"parser_version": "0.10.0", "cfg_hash": "x",
                               "ts": "2026-11-26T19:00:00+08:00"}},
    }


# ============ 1. 通用行完整性 ============
rows = [{"fid": "F001", "part_id": "T01", "kind": "hole"},
        {"fid": "F002", "part_id": "", "kind": None}]
p = rc.check_rows(rows, [("fid", "特征号"), ("part_id", "所属零件"), ("kind", "类型")],
                  "features")
check("check_rows 抓空字符串与 None（行 0 完整，行 1 缺两项 → 恰好 2 条）",
      len(p) == 2 and any("features[1] 缺 所属零件" in x for x in p)
      and any("features[1] 缺 类型" in x for x in p), str(p))
p = rc.check_rows([{"frames": []}], [("frames", "图框列表")], "parts")
check("check_rows 把空列表也算缺（空 list 等于没有）",
      any("空列表" in x for x in p), str(p))
check("check_rows 顺序确定（同一输入两次相同）",
      rc.check_rows(rows, [("fid", "a"), ("part_id", "b")]) ==
      rc.check_rows(rows, [("fid", "a"), ("part_id", "b")]))

# ============ 2. 统计对账 ============
p = rc.check_totals({"total": 3, "high": 2}, {"total": 3, "high": 3}, "counts")
check("check_totals 抓两边不一致", any("high 声明 2 ≠ 明细 3" in x for x in p), str(p))
p = rc.check_totals({"total": 1}, {"total": 1, "diff": 2}, "counts")
check("check_totals 抓明细有而清单没写（D② 的另一面）",
      any("缺 diff" in x for x in p), str(p))
check("check_totals 一致时零问题",
      rc.check_totals({"total": 1}, {"total": 1}) == [])

# ============ 3. 契约完整性 ============
d = make_doc()
check("真实形状的契约：零问题", rc.check_contract(d) == [], str(rc.check_contract(d)))

bad = copy.deepcopy(d)
bad["features"][0].pop("part_id")
check("缺 part_id → 报错（Schema 之外的第二道）",
      any("part_id" in x for x in rc.check_contract(bad)), str(rc.check_contract(bad)))

bad = copy.deepcopy(d)
bad["tech_reqs"][0]["text"] = "  "
check("条款文本全空白 → 报错（不是『看起来有值』）",
      any("tech_reqs[0]" in x for x in rc.check_contract(bad)), str(rc.check_contract(bad)))

bad = copy.deepcopy(d)
bad["parts"][0]["frames"] = []
check("零件 frames 空列表 → 报错", rc.check_contract(bad) != [])

# ============ 4. deliver 会因完整性拒绝 ============
tmp = tempfile.mkdtemp(prefix="guard_")
try:
    blocked = copy.deepcopy(d)
    blocked["features"][0].pop("part_id")
    reasons = deliver.check_deliverable(blocked, {"verdict": "PASS", "blocking": []})
    check("deliver：契约缺字段 → 拒绝（理由是『契约完整性』）",
          any("契约完整性" in r for r in reasons), str(reasons[:2]))

    ok = deliver.write_deliverable(d, {"verdict": "PASS", "blocking": []}, tmp)
    check("deliver：完整契约 + PASS 覆盖度 → 正常写出", os.path.exists(ok))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 5. 分类落位 ============
import json  # noqa: E402
conf = json.load(io.open(os.path.join(ROOT, "config", "lineage.json"), encoding="utf-8"))
check("report_check 归 mainline（因为它进了交付链路，不是因为它行数多）",
      "report_check" in conf["mainline"] and "report_check" not in conf["audit"])
check("selfcheck 仍在 audit（它有 T03-1 的真值证据，不能归档）",
      "selfcheck" in conf["audit"])

print("REPORT_GUARD TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
