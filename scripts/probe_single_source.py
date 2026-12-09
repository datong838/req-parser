# -*- coding: utf-8 -*-
"""probe_single_source.py — 单源能力验证：给"只有一家读到"的项补第二独立读数。

## 背景（2026-12-09 诊断）
待人工里 55% 是 C001_SINGLE_SOURCE，实测 **159/159 都是 votes=1 家、且全是 hunyuan_l2**，
paddle_l1 在这些位置没进 votes。所以单源的根因是**缺第二独立读数**，不是读错了。

## 这脚本干什么
抽取单源项 → 按 bbox 紧凑裁剪（pad30/3x，与 symbol_refill 同口径）→
用 hunyuan_l2 和 qwen_l2b 各读一次 → 输出两家是否一致。

**只做诊断，不改契约**（要上线得走影子模式 + D-10 三关）。

用法：
  python scripts/probe_single_source.py --run "<解析目录>" --limit 20
  python scripts/probe_single_source.py --run ... --limit 20 --json
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

PROMPT = "图中写了什么字和符号？照抄，一行写完。"
_ENGINES = ("hunyuan_l2", "qwen_l2b")


def _norm(s):
    """归一：去空白/大小写/常见符号变体，用于"两家是否同一读数"的粗比。"""
    t = (s or "").strip().replace("\n", "")
    t = t.replace("φ", "Ø").replace("Φ", "Ø").replace("∅", "Ø").replace("⌀", "Ø")
    t = re.sub(r"\s+", "", t)
    return t.lower()


def _nums(s):
    return [float(m) for m in re.findall(r"\d+(?:\.\d+)?", s or "")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="解析目录（含 pN/contract.json 与 pages/）")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--pad", type=int, default=30)
    ap.add_argument("--scale", type=float, default=3.0)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    import cv2
    import numpy as np
    import gpu_lease

    # 收集单源项
    cands = []
    for pg in sorted(os.listdir(a.run)):
        cf = os.path.join(a.run, pg, "contract.json")
        if not os.path.isfile(cf):
            continue
        pdir = os.path.join(a.run, pg, "pages")
        pngs = [f for f in os.listdir(pdir) if f.endswith(".png")] if os.path.isdir(pdir) else []
        if not pngs:
            continue
        png = os.path.join(pdir, sorted(pngs)[0])
        d = json.load(open(cf, encoding="utf-8"))
        for it in (d.get("items") or []):
            if (it.get("l4") or {}).get("reason_code") != "C001_SINGLE_SOURCE":
                continue
            b = it.get("bbox") or [0, 0, 0, 0]
            if b[2] > b[0] and b[3] > b[1]:
                cands.append((pg, png, it))
            if len(cands) >= a.limit:
                break
        if len(cands) >= a.limit:
            break

    if not cands:
        print("没有可验证的单源项（需 l4.reason_code=C001_SINGLE_SOURCE 且有 bbox）")
        return 0

    # 裁剪
    tmpdir = os.path.join(a.run, "_probe_single")
    os.makedirs(tmpdir, exist_ok=True)
    jobs = []
    for i, (pg, png, it) in enumerate(cands):
        gray = cv2.imdecode(np.fromfile(png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        H, W = gray.shape
        b = it["bbox"]
        x0, y0 = max(0, int(b[0]) - a.pad), max(0, int(b[1]) - a.pad)
        x1, y1 = min(W, int(b[2]) + a.pad), min(H, int(b[3]) + a.pad)
        c = gray[y0:y1, x0:x1]
        if c.size == 0:
            continue
        c = cv2.resize(c, None, fx=a.scale, fy=a.scale, interpolation=cv2.INTER_CUBIC)
        p = os.path.join(tmpdir, "s%03d.png" % i)
        ok, buf = cv2.imencode(".png", c)
        if not ok:
            continue
        buf.tofile(p)
        jobs.append((i, pg, it, p))

    rows = []
    for eng in _ENGINES:
        outs = gpu_lease.run_batch(eng, [{"image": p, "prompt": PROMPT, "max_tokens": 200}
                                         for _i, _pg, _it, p in jobs])
        for (i, pg, it, _p), o in zip(jobs, outs):
            rows.append({"i": i, "engine": eng,
                         "text": (o.get("text") or "").strip().replace("\n", " ")})

    # 汇总
    by_i = {}
    for r in rows:
        by_i.setdefault(r["i"], {})[r["engine"]] = r["text"]

    print("=== 单源补读验证（%d 条，hunyuan vs qwen 聚焦重读）===\n" % len(jobs))
    print("%-4s %-30s %-26s %-26s %s" % ("#", "契约token", "hunyuan", "qwen", "一致?"))
    agree = 0
    out = []
    for i, pg, it, _p in jobs:
        d = by_i.get(i, {})
        h, q = d.get("hunyuan_l2", ""), d.get("qwen_l2b", "")
        tok = it.get("token") or ""
        tn, hn, qn = _norm(tok), _norm(h), _norm(q)
        # 一致判据：qwen 输出里含契约的名义数值（不强求全文一致，因为可能有邻字）
        tnum = _nums(tok)
        ok = bool(tnum) and all(any(abs(v - x) < 1e-6 for x in _nums(q)) for v in tnum)
        if ok:
            agree += 1
        print("%-4d %-30s %-26s %-26s %s" % (
            i, str(tok)[:30], h[:26], q[:26], "✅" if ok else "⚠"))
        out.append({"i": i, "page": pg, "token": tok, "hunyuan": h, "qwen": q,
                    "num_agree": ok})
    print("\nqwen 能佐证的：%d/%d = %.0f%%（佐证=名义数值在 qwen 读数里出现）"
          % (agree, len(jobs), 100 * agree / max(1, len(jobs))))
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())