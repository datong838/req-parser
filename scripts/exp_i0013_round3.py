# -*- coding: utf-8 -*-
"""exp_i0013_round3.py — 第三轮：通用完整性 prompt（不预知⌖）+ hunyuan 专用 prompt。"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
import gpu_lease, vision_harness as VH

IMG = os.path.join(ROOT, "out", "exp_i0013", "D_ctx_hi.png")   # 600dpi
CARD = VH.kb_card()

# --- qwen: 通用完整性（不问「有没有位置度」，只说「有没有漏」「框格里每一格」）---
Q5 = (VH.READ_PROMPT + "\n最后自查完整性：图上还有没有你还没提到的图形符号、数字、字母？"
      "如有，补上；若框格/方框里还有内容，把每一格都写出来。明确说是否有遗漏。")
Q6 = ("这是一张机械图纸的局部。图里有没有**形位公差框**（分格的方框）？"
      "如果有，请从左到右逐格写：第1格是什么形状的符号、第2格是多少、后面几格是什么。"
      "没有就说没有。只写看到的，不要推测。")

# --- hunyuan: 专用 prompt（它不吃描述式；它是 OCR 型，逐行/照抄更合适）---
H1 = "提取图片中的文字，逐行输出"
H2 = "逐行输出图中全部文字和符号（每个符号/数字/字母各占一行）。"
H3 = "图中写了什么字和符号？照抄，一行写完。"
H4 = "按从上到下、从左到右的顺序，逐行输出图中所有文字、数字和符号。"

out = {}
# qwen 用 system=全量卡
qs = [{"image": IMG, "prompt": Q5, "max_tokens": 300, "system": CARD},
      {"image": IMG, "prompt": Q6, "max_tokens": 300, "system": CARD}]
rs = gpu_lease.run_batch("qwen_l2b", qs)
out["qwen"] = {"Q5_完整性": rs[0].get("text"), "Q6_形位框": rs[1].get("text")}
for k, v in out["qwen"].items():
    print("== qwen", k, "→", (v or "").replace("\n", " ")[:400])

hs = [{"image": IMG, "prompt": h, "max_tokens": 250} for h in (H1, H2, H3, H4)]
rs2 = gpu_lease.run_batch("hunyuan_l2", hs)
out["hunyuan"] = {}
for tag, r in zip(("H1_默认", "H2_逐行", "H3_照抄一行", "H4_顺序逐行"), rs2):
    t = (r.get("text") or "").replace("\n", " ").strip()
    out["hunyuan"][tag] = t
    print("== hunyuan", tag, "len=%d →"%len(t), t[:260])

json.dump(out, open(os.path.join(ROOT, "out", "exp_i0013_round3.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print("done")
