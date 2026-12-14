# -*- coding: utf-8 -*-
"""r40：对 11 条候选做**紧裁剪**二轮重读（pad 10 / 20，zoom 5）。

## 为什么

r39 用 pad 60 是为了不切掉 ±/Ø，但代价是把邻居也读进来了：
`876.5±0.5` → `28 876.5±0.5`、`796.2±0.5` → `1796.2±0.5`。
"包含"判定因此有结构性的假阳性风险。

r14 的实测结论：同一 bbox 用 **pad 30 / 3x / 不旋转** 紧凑裁剪，
hunyuan 与 qwen 都能稳定读出符号（M50 的 Ø 当年就是整页大 zone 喂太挤被吞）。

## 本轮判据（预注册，跑之前定死，不许事后改）

| 闸 | 条件 |
|---|---|
| G1 紧读命中 | pad=10 或 pad=20 下，引擎输出**归一化后 == token 本体**（不是"包含"，是精确相等或仅差首尾修饰语）|
| G2 双引擎 | hunyuan 与 qwen 至少一家在 pad=10 下命中；另一家不得读成**另一个完整尺寸** |
| G3 无邻居尺寸 | 输出中不得出现 token 之外的、带 ± 或 +/- 的完整尺寸串 |
| G4 C014 单独分类 | STP 矛盾与读数正确性是两个独立问题，本轮只回答"读数对不对"，不解决 C014 |

引擎：hunyuan_l2、qwen_l2b。不改契约、不改判定代码。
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
OUT = os.path.join(ROOT, "tmp", "r40_tight.json")
CROPS = os.path.join(ROOT, "tmp", "r40_crops")
PROMPT = "图中写了什么字和符号？照抄，一行写完。"
ZOOM = 5.0
PADS = [10, 20]

TARGETS = [
    ("10 L97", "26111A00257-0102A", "I0048"),
    ("2 M50", "36111A00939-0101A", "I0062"),
    ("2 M50", "36111A00939-0101A", "I0094"),
    ("2 M50", "36111A00939-0101A", "I0112"),
    ("2 M50", "36111A00939-0101A", "I0238"),
    ("3 G68", "DP36111A00935-0101A外管组-L-1", "I0058"),
    ("3 G68", "DP36111A00935-0101A外管组-L-1", "I0078"),
    ("3 G68", "DP36111A00935-0101A外管组-L-2", "I0028"),
    ("5 H67A", "DP13201-0152-A 外管L H67A侧窗遮阳帘", "I0056"),
    ("7 H66A三排", "DP13201-0178-A A版 外管-L H66A三排侧窗遮阳帘", "I0124"),
    ("9 761外管", "26111A00262-0101", "I0026"),
]


def load_targets():
    out = []
    for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
        dem = cp.replace(BASE + os.sep, "").split(os.sep)[0]
        sub = os.path.basename(os.path.dirname(cp))
        d = json.load(open(cp, encoding="utf-8"))
        for it in d.get("items") or []:
            if (dem, sub, it.get("id")) not in TARGETS:
                continue
            out.append({
                "dem": dem, "sub": sub, "id": it.get("id"),
                "token": (it.get("token") or "").strip(),
                "page": it.get("page"), "bbox": [float(v) for v in it["bbox"]],
                "rc": ((it.get("l4") or {}).get("reason_code") or ""),
                "votes": it.get("votes") or {}, "sources": it.get("sources") or [],
                "note": (it.get("note") or "")[:180],
                "extra": it.get("extra") or {},
            })
    by = {(r["dem"], r["sub"], r["id"]): r for r in out}
    missing = [t for t in TARGETS if t not in by]
    if missing:
        raise SystemExit("找不到目标: %s" % (missing,))
    return [by[t] for t in TARGETS]


def crop(r, pad, path):
    import pymupdf
    pdf = None
    for ext in (".pdf", ".PDF"):
        p = os.path.join(BASE, r["dem"], r["sub"] + ext)
        if os.path.exists(p):
            pdf = p
            break
    if not pdf:
        return None
    try:
        doc = pymupdf.open(pdf)
        pg = int(r["page"] or 1)
        if not (1 <= pg <= len(doc)):
            doc.close(); return None
        page = doc[pg - 1]
        z = 300.0 / 72.0
        x0, y0, x1, y1 = r["bbox"]
        clip = pymupdf.Rect(max(0.0, (x0 - pad) / z), max(0.0, (y0 - pad) / z),
                            min(page.rect.x1, (x1 + pad) / z),
                            min(page.rect.y1, (y1 + pad) / z))
        if clip.width <= 1 or clip.height <= 1:
            doc.close(); return None
        pm = page.get_pixmap(clip=clip, dpi=int(300 * ZOOM))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pm.save(path)
        doc.close()
        return path
    except Exception as e:
        try: doc.close()
        except Exception: pass
        print("  crop 失败 %s pad=%s: %s" % (r["id"], pad, e))
        return None


def nz(s):
    s = (s or "").strip().replace("（", "(").replace("）", ")")
    s = s.replace("∅", "Ø").replace("φ", "Ø").replace("Φ", "Ø")
    return re.sub(r"\s+", "", s)


def main():
    rows = load_targets()
    print("目标 %d 条 × %d 种 pad × 2 引擎" % (len(rows), len(PADS)))
    os.makedirs(CROPS, exist_ok=True)
    for r in rows:
        r["crops"] = {}
        for pad in PADS:
            p = os.path.join(CROPS, "%s_%s_%s_pad%d.png" % (
                re.sub(r"\W+", "_", r["dem"]), re.sub(r"\W+", "_", r["sub"])[:24], r["id"], pad))
            if crop(r, pad, p):
                r["crops"][pad] = p
    print("裁剪完成 %d/%d" % (sum(len(r["crops"]) for r in rows), len(rows) * len(PADS)))

    import gpu_lease
    for eng in ("hunyuan_l2", "qwen_l2b"):
        for pad in PADS:
            jobs = [(r, r["crops"][pad]) for r in rows if pad in r["crops"]]
            if not jobs:
                continue
            print("\n=== %s / pad=%d / %d 条 ===" % (eng, pad, len(jobs)))
            outs = gpu_lease.run_batch(eng, [{"image": p, "prompt": PROMPT, "max_tokens": 200}
                                             for _r, p in jobs])
            for (r, _p), o in zip(jobs, outs):
                r.setdefault("tight", {}).setdefault(eng, {})[pad] = {
                    "text": (o.get("text") or "").strip().replace("\n", " ")[:180],
                    "finish": o.get("finish_reason"),
                }

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    print("\n写出 %s" % os.path.relpath(OUT, ROOT))

    print("\n=== 预注册判据 G1~G3 的结果 ===")
    for r in rows:
        print("\n[%s] %s %-14r rc=%s" % (r["dem"], r["id"], r["token"], r["rc"]))
        for eng in ("hunyuan_l2", "qwen_l2b"):
            for pad in PADS:
                v = (r.get("tight") or {}).get(eng, {}).get(pad)
                if not v:
                    continue
                n = nz(v["text"])
                t = nz(r["token"])
                exact = (n == t)
                other = re.findall(r"\d+(?:\.\d+)?[±+-]\d+(?:\.\d+)?", v["text"])
                other = [x for x in other if nz(x) != t]
                print("   %-11s pad=%-2d %-6s 其他尺寸=%s  %r" % (
                    eng[:11], pad, "精确命中" if exact else "否", other[:2], v["text"][:66]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
