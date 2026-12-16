# -*- coding: utf-8 -*-
"""产线：为每份契约生成「语义单元」文件（整体上下文 + bbox 自适应 + 知识库解释）。

## 两个方向（用户 2026-12-14 定调）

1. **整体上下文** —— 按语义单元（尺寸行 + 形位框 + 说明）整体截图整体读，
   不是逐符号紧裁。用户原话：「不要拆得七零八落，否则构不成完整语义」。
2. **bbox 尺寸自适应到所有语义体** —— 每个单元探准截图参数再动手。
   用户原话：「对每个都先探准自适应的尺寸后才下手，对吧？」

## 探参策略（从 91 单元实测数据推出来的，不是拍的）

| 变体 | pad | zoom | 单独能读出的单元 |
|---|---|---|---:|
| **V4 宽+低倍** | bbox×2 | 1.5 | **87/91（96%）** |
| V3 特写 | bbox×1 | 5 | 84/91 |
| V2 中+高倍 | 60 | 3 | 82/91 |
| V1 紧+中倍 | 30 | 2 | 81/91 |

V4+V3 = 87（V3 是子集，加了没用）；V4+V3+V1 = 88；四个全测 = 88。

所以产线不跑四个：**V4 打底，分数低于阈值再补 V1**（V1 是唯一能补出第 88 个的）。
比全测省约 3 小时，只少 1 个单元。

## 产物

`<解析目录>/semantic_units.json`：
  · 每个单元：bbox、成员条目、截图参数、整体读数、知识库解释、是否含待人工

**不改契约**（契约结构不动），单元文件单独落盘，供汇总表 / 核查包 / 下游引用。

用法：python scripts/build_semantic_units.py [--only "8 557"] [--limit N]
"""
import argparse
import glob
import json
import os
import re
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, os.path.join(ROOT, "src"))

import semantic_unit as SU   # noqa: E402
import l0_router             # noqa: E402

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT_IMG = os.path.join(ROOT, "out", "units")
CACHE = os.path.join(ROOT, "out", "units_cache.json")
PROMPT = "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。"
NOPAT = re.compile(r"没有文字|无文字|图中没有|无任何|没写")

# V4 打底，V1 补刀（见模块头部的实测表）
BASE = ("V4_wide_low", 2.0, 1.5)        # (名字, pad=bbox×N, zoom)
RETRY = [("V1_tight_mid", None, 30, 2.0), ("V3_closeup", 1.0, None, 5.0)]  # abs/mul 两种
MAX_SIDE = 1800
SCORE_RETRY = 5.0     # 低于这个分就补测


def score(read):
    if not read or NOPAT.search(read):
        return 0.0
    dims = [d for d in re.findall(r"[⌀∅φΦØR]?\s*\d+(?:\.\d+)?(?:\s*±\s*\d+(?:\.\d+)?)?", read)
            if re.search(r"\d", d)]
    tols = len(re.findall(r"±", read))
    frame = 1 if re.search(r"\d(?:\.\d+)?\s*[MLR]?\s*(?:[A-Z]\s*[ML]?\s*){2,}", read) else 0
    return 1.0 + len(dims) * 2 + tols * 3 + frame * 5 + min(len(read), 200) / 50.0


def find_src(req, ctr):
    stem = os.path.basename(ctr)
    for ext in (".pdf", ".PDF"):
        p = os.path.join(DEMAND_ROOT, req, stem + ext)
        if os.path.exists(p):
            return p
    for f in sorted(os.listdir(os.path.join(DEMAND_ROOT, req))):
        if f.lower().startswith(stem.lower()[:16]) and f.lower().endswith((".pdf", ".dwg")):
            return os.path.join(DEMAND_ROOT, req, f)
    return None


