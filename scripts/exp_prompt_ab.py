# -*- coding: utf-8 -*-
"""A/B 对照：OCR prompt vs 结构化 prompt（同图、同模型、同解码参数）。

为什么先做实验再改
------------------
把 L2 的 prompt 从"逐行输出文字"改成"输出 JSON 特征"，是范式级改动，
识别率可能掉。**先拿数据说话**，而不是改完再说"应该没问题"。

判据（可量化，不凭感觉）
------------------------
1. `phi_hits`：输出里能被解析出的 φ 值个数（与 DXF 侧已知数量比）
2. `json_ok`：结构化 prompt 的输出能否 `json.loads`
3. `dirty`：是否出现标签（<fcel>/<lcel>）、寒暄、重复循环
4. `chars` / `finish_reason`：输出规模与是否截断

用法
----
    python scripts/exp_prompt_ab.py [--image ...] [--engine hunyuan_l2]
"""

import argparse
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

PROMPT_A = "提取图片中的文字，逐行输出"
PROMPT_B = ('这张图上有多处直径标注，形如 φ62、φ48 H10、φ62 f7、φ20。\n'
            '请**逐个列出全部**直径标注，不要只给示例、不要遗漏。\n'
            '只输出一个 JSON 对象，形如：\n'
            '{"holes":[{"dia":62,"code":"f7"},{"dia":48,"code":"H10"}]}\n'
            'dia 是数字（不带 φ）；code 是公差代号（没有就写 null）。\n'
            '不要输出解释文字，不要用 ``` 包裹。')

PHI = re.compile(r"[φΦØø]\s*([0-9]+(?:\.[0-9]+)?)")
CODE = re.compile(r"\b([A-Za-z]{1,2}[0-9]{1,2})\b")
DIRTY_TAGS = ("<fcel>", "<lcel>", "<nl>", "以下", "希望", "好的", "**")


def analyze(text, label):
    phis = [float(x) for x in PHI.findall(text or "")]
    dirty = [t for t in DIRTY_TAGS if t in (text or "")]
    # 尝试从文本里抠 JSON（模型可能加代码块）
    m = re.search(r"\{.*\}", text or "", re.S)
    js, js_err = None, None
    if m:
        try:
            js = json.loads(m.group(0))
        except Exception as ex:                  # noqa: BLE001
            js_err = "%s: %s" % (type(ex).__name__, str(ex)[:60])
    return {
        "label": label,
        "chars": len(text or ""),
        "phi_hits": len(phis),
        "phi_values": phis[:12],
        "dirty": dirty,
        "json_ok": js is not None,
        "json_err": js_err,
        "json_holes": len((js or {}).get("holes") or []) if js else 0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=os.path.join(
        ROOT, "tests", "artifacts", "T01ok_p01_300dpi.png"))
    ap.add_argument("--engine", default="hunyuan_l2")
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "exp_prompt_ab.json"))
    ap.add_argument("--calibrate", action="store_true",
                    help="临时跳过容量断言并记录 usage，用于校准 tokens_per_mp")
    args = ap.parse_args()

    if not os.path.exists(args.image):
        raise SystemExit("找不到测试图：%s" % args.image)

    import gpu_lease
    import decode_lock
    import engines

    # --calibrate：临时跳过容量断言，只为**实测** prompt_tokens 来校准估算模型。
    # 不是为了让实验"能跑"而降低标准——测完必须把估算改对，断言恢复。
    if args.calibrate:
        decode_lock.assert_capacity_by_path = lambda *a, **k: 1
        print("⚠ 校准模式：容量断言临时跳过（仅本轮，用于测量真实视觉 token）")

    # C 组：同 prompt + GBNF 文法（在采样前禁止非法 token）
    gpath = os.path.join(ROOT, "schema", "holes.gbnf")
    grammar = open(gpath, encoding="utf-8").read() if os.path.exists(gpath) else None
    cfg = engines.get(args.engine)
    base_decode = dict(cfg["decode"])

    rows, raw = [], {}
    plan = [("A_ocr", PROMPT_A, None), ("B_structured", PROMPT_B, None),
            ("C_grammar", PROMPT_B, grammar)]
    for label, prompt, gm in plan:
        if gm is None:
            cfg["decode"] = base_decode
        else:
            cfg["decode"] = dict(base_decode, grammar=gm)
        print("跑 %s …" % label, flush=True)
        r = gpu_lease.run_lease(args.engine, args.image, prompt=prompt)
        a = analyze(r["text"], label)
        a["finish_reason"] = r.get("finish_reason")
        a["elapsed"] = r.get("elapsed_ocr")
        a["usage"] = r.get("usage") or {}
        rows.append(a)
        raw[label] = r["text"]
        print("   %d 字符 | φ命中 %d | JSON %s | 脏数据 %s | finish=%s"
              % (a["chars"], a["phi_hits"],
                 "✅" if a["json_ok"] else "❌", a["dirty"] or "无",
                 a["finish_reason"]), flush=True)

    for a in rows:
        u = a.get("usage") or {}
        if u:
            print("   [usage] %s prompt_tokens=%s completion_tokens=%s"
                  % (a["label"], u.get("prompt_tokens"), u.get("completion_tokens")))

    cfg["decode"] = base_decode   # 还原，别把 grammar 留给后续调用

    print("\n%-16s %8s %8s %8s %10s %8s" %
          ("方案", "字符", "φ命中", "JSON", "脏数据", "finish"))
    print("-" * 64)
    for a in rows:
        print("%-16s %8d %8d %8s %10s %8s"
              % (a["label"], a["chars"], a["phi_hits"],
                 "✅" if a["json_ok"] else "❌",
                 ",".join(a["dirty"]) or "无", a["finish_reason"]))

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"image": args.image, "engine": args.engine,
                   "rows": rows, "raw": raw}, f, ensure_ascii=False, indent=2)
    print("\n明细：%s" % args.out)
    print("原始输出（各前 400 字）：")
    for k, v in raw.items():
        print("  [%s] %s" % (k, (v or "")[:400].replace("\n", "⏎")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
