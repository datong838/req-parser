# -*- coding: utf-8 -*-
"""分块放大 + 结构化（GBNF）实验：整图 1 次 vs 切块 N 次，比召回。

为什么做这个
------------
上一轮 C 组（结构化 + 文法）格式 100% 正确，但只提到 2 个孔；
而 B 组（无文法）的输出里出现过 φ62 / φ48 H10 / φ20 三个不同值。
说明：**模型不是"不会读"，是"整图太大、小字看不清"**。
这正是方案 §7.1/§7.2 说的"分歧不一定是模型不行，可能只是像素不够"。

切块策略
--------
网格 2×2，块间重叠 20%（防止标注正好被切口劈开）。
每块跑一次结构化推理，合并后按 (dia, code) 去重。

代价
----
4 次推理 vs 1 次 → 约 4 倍耗时。所以必须先证明召回真能涨，再谈接入。
"""

import argparse
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

PROMPT = ('这张图上有多处直径标注，形如 φ62、φ48 H10、φ62 f7、φ20。\n'
          '请**逐个列出全部**直径标注，不要只给示例、不要遗漏。\n'
          '只输出一个 JSON 对象，形如：\n'
          '{"holes":[{"dia":62,"code":"f7"},{"dia":48,"code":"H10"}]}\n'
          'dia 是数字（不带 φ）；code 是公差代号（没有就写 null）。\n'
          '不要输出解释文字，不要用 ``` 包裹。')


def tiles(img_path, n=2, overlap=0.2, outdir=None):
    from PIL import Image
    im = Image.open(img_path)
    W, H = im.size
    tw, th = W // n, H // n
    ox, oy = int(tw * overlap), int(th * overlap)
    paths = []
    os.makedirs(outdir, exist_ok=True)
    for r in range(n):
        for c in range(n):
            x0 = max(0, c * tw - ox)
            y0 = max(0, r * th - oy)
            x1 = min(W, (c + 1) * tw + ox)
            y1 = min(H, (r + 1) * th + oy)
            p = os.path.join(outdir, "tile_%d%d.png" % (r, c))
            im.crop((x0, y0, x1, y1)).save(p)
            paths.append(p)
    return paths


def parse_holes(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return [], "无 JSON"
    try:
        d = json.loads(m.group(0))
    except Exception as ex:                  # noqa: BLE001
        return [], "JSON 解析失败：%s" % str(ex)[:40]
    out = []
    for h in (d.get("holes") or []):
        if not isinstance(h, dict):
            continue
        dia = h.get("dia")
        code = h.get("code")
        if isinstance(dia, (int, float)):
            out.append((round(float(dia), 3), (code or "").strip() or None))
    return out, "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=os.path.join(
        ROOT, "tests", "artifacts", "T01ok_p01_300dpi.png"))
    ap.add_argument("--engine", default="hunyuan_l2")
    ap.add_argument("--n", type=int, default=2)
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "exp_block_struct.json"))
    args = ap.parse_args()

    import engines
    import gpu_lease

    gpath = os.path.join(ROOT, "schema", "holes.gbnf")
    grammar = open(gpath, encoding="utf-8").read()
    cfg = engines.get(args.engine)
    base = dict(cfg["decode"])
    cfg["decode"] = dict(base, grammar=grammar)

    rows = []
    try:
        # 1) 整图一次
        r = gpu_lease.run_lease(args.engine, args.image, prompt=PROMPT)
        hs, why = parse_holes(r["text"])
        rows.append({"scope": "整图", "n": len(hs), "holes": hs,
                     "chars": len(r["text"]), "why": why,
                     "usage": r.get("usage") or {}})
        print("整图：%d 个孔 %s" % (len(hs), hs), flush=True)

        # 2) 切块
        td = os.path.join(ROOT, "out", "_tiles_t01")
        ps = tiles(args.image, n=args.n, outdir=td)
        all_h, per = [], []
        for p in ps:
            rr = gpu_lease.run_lease(args.engine, p, prompt=PROMPT)
            hs2, why2 = parse_holes(rr["text"])
            per.append({"tile": os.path.basename(p), "n": len(hs2),
                        "holes": hs2, "why": why2})
            all_h.extend(hs2)
            print("  %s：%d 个 %s" % (os.path.basename(p), len(hs2), hs2), flush=True)

        merged, seen = [], set()
        for d, c in all_h:
            k = (d, c)
            if k in seen:
                continue
            seen.add(k)
            merged.append((d, c))
        rows.append({"scope": "切块合并", "n": len(merged), "holes": merged,
                     "per_tile": per})
        print("切块合并去重：%d 个孔 %s" % (len(merged), merged), flush=True)
    finally:
        cfg["decode"] = base

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"image": args.image, "engine": args.engine,
                   "grid": "%dx%d" % (args.n, args.n), "rows": rows},
                  f, ensure_ascii=False, indent=2)

    print("\n%-10s %6s  %s" % ("范围", "孔数", "内容"))
    print("-" * 60)
    for r in rows:
        print("%-10s %6d  %s" % (r["scope"], r["n"], r["holes"]))
    print("\n明细：%s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
