# -*- coding: utf-8 -*-
"""spike_projection — 缺口③的验证：能不能靠"视图切分 + 裁剪"捡回 1 条投影类真值。

方案 §10 缺口③原文：开 4 小时 spike 验证「zoom_verify + 双视图裁剪」能否捡回 1 条，
能则下迭代以独立模块 `infer_projection`（status 恒 inferred）试点，不能则进 DEBT 季度复议。

本脚本**不写模型、不做推理**，只回答一个前置问题：
判"主视图缺少 Ø20 圆"这件事，需要哪几个前提，现在有几个成立？

三个前提（少一个就做不成，缺哪个比"我觉得难"更值得记录）：
  P1 视图类型可判定——得知道哪张是主视图、哪张是剖视图
  P2 视图间投影对应——得知道这两个视图在几何上怎么对齐
  P3 "该视图本应出现该圆"的基线——得能说明"这里本来就该有"

实测（T03，真值 T03-2「Ø20圆在主视图上的表达是缺失的」）：
  P1 不成立：view_split 只给包围盒，type 一律 unknown，没有任何判据能把 V1..V4
     分成主视/剖视。没有 P1，P2 无从谈起（不知道该让哪两个视图对齐）。
  P2/P3 因此连带不成立。

结论：spike 不通过，缺口③维持划界。留档 out/spike_projection.json。

用法：python scripts/spike_projection.py [零件代号，默认 T03]
"""
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import feature_extract as fe  # noqa: E402

SRC = os.path.join(ROOT, "..", "工程实例", "工程图审核", "CAD图纸集_T01-T05.dxf")
OUT = os.path.join(ROOT, "out", "spike_projection.json")


def circles_of(entities):
    out = []
    for e in entities:
        if e.dxftype() != "CIRCLE":
            continue
        c = e.dxf.center
        out.append({"dia": round(e.dxf.radius * 2, 2), "x": round(c.x, 1),
                    "y": round(c.y, 1)})
    return out


def which_view(x, y, views, tol=5.0):
    for v in views:
        x0, y0, x1, y1 = v["bbox"]
        if x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol:
            return v["view_id"]
    return None


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else "T03"
    if not os.path.exists(SRC):
        print("样本不存在：%s" % SRC)
        return 1
    import ezdxf
    doc = ezdxf.readfile(SRC)
    msp = doc.modelspace()
    from frames import split_by_frames
    frames = split_by_frames(msp)
    pinfo = fe.split_parts(msp, frames)
    part = next((p for p in pinfo["parts"] if p["part_id"] == target), None)
    if not part:
        print("找不到零件 %s，现有：%s"
              % (target, [p["part_id"] for p in pinfo["parts"]]))
        return 1

    rows, type_unknown = [], True
    for fi in part["frames"]:
        f = frames[fi - 1]
        views = fe._views_for(f["entities"], f["origin"], f.get("box"))
        type_unknown &= all(v["type"] == "unknown" for v in views)
        cs = circles_of(f["entities"])
        for v in views:
            inside = [c for c in cs if which_view(c["x"], c["y"], [v])]
            rows.append({"frame": fi, "view_id": v["view_id"], "type": v["type"],
                         "bbox": v["bbox"], "circles": len(inside),
                         "dias": sorted(c["dia"] for c in inside)})

    # P1：视图类型是否可判定
    p1 = not type_unknown
    # P2/P3 这里**不装查过**：它们依赖 P1，P1 不成立时只能记"未验证"，
    # 记 False 等于宣称"我验证过它不成立"，那是另一种自欺。
    p2 = None
    p3 = None
    verdict = "PASS" if p1 else "FAIL"

    rep = {
        "spike": "projection_inference",
        "target": target,
        "frames": part["frames"],
        "views": rows,
        "premises": {
            "P1_view_type_known": p1,
            "P2_view_alignment": p2,
            "P3_expected_baseline": p3,
        },
        "verdict": verdict,
        "why": ("view_split 只输出包围盒，type 恒 unknown；判不出主视/剖视，"
                "后续两个前提无从建立。缺口③维持划界（deferred=projection_inference），"
                "要突破需先有视图类型判据（轴线/投影对齐），那是独立模块，不是裁剪能救的。"
                if verdict == "FAIL" else "三个前提均成立，可以试点独立模块 infer_projection"),
        "next": ("进 DEBT.md 季度复议；不做 zoom_verify 双视图裁剪——"
                 "裁剪放大解决的是『看不清』，这里的问题是『不知道看哪』"
                 if verdict == "FAIL" else "下迭代以独立模块试点，status 恒 inferred"),
    }

    print("spike: projection_inference / 目标 %s（图框 %s）" % (target, part["frames"]))
    print("%-10s %-9s %-28s %6s  %s" % ("视图", "type", "bbox", "圆数", "直径"))
    for r in rows:
        print("%-10s %-9s %-28s %6d  %s"
              % (r["view_id"], r["type"],
                 "[%.1f,%.1f,%.1f,%.1f]" % tuple(r["bbox"]), r["circles"],
                 ",".join("%g" % d for d in r["dias"][:6])))
    print("")
    for k, v in rep["premises"].items():
        print("  前提 %-24s %s" % (k, {True: "成立", False: "不成立",
                                        None: "未验证（依赖 P1）"}[v]))
    print("结论：%s —— %s" % (verdict, rep["why"]))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    print("留档：%s" % os.path.relpath(OUT, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
