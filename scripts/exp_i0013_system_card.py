# -*- coding: utf-8 -*-
"""exp_i0013_system_card.py — 把知识卡放 system role（引擎级常驻），再读 I0013。"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
import gpu_lease, vision_harness as VH

IMG = os.path.join(ROOT, "out", "exp_i0013", "D_ctx_hi.png")  # 600dpi
CARD = VH.kb_card()
out = {}
for eng in ("qwen_l2b", "hunyuan_l2"):
    reqs = [
        {"image": IMG, "prompt": VH.READ_PROMPT, "max_tokens": 300, "system": CARD},
        {"image": IMG, "prompt": VH.READ_PROMPT, "max_tokens": 300},          # 对照：无卡
    ]
    rs = gpu_lease.run_batch(eng, reqs)
    out[eng] = {"with_system": (rs[0].get("text") or "").strip(),
                "no_system": (rs[1].get("text") or "").strip(),
                "finish": [rs[0].get("finish_reason"), rs[1].get("finish_reason")]}
    print("==", eng)
    print("  system+卡:", out[eng]["with_system"][:220].replace("\n", " "))
    print("  无卡    :", out[eng]["no_system"][:220].replace("\n", " "))
json.dump(out, open(os.path.join(ROOT, "out", "exp_i0013_system_card.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print("done")
