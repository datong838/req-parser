# -*- coding: utf-8 -*-
"""run_parser.py — 一条命令出交付物（P5 出口）。

    python scripts/run_parser.py <pdf|png> [--page 1] [--outdir out/]

产出（默认写到 out/<文件名>/）：
    parsed_requirement.json   结构化结果（M8 契约，含公差/来源/坐标/说明）
    review.html               复核清单（自包含，裁剪图内嵌，可离线/可打印）
    metrics.json              双口径指标 + 质量信号（供看板/回归用）

设计纪律：
  - 失败必须**明确报错退出**（非 0），不许"生成了个空文件"算成功
  - 输出目录里不放模型权重（G6）
  - 全过程走 e2e_pipeline（内部已遵守 G7/G8）
"""
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import e2e_pipeline  # noqa: E402
import output_contract as oc  # noqa: E402
import render_review as rr  # noqa: E402
import layout_split as ls  # noqa: E402
from PIL import Image  # noqa: E402


def run(path, page=1, outdir=None, use_l3=True, merge_text=False):
    name = os.path.splitext(os.path.basename(path))[0]
    outdir = outdir or os.path.join(ROOT, "out", name)
    os.makedirs(outdir, exist_ok=True)

    r = e2e_pipeline.run(path, page=page, use_l3=use_l3, verbose=True,
                         merge_text=merge_text)

    # 语义区（供归组）：用最终渲染图的尺寸
    im = Image.open(r["png"])
    zones = ls.named_zones(im.width, im.height)

    import repair as _rp
    tagged = _rp.tag_seal_clusters(r["fused"]["items"])
    n_seal = sum(1 for i in tagged if i.get("noise_cluster") == "seal")
    if n_seal:
        print("\n[印章/杂字] %d 项已打标签（仅提示，仍可人工确认）" % n_seal)
    # 通道必须把 finish_reason 传进契约（方案 §7.5：任何通道不得绕过）
    _frs = r.get("finish_reasons") or {}
    if not _frs:
        raise oc.ParseIncomplete("e2e_pipeline 未上报 finish_reasons，拒绝产出契约")
    doc = oc.build(file=path, route=r["route"]["route"], items=tagged,
                   metrics=r["report"], page=page, zones=zones,
                   img_size=(im.width, im.height),
                   finish_reason=_frs.get("hunyuan_l2"),
                   quality=r.get("quality"), fingerprints={
                       "paddle_l1": {"engine": "paddle_l1", "model": "PP-OCRv6_medium"},
                       "hunyuan_l2": {"engine": "hunyuan_l2"},
                       "teleocr_l3": {"engine": "teleocr_l3"},
                   })
    oc.validate(doc)

    jp = oc.dump(doc, os.path.join(outdir, "parsed_requirement.json"))
    hp = rr.dump(doc, os.path.join(outdir, "review.html"))

    metrics = dict(r["report"])
    metrics["quality"] = r.get("quality")
    metrics["counts"] = doc["counts"]
    mp = os.path.join(outdir, "metrics.json")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)

    # G6：交付目录不含权重
    import guards
    guards.assert_no_weights(outdir)

    print("\n[交付] %s" % outdir)
    print("  parsed_requirement.json  %d 项" % doc["counts"]["items"])
    print("  review.html              待人工 %d 项" % doc["counts"]["review"])
    print("  metrics.json             无人值守 %.1f%%" % (metrics["unattended_rate"] * 100))
    return {"json": jp, "html": hp, "metrics": mp, "doc": doc}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    page = 1
    if "--page" in sys.argv:
        page = int(sys.argv[sys.argv.index("--page") + 1])
    outdir = None
    if "--outdir" in sys.argv:
        outdir = sys.argv[sys.argv.index("--outdir") + 1]
    r = run(args[0], page=page, outdir=outdir, use_l3="--no-l3" not in sys.argv,
            merge_text="--merge-text" in sys.argv)
    if not r["doc"]["counts"]["items"]:
        print("❌ 解析结果为空，按失败处理", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