def render(src, page_no, bbox, out_path, pad, zoom):
    import pymupdf
    doc = pymupdf.open(src)
    if page_no - 1 >= doc.page_count:
        return False
    page = doc[page_no - 1]
    k = 72.0 / 300.0
    x0, y0, x1, y1 = bbox
    r = pymupdf.Rect((x0 - pad) * k, (y0 - pad) * k, (x1 + pad) * k, (y1 + pad) * k) & page.rect
    if r.is_empty or r.width < 3 or r.height < 3:
        return False
    est = max(r.width, r.height) * 300 / 72.0 * zoom
    if est > MAX_SIDE:
        zoom = max(1.0, zoom * MAX_SIDE / est)
    page.get_pixmap(clip=r, dpi=int(300 * zoom)).save(out_path)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="只跑某个需求（子串匹配）")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--engine", default="qwen_l2b")
    a = ap.parse_args()

    contracts = []
    for cp in sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json"))):
        ctr = os.path.dirname(cp)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr)))
        if a.only and a.only not in req:
            continue
        d = json.load(open(cp, encoding="utf-8"))
        items = d.get("items") or []
        if not items:
            continue
        src = find_src(req, ctr)
        if not src:
            print("  跳过（无原始图）: %s" % req)
            continue

        contracts.append({"req": req, "ctr": ctr, "src": src, "items": items})
    if a.limit:
        contracts = contracts[:a.limit]
    print("契约 %d 份" % len(contracts))

    os.makedirs(OUT_IMG, exist_ok=True)
    all_units = []
    dwg_units = []      # DWG 来源：不截图，直接用实体文字
    for ci, c in enumerate(contracts):
        units = SU.build_units(c["items"])
        c0 = (c["items"][0].get("coord") or {})
        psize = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))
        # L0 分流早已定好路：TEXT_RICH/VECTOR 的文字是结构化的，直读即可；
        # 只有 RENDER 类（扫描件/文字转曲线）才需要截图喂 VLM。
        # 用户 2026-12-14：「你逻辑里早就定好了，开头 L0 就分流，PDF 有文字层或矢量解析的就不用走 OCR」。
        route, cls = "L0_RENDER", "?"
        # 2026-12-16：所有输入统一走唯一路由源 l0_router.route()，不再按扩展名自判。
        try:
            r0 = l0_router.route(c["src"])
            route = r0.get("route") or "L0_RENDER"
            _m0 = r0.get("meta") or {}
            cls = _m0.get("cls") or (
                "DXF" if c["src"].lower().endswith(".dxf") else "?")
        except Exception as ex:
            print("    L0 分流失败（%s），按 RENDER 处理" % ex)
        need_render = route == "L0_RENDER"
        print("  [%s] items %d → 单元 %d  路由 %s/%s → %s" % (
            c["req"][:12], len(c["items"]), len(units), route, cls,
            "截图+VLM" if need_render else "结构化直读（不截图）"))
        if not need_render:
            # DWG：文字在实体里已是字符串，不需要看图。直接进解释队列。
            for ui, u in enumerate(units):
                dwg_units.append({"ci": ci, "ui": ui, "c": c, "u": u,
                                  "route": route, "cls": cls})
            continue
        for ui, u in enumerate(units):
            b = u["bbox"]
            w, h = max(1, b[2] - b[0]), max(1, b[3] - b[1])
            page = u["members"][0].get("page") or 1
            # V4 打底
            pad = min(max(w, h) * BASE[1], 300)
            p1 = os.path.join(OUT_IMG, "c%02d_u%03d_%s.png" % (ci, ui, BASE[0]))
            ok = render(c["src"], page, b, p1, pad, BASE[2])
            all_units.append({"ci": ci, "ui": ui, "c": c, "u": u, "page": page,
                              "attempts": [(BASE[0], p1, pad, BASE[2])] if ok else [],
                              "psize": psize})
    print("初轮截图 %d 张" % sum(len(x["attempts"]) for x in all_units))

    import gpu_lease

    # 增量缓存：key = 需求|契约|成员ID串。跑完一轮立即落盘，
    # 中途失败可续跑（2026-12-14 实测：1202 张跑完 45 分钟后因第二轮启动失败全丢）。
    cache = {}
    if os.path.exists(CACHE):
        try:
            cache = json.load(open(CACHE, encoding="utf-8"))
            print("  命中缓存 %d 个单元（续跑）" % len(cache))
        except Exception:
            cache = {}

    def ukey(x):
        return "%s|%s|%s" % (x["c"]["req"], os.path.basename(x["c"]["ctr"]),
                             ",".join(it.get("id") or "" for it in x["u"]["members"]))

    def save_cache():
        json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)

    def batch(pairs):
        outs = gpu_lease.run_batch(
            a.engine, [{"image": p, "prompt": PROMPT, "max_tokens": 180} for _k, p in pairs])
        return [((o.get("text") or "").strip().replace("\n", " ")) for o in outs]

    # 第一轮：V4（跳过已缓存）
    first = [(k, x["attempts"][0][1]) for k, x in enumerate(all_units)
             if x["attempts"] and ukey(x) not in cache]
    print("  第一轮待推理 %d 张（V4 打底）" % len(first))
    r1 = dict(zip([k for k, _p in first], batch(first))) if first else {}
    results = {}
    for k, txt in r1.items():
        sc = score(txt)
        results[k] = {"best_tag": BASE[0], "best_read": txt, "best_score": sc,
                      "variants": [{"tag": BASE[0], "read": txt, "score": sc}]}
        cache[ukey(all_units[k])] = results[k]
    save_cache()
    print("  已落盘缓存 %d 个单元" % len(cache))

    # 命中缓存的直接复用
    for k, x in enumerate(all_units):
        if k not in results and ukey(x) in cache:
            results[k] = cache[ukey(x)]

    # 第二轮：只对分数低的补 V1 / V3
    retry_idx = [k for k, r in results.items() if r["best_score"] < SCORE_RETRY]
    print("  低于 %.0f 分需补测: %d 个" % (SCORE_RETRY, len(retry_idx)))
    pairs2 = []
    for k in retry_idx:
        x = all_units[k]
        b = x["u"]["bbox"]
        w, h = max(1, b[2] - b[0]), max(1, b[3] - b[1])
        for tag, mul, abspad, zoom in RETRY:
            pad = min(max(w, h) * mul, 300) if mul else abspad
            p = os.path.join(OUT_IMG, "c%02d_u%03d_%s.png" % (x["ci"], x["ui"], tag))
            if render(x["c"]["src"], x["page"], b, p, pad, zoom):
                pairs2.append(((k, tag), p))
    pairs2 = [((k, tag), p) for ((k, tag), p) in pairs2
              if (results.get(k) or {}).get("best_tag") == BASE[0]]
    if pairs2:
        print("  第二轮推理 %d 张" % len(pairs2))
        outs2 = gpu_lease.run_batch(
            a.engine, [{"image": p, "prompt": PROMPT, "max_tokens": 180} for _k, p in pairs2])
        for ((k, tag), _p), o in zip(pairs2, outs2):
            txt = (o.get("text") or "").strip().replace("\n", " ")
            sc = score(txt)
            results[k]["variants"].append({"tag": tag, "read": txt, "score": sc})
            if sc > results[k]["best_score"]:
                results[k].update({"best_tag": tag, "best_read": txt, "best_score": sc})
        save_cache()
        print("  已更新缓存 %d 个单元" % len(cache))

    # 组装 + 解释
    import kb
    k = kb.get_kb()
    per_contract = {}
    # ① DWG：不截图，直接用实体文字聚合成单元语义
    for x in dwg_units:
        expl = SU.explain_unit(x["u"], k)      # 不给 read_text，走 members 拼接
        rec = {
            "members": [it.get("id") for it in x["u"]["members"]],
            "tokens": [(it.get("token") or "") for it in x["u"]["members"]],
            "bbox": x["u"]["bbox"],
            "review_ids": x["u"]["review_ids"],
            "capture": {"tag": "none_structured", "variants": [],
                        "why": "该需求经 L0 分流为 %s/%s：文字已是结构化数据"
                               "（PDF 文本层 / DWG 实体 / 矢量），直读即可，无需截图与 VLM"
                               % (x.get("route", "L0_VECTOR"), x.get("cls", "DXF"))},
            "read": None,
            "kind": expl["kind"],
            "explain": expl["explain"],
            "frame": expl["frame"],
            "dims": expl["dims"],
            "complete": expl["complete"],
        }
        per_contract.setdefault(x["c"]["req"] + "|" + os.path.basename(x["c"]["ctr"]), []).append(rec)

    # ② PDF：截图 + VLM 读 + 解释
    for idx, x in enumerate(all_units):
        r = results.get(idx)
        if not r:
            continue
        expl = SU.explain_unit(x["u"], k, read_text=r["best_read"])
        rec = {
            "members": [it.get("id") for it in x["u"]["members"]],
            "tokens": [(it.get("token") or "") for it in x["u"]["members"]],
            "bbox": x["u"]["bbox"],
            "review_ids": x["u"]["review_ids"],
            "capture": {"tag": r["best_tag"],
                        "variants": [{"tag": v["tag"], "score": round(v["score"], 1),
                                      "read": v["read"]} for v in r["variants"]]},
            "read": r["best_read"],
            "kind": expl["kind"],
            "explain": expl["explain"],
            "frame": expl["frame"],
            "dims": expl["dims"],
            "complete": expl["complete"],
        }
        per_contract.setdefault(x["c"]["req"] + "|" + os.path.basename(x["c"]["ctr"]), []).append(rec)

    # 落盘
    for c in contracts:
        key = c["req"] + "|" + os.path.basename(c["ctr"])
        recs = per_contract.get(key) or []
        out = os.path.join(c["ctr"], "semantic_units.json")
        doc = {
            "schema": "SemanticUnits/1",
            "note": "语义单元：按整体上下文聚合、按 bbox 自适应探准截图参数、用国标知识库解释。"
                    "**只解释不决策** —— 采信与否仍看契约的 status/review_required。",
            "demand": c["req"], "contract": os.path.basename(c["ctr"]),
            "n_items": len(c["items"]), "n_units": len(recs),
            "capture_policy": "V4 打底（pad=bbox×2, zoom1.5）；低于 %.0f 分补 V1/V3" % SCORE_RETRY,
            "units": recs,
        }
        json.dump(doc, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("  ✓ %s → %d 单元" % (os.path.basename(out), len(recs)))

    # 汇总
    tot_u = sum(len(v) for v in per_contract.values())
    complete = sum(1 for v in per_contract.values() for r in v if r["complete"])
    # 「读不出」只统计需要读图的（L0_RENDER）；结构化直读的 read=None 是正常状态
    nopage = sum(1 for v in per_contract.values() for r in v
                 if not str(r["capture"]["tag"]).startswith("none_")
                 and (not r["read"] or NOPAT.search(r["read"])))
    n_struct = sum(1 for v in per_contract.values() for r in v
                   if str(r["capture"]["tag"]).startswith("none_"))
    print("\n合计 %d 单元：结构化直读 %d ｜ 截图读 %d" % (
        tot_u, n_struct, tot_u - n_struct))
    print("  完整语义 %d（%.0f%%），截图类读不出 %d" % (
        complete, complete / max(1, tot_u) * 100, nopage))
    return 0


if __name__ == "__main__":
    sys.exit(main())
