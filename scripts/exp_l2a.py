# -*- coding: utf-8 -*-
"""exp_l2a.py — A30：L2-a（HunyuanOCR）弃权率过高的三种处置对照。

背景（2026-12-02 全量 10 件实测）：L2-a **8/10 弃权**——5 页复读退化、3 页 4096 被砍断。
双通道里长期有一路缺席，互证实际靠 L1 + L3 跑。

**容量是硬的**：ctx=10240，A3@300dpi 图像约 5221 token → 输出最多 4096，
抬到 5120 就被 `decode_lock` 拒（实测）。所以"抬上限"这条路根本不存在。

三组对照：
  A spot4096  现状：spotting prompt + 4096（基线）
  B ocr4096   换非 spotting 的 ocr prompt + 4096（少输出格式开销？）
  C zones     按语义区切块，逐区 spot + 2048（小图 → 输出预算相对更宽）

判据：`finish=stop` 且 `repetition_ratio ≥ 0.35`（非退化）= 可用。

用法：
  python scripts/exp_l2a.py --pages a.pdf b.pdf --out out/exp_l2a
"""
import argparse
import glob
import json
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import decode_lock  # noqa: E402
import engines  # noqa: E402
import gpu_lease  # noqa: E402
import l3_tasks  # noqa: E402
import pdf_channel  # noqa: E402
import vlm_parse  # noqa: E402


def _judge(r):
    txt = r["text"]
    deg = vlm_parse.is_degenerate(txt)
    return {"finish": r["finish_reason"], "chars": len(txt),
            "tokens": (r.get("usage") or {}).get("completion_tokens"),
            "deg": deg, "ratio": round(vlm_parse.repetition_ratio(txt), 3),
            "usable": (r["finish_reason"] == "stop") and not deg,
            "sec": r["elapsed_ocr"]}


def run_prompt(png, prompt, mt):
    r = gpu_lease.run_lease("hunyuan_l2", png, prompt=prompt, max_tokens=mt)
    return _judge(r)


def run_zones(png, out_dir, mt=2048):
    """按语义区切块逐区跑：图像变小，输出的相对预算变大，且退化区可单独弃权。"""
    from PIL import Image
    W, H = Image.open(png).size
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    for z in l3_tasks.semantic_zones(W, H):
        if z["name"] in l3_tasks.SKIP_ZONES:
            continue
        crop = os.path.join(out_dir, "z_%s.png" % z["name"])
        im = Image.open(png).crop(tuple(z["bbox"]))
        im.save(crop)
        r = gpu_lease.run_lease("hunyuan_l2", crop,
                                prompt=engines.get("hunyuan_l2")["spot_prompt"], max_tokens=mt)
        j = _judge(r)
        j["zone"] = z["name"]
        rows.append(j)
    usable = [r for r in rows if r["usable"]]
    return {"zones": rows, "usable_zones": len(usable), "total_zones": len(rows),
            "chars": sum(r["chars"] for r in usable),
            "usable": bool(usable),
            "sec": round(sum(r["sec"] for r in rows), 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", nargs="+", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "exp_l2a"))
    ap.add_argument("--page-no", type=int, default=1)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    cfg = engines.get("hunyuan_l2")
    results = []
    for p in a.pages:
        png = pdf_channel.render_pages(p, dpi=300, outdir=os.path.join(a.out, "_pages"),
                                       pages=[a.page_no])[0]["png"]
        name = os.path.basename(p)
        row = {"file": name, "modes": {}}
        print("[页] %s" % name, flush=True)
        for tag, prompt, mt in (("A_spot4096", cfg["spot_prompt"], 4096),
                                ("B_ocr4096", cfg["prompt"], 4096)):
            try:
                row["modes"][tag] = run_prompt(png, prompt, mt)
            except Exception as e:                       # noqa: BLE001
                row["modes"][tag] = {"error": repr(e)}
            m = row["modes"][tag]
            print("   %-10s finish=%-6s chars=%-5s deg=%-5s usable=%s %ss"
                  % (tag, m.get("finish"), m.get("chars"), m.get("deg"),
                     m.get("usable"), m.get("sec")), flush=True)
        try:
            z = run_zones(png, os.path.join(a.out, "zones", os.path.splitext(name)[0]))
            row["modes"]["C_zones"] = z
            print("   %-10s 可用区 %d/%d chars=%s usable=%s %ss"
                  % ("C_zones", z["usable_zones"], z["total_zones"], z["chars"],
                     z["usable"], z["sec"]), flush=True)
        except Exception as e:                           # noqa: BLE001
            row["modes"]["C_zones"] = {"error": repr(e)}
        results.append(row)

    with open(os.path.join(a.out, "exp_l2a.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    print("\n[汇总] 可用页数 / 总页数")
    for tag in ("A_spot4096", "B_ocr4096", "C_zones"):
        n = sum(1 for r in results if (r["modes"].get(tag) or {}).get("usable"))
        print("  %-10s %d/%d" % (tag, n, len(results)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
