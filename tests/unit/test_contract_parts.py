# -*- coding: utf-8 -*-
"""契约 v1.1.0 的零件维度 lint（方案 §8 + 任务方向 16.3）。

为什么要有这一层
----------------
一份 DXF 有 9 个图框 / 5 个图样代号，原契约没有 parts，于是 8 个零件各有
"第 1 条"技术要求，全塞进一个平铺数组，读者分不清哪条属于哪个零件。
Schema 能管"part_id 是不是非空串"，管不了：
  - 这个 part_id 在 parts 里存不存在
  - 同一个图框是不是被两个零件同时认领
  - 某个零件是不是一条内容都没有（空零件 = 解析失败）
  - 同一零件内条款编号重复
这些只能靠代码，且必须是**报错**而不是警告。

另含缺口④（view.role=geometric 本版本禁用）与
"顶层材料 vs 零件材料两个口径并存"的拦截。
"""

import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import contract_v2 as cv  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def prov(ref="dxf:2F3"):
    return [{"channel": "dxf", "ref": ref, "activity": "normalize", "agent": "t"}]


def fs(value, status="confirmed"):
    return {"value": value, "status": status, "provenance": prov()}


def part(pid, frames, material="45"):
    return {"part_id": pid, "drawing_no": fs(pid), "name": fs("零件" + pid),
            "frames": frames, "bbox": [0, 0, 420, 297], "material": fs(material)}


def feat(fid, pid, bbox=None):
    return {"fid": fid, "part_id": pid, "kind": "hole",
            # 这条构造里没有 tolerance，所以 tol 叶子只能 unknown——
            # 新 lint 会抓"标了 tol=confirmed 但 tolerance 不存在"，抓得对
            "field_status": {"dia": "confirmed", "kind": "confirmed", "tol": "unknown"},
            "params": {"dia": 20.0},
            "anchor": {"view_id": "V1", "page": 1, "bbox": bbox or [0, 0, 10, 10]},
            "status": "unknown", "provenance": prov()}


def req(idx, pid, text=None, frame=None):
    return {"idx": idx, "part_id": pid, "frame": frame or 1,
            "text": text or ("条款%d" % idx),
            "judge": "human", "status": "confirmed", "provenance": prov()}


def make_two_parts():
    return {
        "schema_version": "1.1.0",
        "doc_id": "a1b2c3d4e5f60718-p1",
        "unit": "mm",
        "frame_policy": "WCS",
        "parts": [part("T01", [1]), part("T02", [2])],
        "deferred": ["projection_inference", "shape_semantics"],
        "features": [feat("F001", "T01"), feat("F002", "T02")],
        "material": fs("45"),
        "tech_reqs": [req(1, "T01"), req(1, "T02")],
        "views": [{"view_id": "V1", "type": "front", "page": 1,
                   "bbox": [0, 0, 420, 297], "role": "display_only"}],
        "provenance_meta": {"parser_version": "0.10.0", "cfg_hash": "x",
                            "ts": "2026-11-26T20:00:00+08:00"},
        "quality": {"blocked": False, "cgr": 0.995, "channels": ["dxf"],
                    "decode": {"parser_version": "0.10.0", "cfg_hash": "x",
                               "ts": "2026-11-26T20:00:00+08:00"}},
    }


def mut(fn):
    d = copy.deepcopy(make_two_parts())
    fn(d)
    return cv.validate(d)


def has(errs, needle):
    return any(needle in m for _, m in errs)


# ============ 1. 基线 ============
check("两零件契约合法: 零错误", cv.validate(make_two_parts()) == [],
      str(cv.validate(make_two_parts())[:3]))
check("两个零件各有 idx=1 → 合法（编号按零件内唯一，不重排）",
      cv.validate(make_two_parts()) == [])

# ============ 2. 结构层：零件字段必填 ============
check("缺 parts → 报错（v1.1.0 起必填）",
      bool(mut(lambda d: d.pop("parts"))))
