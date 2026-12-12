# -*- coding: utf-8 -*-
"""r39 探测：对 90 条待人工做**聚焦重读**（紧凑裁剪、不旋转、一次加载读完）。

## 为什么这么做

用户抽看几条后判断「图上其实很清楚，不信识别不出来」。这与 r14 的结论一致：
M50 的 Ø 被吞不是模型能力问题，而是**链路把整页切成大 zone 一次喂 VLM**
（D-13/D-16）。所以这里按 r14 的正确姿势重读：

| 项 | 值 | 依据 |
|---|---|---|
| 裁剪 | bbox 外扩 pad 60 | 太紧会切掉相邻的 ± / Ø |
| 缩放 | ×4 | 小字（12px 高）放大后可读 |
| **不旋转** | — | r14 实测：旋转反而让引擎读错；转正只给**人**看 |
| prompt | `图中写了什么字和符号？照抄，一行写完。` | D-03：不要模板，列举字段会被原样抄回 |

引擎：`hunyuan_l2`（数值主票 + 符号票）、`qwen_l2b`（符号补齐票）。
不跑 paddle_l1：它正是产生吞串（`4-5.2±0.1`→`4520.1`）的那一路。

## 输出

- `tmp/r39_reread.json`：机器可读，每条含两引擎原始输出
- 文档由 `--doc` 生成到 `docs/03-剩余问题详查/03-待人工90条/`
"""
import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
CROPS = os.path.join(ROOT, "tmp", "r39_crops")
OUT_JSON = os.path.join(ROOT, "tmp", "r39_reread.json")

PROMPT = "图中写了什么字和符号？照抄，一行写完。"
PAD = 60
ZOOM = 4.0


def collect():
    """90 条待人工：需求 / 契约目录 / 页 / bbox / 交付读数 / 原因码。"""
    rows = []
    for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
        dem = cp.replace(BASE + os.sep, "").split(os.sep)[0]
        sub = os.path.basename(os.path.dirname(cp))
        d = json.load(open(cp, encoding="utf-8"))
        for it in d.get("review_queue") or []:
            rows.append({
                "dem": dem, "sub": sub, "page": it.get("page"),
                "bbox": [float(v) for v in it["bbox"]],
                "id": it.get("id"), "token": (it.get("token") or "").strip(),
                "domain": it.get("domain"), "status": it.get("status"),
                "rc": ((it.get("l4") or {}).get("reason_code") or ""),
                "sources": it.get("sources") or [],
                "votes": it.get("votes") or {},
                "nominal": (it.get("dimension") or {}).get("nominal"),
                "dup_of": it.get("dup_of"),
            })
    return rows


def pdf_of(dem, sub):
    for ext in (".pdf", ".PDF"):
        p = os.path.join(BASE, dem, sub + ext)
        if os.path.exists(p):
            return p
    return None


def crop(row, out_png):
    """紧凑裁剪 + 放大，**不旋转**（r14：旋转会让引擎读错）。"""
    import pymupdf
    pdf = pdf_of(row["dem"], row["sub"])
    if not pdf:
        return None
    try:
        doc = pymupdf.open(pdf)
        pg = int(row["page"] or 1)
        if not (1 <= pg <= len(doc)):
            doc.close(); return None
        page = doc[pg - 1]
        z = 300.0 / 72.0
        x0, y0, x1, y1 = row["bbox"]
        clip = pymupdf.Rect(max(0.0, (x0 - PAD) / z), max(0.0, (y0 - PAD) / z),
                            min(page.rect.x1, (x1 + PAD) / z),
                            min(page.rect.y1, (y1 + PAD) / z))
        if clip.width <= 1 or clip.height <= 1:
            doc.close(); return None
        pm = page.get_pixmap(clip=clip, dpi=int(300 * ZOOM))
        os.makedirs(os.path.dirname(out_png), exist_ok=True)
        pm.save(out_png)
        doc.close()
        return out_png
    except Exception as e:
        try: doc.close()
        except Exception: pass
        print("  crop 失败 %s: %s" % (row["id"], e))
        return None


def norm(s):
    """比对用归一化：去空白、全角转半角常见符号。"""
    s = (s or "").strip()
    s = s.replace("（", "(").replace("）", ")").replace("∅", "Ø").replace("φ", "Ø").replace("Φ", "Ø")
    s = re.sub(r"\s+", "", s)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", nargs="+", default=["hunyuan_l2", "qwen_l2b"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--reuse", action="store_true", help="复用已渲染的裁剪图")
    a = ap.parse_args()

    rows = collect()
    if a.limit:
        rows = rows[:a.limit]
    print("待重读 %d 条" % len(rows))

    os.makedirs(CROPS, exist_ok=True)
    jobs = []
    for r in rows:
        p = os.path.join(CROPS, "%s_%s.png" % (re.sub(r"\W+", "_", r["dem"]), r["id"]))
        if a.reuse and os.path.exists(p):
            r["crop"] = p
            jobs.append(r)
            continue
        if crop(r, p):
            r["crop"] = p
            jobs.append(r)
    print("裁剪完成 %d / %d" % (len(jobs), len(rows)))
    if not jobs:
        return 1

    import gpu_lease
    for eng in a.engines:
        print("\n=== %s 重读 %d 条 ===" % (eng, len(jobs)))
        outs = gpu_lease.run_batch(eng, [{"image": r["crop"], "prompt": PROMPT, "max_tokens": 200}
                                         for r in jobs])
        for r, o in zip(jobs, outs):
            r.setdefault("reread", {})[eng] = {
                "text": (o.get("text") or "").strip().replace("\n", " ")[:160],
                "finish": o.get("finish_reason"),
            }
        n_ok = sum(1 for r in jobs
                   if norm(r["reread"][eng]["text"]) and
                   norm(r["reread"][eng]["text"]) == norm(r["token"]))
        print("  与交付读数完全一致：%d / %d" % (n_ok, len(jobs)))

    for r in jobs:
        rr = r.get("reread") or {}
        t = norm(r["token"])
        for eng, v in rr.items():
            n = norm(v["text"])
            if not n:
                v["level"] = "无输出"
            elif n == t:
                v["level"] = "完全一致"
            elif t and t in n:
                v["level"] = "包含"
            else:
                v["level"] = "不一致"

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False, indent=1)
    print("\n已写 %s" % OUT_JSON)

    print("\n判定分布：")
    for eng in a.engines:
        c = {}
        for r in jobs:
            lv = ((r.get("reread") or {}).get(eng) or {}).get("level", "?")
            c[lv] = c.get(lv, 0) + 1
        print("  %-12s %s" % (eng, c))
    return 0


if __name__ == "__main__":
    sys.exit(main())
