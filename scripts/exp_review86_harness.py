# -*- coding: utf-8 -*-
"""exp_review86_harness.py — 86 条待人工「全新执行一轮」（2026-12-15）。

86 = close_review_86.json 的全部 verdict（53 NEEDS_HUMAN + 13 SEQ_INDEX + 15 CONFIRMED + 3 GEOM + 2 NOISE）

每条跑：
  A. qwen 描述式（600dpi 单元图 + system=全量知识卡）
  B. 竖排（h/w>1.6）→ 旋 90° + 中性照读（不提三角）
  C. hunyuan OCR 式
  D. check_reading 断言 + surface_grade_verdict 判据

输出 out/exp_review86_harness.json
"""
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import make_review_pack as V1        # noqa: E402
import semantic_unit as SU           # noqa: E402
import vision_harness as VH          # noqa: E402
import read_checks as RC             # noqa: E402

DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
VERDICT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "close_review_86.json")
OUT = os.path.join(ROOT, "out", "harness86")
RES = os.path.join(ROOT, "out", "exp_review86_harness.json")
NEUTRAL = "这是一个机械图纸标注（已转横排）。从左到右把所有内容照实读出来，一行写完。"


def main():
    os.makedirs(OUT, exist_ok=True)
    rows = json.load(open(VERDICT, encoding="utf-8"))["rows"]
    print("rows:", len(rows))

    ctr_map = {}
    for cp in glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json")):
        ctr_map[os.path.basename(os.path.dirname(cp))] = cp

    jobs = []
    for r in rows:
        cp = ctr_map.get(r["ctr"])
        if not cp:
            print("  no contract:", r["req"], r["id"]); continue
        d = json.load(open(cp, encoding="utf-8"))
        items = d.get("items") or []
        it = next((x for x in items if x.get("id") == r["id"]), None)
        if not it:
            continue
        ctr_dir = os.path.dirname(cp)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr_dir)))
        src = V1.find_source(req, ctr_dir)
        c0 = items[0].get("coord") or {}
        psize = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))
        us = SU.build_units(items)
        u = next((x for x in us if any(m.get("id") == r["id"] for m in x["members"])), None)
        ub = (u or {}).get("bbox") or it.get("bbox") or [0, 0, 0, 0]
        page = it.get("page") or 1
        png = os.path.join(OUT, "%s_%s.png" % (r["ctr"].replace(" ", "_")[:28], r["id"]))
        ok = False
        for dpi in (600, 300):
            if V1.render(src, page, ub, png, pad_px=30, dpi=dpi, page_size=psize):
                try:
                    import decode_lock
                    decode_lock.assert_capacity_by_path(png, 320)
                    ok = True; break
                except Exception:
                    continue
        if not ok:
            print("  render fail", r["id"]); continue
        from PIL import Image
        w, h = Image.open(png).size
        jobs.append({"req": r["req"], "ctr": r["ctr"], "id": r["id"], "png": png,
                     "verdict": r["verdict"], "token": r.get("token"),
                     "why": r.get("why"), "prev_read": r.get("best_read"),
                     "w": w, "h": h, "vertical": h > w * 1.6})
    print("渲染完成", len(jobs))

    import gpu_lease
    card = VH.kb_card()

    # A. qwen 描述式 + 全量卡
    reqs = [{"image": j["png"], "prompt": VH.read_prompt_for("qwen_l2b"),
             "max_tokens": 320, "system": card} for j in jobs]
    rs = gpu_lease.run_batch("qwen_l2b", reqs)
    for j, r in zip(jobs, rs):
        j["qwen_read"] = (r.get("text") or "").strip()
        j["qwen_fails"] = [f["test"] for f in RC.check_reading(j["qwen_read"])]

    # B. 竖排 → 旋 90 + 中性照读
    vert = [j for j in jobs if j["vertical"]]
    print("竖排单元:", len(vert))
    if vert:
        for j in vert:
            j["rot_png"] = os.path.join(OUT, j["id"] + "_rot.png")
            VH.rotate_image_90(j["png"], j["rot_png"])
        rq = [{"image": j["rot_png"], "prompt": NEUTRAL, "max_tokens": 160} for j in vert]
        rr = gpu_lease.run_batch("qwen_l2b", rq)
        for j, r in zip(vert, rr):
            j["rot_read"] = (r.get("text") or "").strip()

    # C. hunyuan OCR 式
    reqs3 = [{"image": j["png"], "prompt": VH.read_prompt_for("hunyuan_l2"),
              "max_tokens": 220} for j in jobs]
    rs3 = gpu_lease.run_batch("hunyuan_l2", reqs3)
    for j, r in zip(jobs, rs3):
        j["hunyuan_read"] = (r.get("text") or "").strip()

    # D. 判据
    for j in jobs:
        j["grade_verdict"] = RC.surface_grade_verdict(
            (j.get("rot_read") or j.get("qwen_read") or ""),
            [j.get("hunyuan_read") or ""])

    from collections import Counter
    c = Counter(j["verdict"] for j in jobs)
    json.dump({"n": len(jobs), "by_verdict": dict(c), "rows": jobs},
              open(RES, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("by_verdict:", dict(c))
    print("→", RES)


if __name__ == "__main__":
    main()
