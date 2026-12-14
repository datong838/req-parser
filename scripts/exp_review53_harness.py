# -*- coding: utf-8 -*-
"""exp_review53_harness.py — 把「识图 harness」跑到剩余 53 条 NEEDS_HUMAN 上。

每一步都是 I0013 上验证过的那套：
  1. 图：600dpi 语义单元图（unit bbox + pad 30），容量不够自动降 300dpi
  2. qwen_l2b：描述式 prompt + system=全量知识卡(3009 字) → read
  3. read_checks.check_reading → fails → build_rethink_prompt → 再读（1 轮）
  4. hunyuan_l2：OCR 式 prompt（read_prompt_for('hunyuan_l2')）→ 第二家读数

输出 out/exp_review53_harness.json；stdout 打汇总。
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
OUT = os.path.join(ROOT, "out", "harness53")
RES = os.path.join(ROOT, "out", "exp_review53_harness.json")


def main():
    os.makedirs(OUT, exist_ok=True)
    v = json.load(open(VERDICT, encoding="utf-8"))
    rows = [r for r in v["rows"] if r["verdict"] == "NEEDS_HUMAN"]
    print("NEEDS_HUMAN:", len(rows))

    # 契约索引 by ctr basename
    ctr_map = {}
    for cp in glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json")):
        ctr_map[os.path.basename(os.path.dirname(cp))] = cp

    jobs = []
    for r in rows:
        cp = ctr_map.get(r["ctr"])
        if not cp:
            print("  no contract for", r["ctr"], r["id"])
            continue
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
        units = SU.build_units(items)
        unit = next((u for u in units if any(m.get("id") == r["id"] for m in u["members"])), None)
        ub = (unit or {}).get("bbox") or it.get("bbox") or [0, 0, 0, 0]
        page = it.get("page") or 1
        png = os.path.join(OUT, "%s_%s.png" % (r["ctr"].replace(" ", "_")[:28], r["id"]))
        # 600dpi，装不下就 300dpi
        ok = False
        for dpi in (600, 300):
            if V1.render(src, page, ub, png, pad_px=30, dpi=dpi, page_size=psize):
                try:
                    import decode_lock
                    decode_lock.assert_capacity_by_path(png, 300)
                    ok = True
                    break
                except Exception:
                    continue
        if not ok:
            print("  render/capacity fail", r["id"])
            continue
        jobs.append({"req": r["req"], "ctr": r["ctr"], "id": r["id"], "png": png,
                     "scan_cd": r.get("why"), "prev_read": r.get("best_read")})
    print("渲染完成 %d 张" % len(jobs))

    import gpu_lease
    card = VH.kb_card()

    # ---- 1) qwen_l2b 描述式 + 知识卡 ----
    reqs = [{"image": j["png"], "prompt": VH.read_prompt_for("qwen_l2b"),
             "max_tokens": 320, "system": card} for j in jobs]
    rs = gpu_lease.run_batch("qwen_l2b", reqs)
    for j, r in zip(jobs, rs):
        j["qwen_read"] = (r.get("text") or "").strip()
        j["qwen_fails"] = RC.check_reading(j["qwen_read"])

    # ---- 2) 有 fail 的 → 重看一轮 ----
    need = [j for j in jobs if j["qwen_fails"]]
    print("qwen 首读 fail 的：", len(need))
    if need:
        reqs2 = [{"image": j["png"],
                  "prompt": VH.build_rethink_prompt(j["qwen_read"], j["qwen_fails"]),
                  "max_tokens": 320, "system": card} for j in need]
        rs2 = gpu_lease.run_batch("qwen_l2b", reqs2)
        for j, r in zip(need, rs2):
            j["qwen_rethink"] = (r.get("text") or "").strip()
            j["qwen_fails2"] = RC.check_reading(j["qwen_rethink"])

    # ---- 3) hunyuan OCR 式（第二家）----
    reqs3 = [{"image": j["png"], "prompt": VH.read_prompt_for("hunyuan_l2"),
              "max_tokens": 220} for j in jobs]
    rs3 = gpu_lease.run_batch("hunyuan_l2", reqs3)
    for j, r in zip(jobs, rs3):
        j["hunyuan_read"] = (r.get("text") or "").strip()

    # ---- 汇总 ----
    from collections import Counter
    c = Counter()
    for j in jobs:
        if not j["qwen_fails"]:
            c["qwen_首读无红"] += 1
        elif j.get("qwen_fails2") == []:
            c["qwen_重看后无红"] += 1
        else:
            c["qwen_仍红"] += 1
        c["hunyuan_有读数"] += 1 if (j.get("hunyuan_read") or "").strip() else 0

    json.dump({"n": len(jobs), "stat": dict(c), "rows": jobs},
              open(RES, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("汇总:", dict(c))
    for j in jobs[:12]:
        print("  %-7s %-5s | qwen: %s" % (j["id"], j["req"][:5], (j["qwen_read"] or "")[:70].replace("\n", " ")))
    print("→", RES)


if __name__ == "__main__":
    main()
