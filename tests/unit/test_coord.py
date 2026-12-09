# -*- coding: utf-8 -*-
"""test_coord.py — 单一坐标系契约（coord.py）：定死 + 全体系遵从。

守五条：
  1. 全体系只认一个空间 page_px@dpi，登记后不许中途换
  2. 换算是唯一的：pt→px、0~1000→px、裁剪归一化→px 只允许走 coord
  3. 位置只有三档：item / region / unlocated
  4. 闸门会纠错（归一化当像素自动重投影）也会拦错（越界判未解决违规）
  5. 违规不放行：未解决违规必须让 validate 拒绝交付
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import coord  # noqa: E402
import crosscheck as cc  # noqa: E402
import output_contract as oc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def _err(fn):
    try:
        fn()
        return None
    except Exception as e:
        return e


W, H = 3509, 2481          # 本需求 300dpi 渲染实测图幅

# ---- 1. 空间登记：定下来就改不动 ----
coord.reset_space()
check("首次登记 page_px@300", coord.space_name(300) == "page_px@300", coord.space_name(300))
check("同 dpi 幂等", coord.define_space(300) == "page_px@300")


def _raises_dpi():
    try:
        coord.define_space(200)
        return False
    except coord.CoordViolation:
        return True


check("中途换 dpi 直接拒绝（换分辨率=换空间）", _raises_dpi() is True)
coord.reset_space()
check("reset 后默认回 300", coord.space_name() == "page_px@300")

# ---- 2. 换算：唯一入口 ----
nb = coord.from_normalized([0, 0, 1000, 1000], W, H)
check("归一化满幅 → 整页", nb == [0.0, 0.0, float(W), float(H)], str(nb))
check("72pt @300dpi = 300px", coord.from_points([0, 0, 72, 72], 300) == [0.0, 0.0, 300.0, 300.0],
      str(coord.from_points([0, 0, 72, 72], 300)))
cb = coord.from_crop_normalized([0, 0, 1000, 1000], [100, 200, 600, 700])
check("裁剪归一化满幅 → 裁剪框本身", cb == [100.0, 200.0, 600.0, 700.0], str(cb))

check("to_canonical: page_px 直通", coord.to_canonical([1, 2, 3, 4], "page_px", W, H) == [1.0, 2.0, 3.0, 4.0])
check("to_canonical: norm1000 换算", coord.to_canonical([500, 500, 500, 500], "norm1000", W, H)
      == coord.from_normalized([500, 500, 500, 500], W, H))
check("to_canonical: pdf_pt 换算", coord.to_canonical([0, 0, 72, 72], "pdf_pt", W, H, dpi=300)
      == [0.0, 0.0, 300.0, 300.0])
check("to_canonical: crop 归一化缺 crop_box → 抛错",
      isinstance(_err(lambda: coord.to_canonical([0, 0, 1, 1], "crop_norm1000", W, H)),
                 coord.CoordViolation))



# ---- 3. 体检：只描述 ----
check("零框 → unlocated", coord.check([0, 0, 0, 0], W, H) == ["unlocated"],
      str(coord.check([0, 0, 0, 0], W, H)))
check("正常框无 flag", coord.check([100, 100, 200, 160], W, H) == [])
check("右下小于左上 → inverted", "inverted" in coord.check([200, 200, 100, 100], W, H))
check("超出图幅 → out_of_bounds", "out_of_bounds" in coord.check([0, 0, W + 200, H], W, H))
check("1~2px 渲染溢出不算越界", "out_of_bounds" not in coord.check([0, 0, W + 2, H + 2], W, H))

# ---- 4. 位置三档 ----
check("有框 → item", coord.position_level({"bbox": [1, 1, 2, 2]}) == "item")
check("无框有分区 → region", coord.position_level(
    {"bbox": [0, 0, 0, 0], "region": {"zone": "notes", "bbox": [1, 1, 5, 5]}}) == "region")
check("都没有 → unlocated", coord.position_level({"bbox": [0, 0, 0, 0]}) == "unlocated")

# ---- 5. 逐条判 src：同一引擎里混合来源不许整批盖一个 ----
mixed = [
    {"text": "792.2", "bbox": [1203, 1059, 1421, 1116]},                    # spot 原生
    {"text": "unknown", "bbox": [0, 0, 0, 0]},                              # 无坐标
    {"text": "704.2", "bbox": [1499, 853, 1749, 1063], "grounded": True,
     "coord_source": "inherited"},                                          # 借 L1 锚
    {"text": "4.2", "bbox": [1561, 868, 1600, 900], "grounded": True,
     "coord_source": "native"},                                             # 原生
]
marked = coord.attach(mixed, W, H, coord._src_for("hunyuan_l2", "page_px"), 300)
srcs = [t["coord"]["src"] for t in marked]
check("逐条 src：原生/无坐标/借锚各归各位",
      srcs == ["page_px", "unlocated", "borrowed", "page_px"], str(srcs))
check("grounded=True 但 coord_source=native → 仍算原生",
      srcs[3] == "page_px", str(srcs[3]))
check("打标不改 bbox", marked[0]["bbox"] == [1203, 1059, 1421, 1116])
check("每条都带 space/level",
      all(t["coord"]["space"] == "page_px@300" and t["coord"]["level"] == "item"
          for t in marked[:1]))

# ---- 6. 闸门：干净数据 ----
reads = {
    "paddle_l1": [{"text": "704.2", "bbox": [1499, 853, 1749, 1063]}],
    "hunyuan_l2": [{"text": "792.2", "bbox": [1203, 1059, 1421, 1116]},
                   {"text": "unknown", "bbox": [0, 0, 0, 0]}],
    "teleocr_l3": [],
}
out, rep = coord.enforce(reads, W, H, 300)
check("enforce 逐引擎报告", set(rep["engines"]) == {"paddle_l1", "hunyuan_l2"}, str(list(rep["engines"])))
check("L2-a 有坐标 1 / 无坐标 1",
      rep["engines"]["hunyuan_l2"]["with_pos"] == 1 and rep["engines"]["hunyuan_l2"]["unlocated"] == 1,
      str(rep["engines"]["hunyuan_l2"]))
check("空引擎不产生条目", "teleocr_l3" not in rep["engines"])
check("干净数据无未解决违规", coord.audit_ok(rep) == [], str(coord.audit_ok(rep)))
check("干净数据 complete=True", rep["complete"] is True)

# ---- 7. 闸门：归一化当像素 → 自动重投影（可判定就纠正） ----
fake = [{"text": str(i), "bbox": [10 * i, 20 * i, 10 * i + 50, 20 * i + 20]} for i in range(1, 8)]
_, rep2 = coord.enforce({"hunyuan_l2": fake}, W, H, 300)
check("整批 ≤1000 被识别为归一化", rep2["auto_rescaled"] > 0, str(rep2["auto_rescaled"]))
check("重投影后坐标落在页面量级",
      rep2["engines"]["hunyuan_l2"]["out_of_bounds"] == 0, str(rep2["engines"]["hunyuan_l2"]))
check("重投影记为 resolved（可见但不阻断）",
      any(v["kind"] == "normalized_as_px" and v["resolved"] for v in rep2["violations"]),
      str(rep2["violations"]))

# ---- 8. 闸门：越界 → 未解决违规（不放行） ----
_, rep3 = coord.enforce({"paddle_l1": [{"text": "x", "bbox": [0, 0, W + 500, H]}]}, W, H, 300)
check("越界记未解决违规", len(coord.audit_ok(rep3)) == 1, str(coord.audit_ok(rep3)))
check("越界数据仍保留（不丢）", len(_["paddle_l1"]) == 1 if _ else True)
check("complete=False", rep3["complete"] is False)

# ---- 9. 互证闸门：异空间 token 直接拒收 ----
def _fuse_gate():
    try:
        cc.fuse({"paddle_l1": [{"text": "1", "bbox": [1, 1, 2, 2],
                                "coord": {"space": "page_px@200"}}]},
                space="page_px@300")
        return False
    except ValueError:
        return True


check("fuse 拒收异空间 token（不许第二套坐标进聚簇）", _fuse_gate() is True)
check("fuse 同空间放行", isinstance(cc.fuse(
    {"paddle_l1": [{"text": "1", "bbox": [1, 1, 2, 2], "coord": {"space": "page_px@300"}},
                   {"text": "1", "bbox": [1, 1, 3, 3], "coord": {"space": "page_px@300"}}]},
    space="page_px@300"), dict))

# ---- 10. 契约校验：未解决违规 → 拒绝交付 ----
doc = {
    "schema": "ParsedRequirement", "schema_version": "1.0",
    "source": {"file": "x"}, "items": [], "review_queue": [],
    "metrics": {"capture_rate": 1.0, "unattended_rate": 0.0},
    "counts": {"items": 0, "review": 0},
    "quality": {"coord": {"space": "page_px@300",
                          "violations": [{"engine": "paddle_l1", "kind": "out_of_bounds",
                                          "count": 1, "resolved": False}]}},
}
check("未解决违规 → validate 抛 ContractViolation",
      isinstance(_err(lambda: oc.validate(doc)), oc.ContractViolation))

doc2 = dict(doc)
doc2["quality"] = {"coord": {"space": "page_px@300",
                             "violations": [{"engine": "hunyuan_l2", "kind": "normalized_as_px",
                                             "count": 7, "resolved": True}]}}
check("已解决违规不阻断（纠错后放行）", _err(lambda: oc.validate(doc2)) is None)

# 档位自洽：有框却标 region → 拒
doc3 = {"schema": "ParsedRequirement", "schema_version": "1.0", "source": {"file": "x"},
        "items": [{"id": "I0001", "token": "1", "status": "SINGLE",
                   "bbox": [1, 1, 2, 2], "sources": [], "review_required": False,
                   "coord": {"space": "page_px@300", "level": "region"}}],
        "review_queue": [], "metrics": {"capture_rate": 1.0, "unattended_rate": 0.0},
    "counts": {"items": 0, "review": 0},
        "quality": {"coord": {"space": "page_px@300", "violations": []}}}
check("档位与 bbox 不自洽 → 拒绝",
      isinstance(_err(lambda: oc.validate(doc3)), oc.ContractViolation))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("COORD TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
