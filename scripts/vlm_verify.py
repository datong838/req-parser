# -*- coding: utf-8 -*-
"""vlm_verify.py — 用本地 VLM 复核契约的每一条标注（0 成本、可反复跑）。

## 为什么要有这个工具

2026-12-08 的教训：用"我（对话模型）裁图看"来定真值，**既花 token 又不准**
（三次读错：`9.5`→`0.5`、`Ø0.4`→`Ø0.8`、`▱`→`[0.7]`），而且它不是链路通道，
读对读错都不影响交付——纯浪费。

正确做法：**本地 VLM（hunyuan_l2）批量读**，一次加载读完全部标注区，
输出纯文本表格。人只需要看表格（几十行），成本≈0，还能反复跑。

## 用法

    python scripts/vlm_verify.py --run ".../解析/36111A00939-0101A"
    python scripts/vlm_verify.py --run ... --json      # 机器可读

输出：每行一处标注 —— 页 | bbox | 契约 token | VLM 读出 | 是否一致
"""
import argparse
import json
import math
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import annot_grammar as AG  # noqa: E402

# 只问"图里写了什么"，**不列举字段、不给格式**。
# 列举字段 = 隐式模板，VLM 会原样抄回来（实测两次：
#   "格式：符号|数值|基准1|基准2" → 返回 `⊕|0.6|基准1|基准2|基准3`
#   "包括：倒三角及其编号、直径符号 Ø、数字、上下偏差" → 返回这串字段名本身）
PROMPT = "图中写了什么字和符号？照抄，一行写完。"


def _group(items, gap=70):
    """把同一处的多条契约条目聚成一"处"（一条标注常被拆成 名义/±/前缀）。"""
    pts = []
    for it in items:
        if (it.get("domain") or "") not in ("dimension", "form_tol", "tolerance", "range"):
            continue
        b = it.get("bbox") or [0, 0, 0, 0]
        if not b or len(b) < 4 or b[2] <= b[0]:
            continue
        pts.append({"bbox": b, "token": it.get("token"), "domain": it.get("domain"),
                    "status": it.get("status"), "dup_of": it.get("dup_of"),
                    "cx": (b[0] + b[2]) / 2.0, "cy": (b[1] + b[3]) / 2.0})
    groups = []
    for p in pts:
        hit = None
        for g in groups:
            if any(math.hypot(p["cx"] - q["cx"], p["cy"] - q["cy"]) <= gap for q in g):
                hit = g
                break
        (groups.append([p]) if hit is None else hit.append(p))
    out = []
    for g in groups:
        xs = [p["bbox"][0] for p in g] + [p["bbox"][2] for p in g]
        ys = [p["bbox"][1] for p in g] + [p["bbox"][3] for p in g]
        out.append({"bbox": [min(xs), min(ys), max(xs), max(ys)],
                    "tokens": [p["token"] for p in g],
                    "domains": sorted({p["domain"] for p in g}),
                    "dup": any(p["dup_of"] for p in g)})
    return out


