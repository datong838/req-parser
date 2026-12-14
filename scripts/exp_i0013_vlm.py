# -*- coding: utf-8 -*-
"""exp_i0013_vlm.py — I0013 的 VLM 读图实验（用户 2026-12-14：「一定有解」）。

## 要回答的问题

qwen 对 I0013 读数 `38-∅5.8±0.2 0.6M ABM CM` —— 把 `▽3`（三角内 3）和 `8-` 粘成 `38-`，
且漏了 `⌖`（位置度符号）。到底是「VLM 看不全」，还是截图/提示词的问题？

## 实验矩阵

图变体：
  A_bbox20     单一 item bbox +20px（原）
  B_bbox90     单一 item bbox +90px
  C_ctx        上下文（item ∪ 邻居）+90px，含形位框
  D_ctx_hi     C 的 600dpi（2x）
  E_ctx_rot90  C 旋转 90°（竖排文字转横）
  F_tight      只裁 ▽3 8-∅5.8±0.2 文字列
  G_ctx_big    更大上下文（±300）

提示词：
  P0 照抄（原）: 「这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。」
  P1 开放描述 : 「这是机械图纸的一个局部。请说说图里有什么，包括图形符号（三角形/方框/带圈字母等）
                  和文字数字，并解释它们的含义。」
  P2 逐项      : 「这块图纸标注是什么意思？图中的符号、数字分别代表什么？」

引擎：qwen_l2b / hunyuan_l2

用法：
    python scripts/exp_i0013_vlm.py
输出：out/exp_i0013_vlm.json
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
SRC = os.path.join(DEMAND, "10 L97", "26111A00257-0102A.pdf")
OUT = os.path.join(ROOT, "out", "exp_i0013")
RES = os.path.join(ROOT, "out", "exp_i0013_vlm.json")

BBOX = [1129.0, 328.0, 1230.0, 585.0]           # I0013 的 paddle 字符框
CTX = [1039, 238, 1387, 709]                    # 本条∪邻居（含形位框）

PROMPTS = {
    "P0_照抄": "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。",
    "P1_开放描述": "这是机械图纸的一个局部。请说说图里有什么，包括图形符号"
                   "（三角形、方框、带圈字母等）和文字数字，并解释它们的含义。",
    "P2_逐项": "这块图纸标注是什么意思？图中的符号、数字分别代表什么？",
}


def make_images():
    import make_review_pack as V1
    from PIL import Image
    os.makedirs(OUT, exist_ok=True)
    jobs = []

    def add(tag, bbox, pad=0, dpi=300):
        p = os.path.join(OUT, tag + ".png")
        ok = V1.render(SRC, 1, bbox, p, pad_px=pad, dpi=dpi, page_size=(3507, 2480))
        if ok:
            jobs.append((tag, p))

    add("A_bbox20", BBOX, pad=20)
    add("B_bbox90", BBOX, pad=90)
    add("C_ctx", CTX, pad=0)
    add("D_ctx_hi", CTX, pad=0, dpi=600)
    add("G_ctx_big", CTX, pad=300)
    # E: 旋转 90
    p = os.path.join(OUT, "E_ctx_rot90.png")
    im = Image.open(os.path.join(OUT, "C_ctx.png"))
    im.rotate(90, expand=True).save(p)
    jobs.append(("E_ctx_rot90", p))
    # F: 只裁文字列（更窄）
    add("F_tight", [1120, 320, 1235, 600], pad=0, dpi=450)
    return jobs


def main():
    jobs = make_images()
    print("图变体 %d 张：" % len(jobs), [j[0] for j in jobs])

    import gpu_lease
    out = {}
    for eng in ("qwen_l2b", "hunyuan_l2"):
        reqs = []
        keys = []
        for tag, p in jobs:
            for pk, pt in PROMPTS.items():
                reqs.append({"image": p, "prompt": pt, "max_tokens": 220})
                keys.append((tag, pk))
        print("== %s: %d 次请求 ==" % (eng, len(reqs)))
        res = gpu_lease.run_batch(eng, reqs)
        out[eng] = {}
        for k, r in zip(keys, res):
            t = (r.get("text") or "").strip().replace("\n", " ")
            out[eng]["%s|%s" % k] = t
            print("  %-14s %-12s %s" % (k[0], k[1], t[:110]))

    json.dump(out, open(RES, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n→", RES)


if __name__ == "__main__":
    main()