check("缺 deferred → 报错（能力边界必须声明）",
      bool(mut(lambda d: d.pop("deferred"))))
check("deferred 含未定义的项（3d_reconstruction）→ 报错",
      bool(mut(lambda d: d.update({"deferred": ["3d_reconstruction"]}))))
check("feature 缺 part_id → 报错",
      bool(mut(lambda d: d["features"][0].pop("part_id"))))
check("tech_req 缺 part_id → 报错",
      bool(mut(lambda d: d["tech_reqs"][0].pop("part_id"))))
check("part_id 含空格 → 报错（标识符不许带空白，避免各自清洗出分歧）",
      bool(mut(lambda d: d["parts"][0].update({"part_id": "T 01"}))))
check("part 缺 frames → 报错",
      bool(mut(lambda d: d["parts"][0].pop("frames"))))
check("part.frames 为空数组 → 报错（minItems=1）",
      bool(mut(lambda d: d["parts"][0].update({"frames": []}))))

# ============ 3. 语义层：零件归属一致性 ============
check("feature.part_id 悬空（T99 不在 parts）→ 报错",
      has(mut(lambda d: d["features"][0].update({"part_id": "T99"})),
          "不存在的零件"))
check("tech_req.part_id 悬空 → 报错",
      has(mut(lambda d: d["tech_reqs"][0].update({"part_id": "T99"})),
          "不存在的零件"))
check("part_id 重复（两个 T01）→ 报错",
      has(mut(lambda d: d.update({"parts": [part("T01", [1]), part("T01", [2])]})),
          "part_id 重复"))
check("一个图框被两个零件占用 → 报错",
      has(mut(lambda d: d["parts"][1].update({"frames": [1]})),
          "已被 parts/0 占用"))
check("空零件（T02 既无 feature 又无条款）→ 报错",
      has(mut(lambda d: (d.update({"features": [feat("F001", "T01")]}),
                         d.update({"tech_reqs": [req(1, "T01")]}))),
          "空零件"))
check("同一零件内条款编号重复（两条 T01 的第 1 条）→ 报错",
      has(mut(lambda d: d["tech_reqs"].append(req(1, "T01"))),
          "条款编号 1 重复"))
check("同一零件多图框合并为一个 part（frames=[1,2]）→ 合法",
      cv.validate(dict(make_two_parts(),
                       parts=[part("T01", [1, 2])],
                       features=[feat("F001", "T01")],
                       tech_reqs=[req(1, "T01")])) == [])
check("同一零件的两张图各有『第 1 条』→ 合法（编号体系按图框独立）",
      cv.validate(dict(make_two_parts(),
                       parts=[part("T01", [1, 2])],
                       features=[feat("F001", "T01")],
                       tech_reqs=[req(1, "T01", frame=1),
                                  req(1, "T01", frame=2)])) == [])

# ============ 4. 缺口④：本版本 view.role 恒 display_only ============
check("view.role=geometric → 报错（待 holdout-v2 验证投影关系后开放）",
      has(mut(lambda d: d["views"][0].update({"role": "geometric"})),
          "role=geometric"))

# ============ 5. 材料口径一致性 ============
check("零件材料与顶层材料不一致 → 报错（不许两个口径并存）",
      has(mut(lambda d: d["parts"][0].update({"material": fs("HT200")})),
          "不一致"))
check("零件材料 conflict 而顶层 confirmed → 不报（conflict 已是诚实的降级）",
      not has(mut(lambda d: d["parts"][0].update(
          {"material": {"value": None, "status": "conflict", "provenance": prov()}})),
          "不一致"))

# ============ 6. 确定性 ============
_d = make_two_parts()
_d["features"][0]["part_id"] = "T99"
_d["parts"][1]["frames"] = [1]
check("多错误时按路径排序（确定性）", cv.validate(_d) == sorted(cv.validate(_d)))

print("CONTRACT_PARTS TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