def _crop_write(gray, box, path, pad=80, k=3.0):
    import cv2
    H, W = gray.shape
    x0 = max(0, int(box[0]) - pad)
    y0 = max(0, int(box[1]) - pad)
    x1 = min(W, int(box[2]) + pad)
    y1 = min(H, int(box[3]) + pad)
    c = gray[y0:y1, x0:x1]
    if c.size == 0:
        return None
    c = cv2.resize(c, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    ok, buf = cv2.imencode(".png", c)
    if not ok:
        return None
    buf.tofile(path)
    return path


def verify_golden(run_dir, golden_path, engine="hunyuan_l2", pad=60, k=4.0):
    """用本地 VLM 复核 **golden 本身**（防止人工清单写错）。

    这是 D-01/D-02 的关键用法：真值也要被引擎验一遍，人写的清单同样会错
    （2026-12-08 我手写 golden 错了 3 条，全靠这个才发现）。
    """
    import cv2
    import numpy as np
    import gpu_lease

    g = json.load(open(golden_path, encoding="utf-8"))
    tmpdir = os.path.join(run_dir, "_vlmverify_g")
    os.makedirs(tmpdir, exist_ok=True)
    jobs = []
    for pg, lst in g["pages"].items():
        pdir = os.path.join(run_dir, pg, "pages")
        pngs = [f for f in os.listdir(pdir) if f.endswith(".png")] if os.path.isdir(pdir) else []
        if not pngs:
            continue
        gray = cv2.imdecode(np.fromfile(os.path.join(pdir, sorted(pngs)[0]),
                                        dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        for e in lst:
            path = os.path.join(tmpdir, "%s_%02d.png" % (pg, e["no"]))
            pp = _crop_write(gray, e["bbox"], path, pad, k)
            if pp:
                jobs.append((pg, e, pp))
    if not jobs:
        return []
    outs = gpu_lease.run_batch(engine, [{"image": p, "prompt": PROMPT, "max_tokens": 160}
                                        for _pg, _e, p in jobs])
    rows = []
    for (pg, e, _p), o in zip(jobs, outs):
        rows.append({"page": pg, "no": e["no"], "golden": e["text"],
                     "bbox": e["bbox"],
                     "vlm": (o.get("text") or "").strip().replace("\n", " ")[:110]})
    return rows


def verify(run_dir, engine="hunyuan_l2", pad=80, k=3.0, tmpdir=None):
    import cv2
    import numpy as np
    import gpu_lease

    tmpdir = tmpdir or os.path.join(run_dir, "_vlmverify")
    os.makedirs(tmpdir, exist_ok=True)

    jobs = []      # (page, group, png_path)
    for pg in sorted(os.listdir(run_dir)):
        cf = os.path.join(run_dir, pg, "contract.json")
        if not os.path.isfile(cf):
            continue
        pdir = os.path.join(run_dir, pg, "pages")
        pngs = [f for f in os.listdir(pdir) if f.endswith(".png")] if os.path.isdir(pdir) else []
        if not pngs:
            continue
        png = os.path.join(pdir, sorted(pngs)[0])
        gray = cv2.imdecode(np.fromfile(png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        d = json.load(open(cf, encoding="utf-8"))
        for g in _group(d.get("items") or []):
            p = _crop_write(gray, g["bbox"],
                            os.path.join(tmpdir, "%s_%d.png" % (pg, len(jobs))), pad, k)
            if p:
                jobs.append((pg, g, p))

    if not jobs:
        return []

    reqs = [{"image": p, "prompt": PROMPT, "max_tokens": 200} for _pg, _g, p in jobs]
    outs = gpu_lease.run_batch(engine, reqs)

    rows = []
    for (pg, g, _p), o in zip(jobs, outs):
        raw = (o.get("text") or "").strip().replace("\n", " ")
        rows.append({"page": pg, "bbox": [round(v) for v in g["bbox"]],
                     "contract": " / ".join(t for t in g["tokens"] if t),
                     "domains": g["domains"], "dup": g["dup"],
                     "vlm": raw[:120]})
    return rows


def _nums(s):
    out = []
    for m in re.finditer(r"\d+(?:\.\d+)?", s or ""):
        try:
            out.append(float(m.group(0)))
        except ValueError:
            pass
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--golden", default=None, help="给了就复核 golden 本身")
    ap.add_argument("--engine", default="hunyuan_l2")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    if a.golden:
        grows = verify_golden(a.run, a.golden, engine=a.engine)
        if a.json:
            print(json.dumps(grows, ensure_ascii=False, indent=1))
        else:
            print("=== golden %d 条，用本地 VLM 逐条复核（看人工清单有没有写错）===" % len(grows))
            for r in grows:
                gn, vn = _nums(r["golden"]), _nums(r["vlm"])
                # golden 的每个数必须出现在 VLM 输出里；VLM 多出来的可能是旁边的标注
                miss = [v for v in gn if not any(abs(v - x) < 1e-6 for x in vn)]
                r["miss"] = miss
                mark = "=" if not miss else ("?" if not vn else "!")
                print("%s %-3s #%-2s %-24s | VLM %s%s"
                      % (mark, r["page"], r["no"], r["golden"][:24], r["vlm"][:66],
                         ("   ← 缺 %s" % miss) if miss else ""))
            print("\n缺数字的 %d 条（可能是 golden 写错，也可能 VLM 没读到）"
                  % sum(1 for r in grows if r.get("miss")))
        return

    rows = verify(a.run, engine=a.engine)

    # 一致性粗判：契约里的每个数，VLM 输出里有没有（不看顺序、不判对错）
    for r in rows:
        cn = _nums(r["contract"])
        vn = _nums(r["vlm"])
        miss = [v for v in cn if not any(abs(v - x) < 1e-6 for x in vn)]
        r["missing_in_vlm"] = miss
        r["agree"] = "OK" if not miss else ("DIFF" if vn else "EMPTY")

    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        n_ok = sum(1 for r in rows if r["agree"] == "OK")
        print("=== 契约标注 %d 处 | 一致 %d（%.0f%%）| 有差异 %d | 没读到 %d ==="
              % (len(rows), n_ok, n_ok / max(1, len(rows)) * 100,
                 sum(1 for r in rows if r["agree"] == "DIFF"),
                 sum(1 for r in rows if r["agree"] == "EMPTY")))
        for r in rows:
            mark = {"OK": "=", "DIFF": "≠", "EMPTY": "?"}[r["agree"]]
            print("%s %-3s %-26s | 契约 %-30s | VLM %s"
                  % (mark, r["page"], str(r["bbox"]), r["contract"][:30], r["vlm"][:70]))
    if a.out:
        json.dump(rows, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("\n写出 %s" % a.out)


if __name__ == "__main__":
    main()
