# -*- coding: utf-8 -*-
"""forensic_single.py — 单源（SINGLE）取证：另一家到底读没读到？

问题：批次2 里 640 条 SINGLE，其中 493 条"同页没有同值读数"。
到底是「真没读到（覆盖不足）」还是「读到了但被某道限定逻辑挡掉」？
这两者的修法完全不同——前者要提召回，后者要拆闸门。**必须用数据分开**。

做法（全部离线，不跑模型，不花 token）：
  输入：某需求的 contract.json + p1/reads_raw_pN.json（各引擎接地前的原始 token）
  对每条 SINGLE 项，按 bbox 在**同页**找其它引擎的 token，逐条归因：

    A 无邻域读数         —— 该位置其它引擎一个框都没有 → 真漏读（覆盖不足）
    B 有邻域、值不同     —— 读到了但读法不同（读错/不同粒度）→ 该冲突却没形成
    C 有邻域、值相同     —— 文本完全一样却没聚到一起 → **聚簇/接地逻辑问题**
    D 有邻域、但被挡掉   —— 邻域 token 进了 unlocated（零框）/被过滤 → **限定逻辑问题**
    E 无邻域、同页有同值 —— 值存在但位置不同 → 可能是"错的框"或重复项

输出：分类计数 + 每类样例（含原始文本/bbox/引擎），以及逐条 CSV 便于复查。
"""
import argparse
import collections
import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import normalize  # noqa: E402

IOU_MIN = 0.30


def iou(a, b):
    ax0, ay0, ax1, ay1 = [float(v) for v in a]
    bx0, by0, bx1, by1 = [float(v) for v in b]
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = (max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
          + max(0.0, bx1 - bx0) * max(0.0, by1 - by0) - inter)
    return inter / ua if ua > 0 else 0.0


def center_in(box, outer):
    cx = (float(box[0]) + float(box[2])) / 2.0
    cy = (float(box[1]) + float(box[3])) / 2.0
    return float(outer[0]) <= cx <= float(outer[2]) and float(outer[1]) <= cy <= float(outer[3])


def key(t):
    k = normalize.loose_key(t or "")
    return k if k else normalize.compare_key(t or "")


def zero(b):
    return not b or [float(v) for v in b] == [0.0, 0.0, 0.0, 0.0]


def analyse(contract_path, page=None):
    cd = json.load(open(contract_path, encoding="utf-8"))
    items = cd.get("items") or []
    if not items:
        return None
    page = page or items[0].get("page") or 1
    raw_path = os.path.join(os.path.dirname(contract_path), "p%d" % page, "reads_raw_p%d.json" % page)
    if not os.path.exists(raw_path):
        raw_path = os.path.join(os.path.dirname(contract_path), "reads_raw_p%d.json" % page)
    raw = json.load(open(raw_path, encoding="utf-8")) if os.path.exists(raw_path) else {"engines": {}}
    engines = raw.get("engines") or {}

    singles = [x for x in items if x.get("status") == "SINGLE"]
    unknown = [x for x in items if x.get("status") == "UNKNOWN"]
    # 全页"同值索引"（跨引擎）：值 → [(engine, token)]
    by_value = collections.defaultdict(list)
    for eng, toks in engines.items():
        for t in toks:
            by_value[key(t.get("text", ""))].append((eng, t))

    rows, cnt = [], collections.Counter()
    for s in singles:
        sb = s.get("bbox") or [0, 0, 0, 0]
        sk = key(s["token"])
        owner = (s.get("sources") or ["?"])[0]
        near = []
        for eng, toks in engines.items():
            if eng == owner:
                continue
            for t in toks:
                tb = t.get("bbox")
                if zero(tb):
                    # 零框读数：只能比"值"，不能比"位置"
                    if key(t.get("text", "")) == sk:
                        near.append((eng, t, "同值但零框（未落地）", 0.0, True))
                    continue
                ov = iou(sb, tb)
                # 双向包含：L2-a 按行出框（大框套多个 L1 词框），只判一个方向会漏
                inside = center_in(tb, sb) or center_in(sb, tb)
                if ov >= IOU_MIN or inside:
                    same = key(t.get("text", "")) == sk
                    near.append((eng, t, "同值" if same else "异值", ov, False))
        same_pos = [n for n in near if n[2] == "同值"]
        diff_pos = [n for n in near if n[2] == "异值"]
        zero_same = [n for n in near if n[4]]
        # 同页同值、但不在邻域：按"中心距"再分档，判断是阈值挡掉还是真在不同处
        far = []
        for eng, t in by_value.get(sk, []):
            if eng == owner or zero(t.get("bbox")):
                continue
            ov = iou(sb, t["bbox"])
            if ov >= IOU_MIN or center_in(t["bbox"], sb) or center_in(sb, t["bbox"]):
                continue                      # 已计入 near
            cx1 = (float(sb[0]) + float(sb[2])) / 2.0
            cy1 = (float(sb[1]) + float(sb[3])) / 2.0
            cx2 = (float(t["bbox"][0]) + float(t["bbox"][2])) / 2.0
            cy2 = (float(t["bbox"][1]) + float(t["bbox"][3])) / 2.0
            far.append((eng, t, "同值他处", ov, ((cx1 - cx2) ** 2 + (cy1 - cy2) ** 2) ** 0.5))
        near_d = min((f[4] for f in far), default=None)
        if same_pos:
            cat = "C 同位置同值却没聚到一簇"
        elif diff_pos:
            cat = "B 同位置异值（读到了但读法不同）"
        elif zero_same:
            cat = "D 同值但另一家零框（接地/配对失败）"
        elif far and near_d is not None and near_d <= 60:
            cat = "F 同值、位置很近但 IoU<阈值（阈值挡掉）"
            near = near + far
        elif far:
            cat = "E 同页同值但位置很远（另一处出现/拆分）"
            near = near + far
        else:
            cat = "A 无邻域读数（真漏读）"
        cnt[cat] += 1
        rows.append({
            "item": s.get("id"), "token": s["token"], "status": s.get("status"),
            "owner": owner, "bbox": sb, "cat": cat,
            "near": [{"engine": n[0], "text": n[1].get("text"), "bbox": n[1].get("bbox"),
                      "kind": n[2], "iou": round(n[3], 3)} for n in near[:4]],
        })

    return {"contract": contract_path, "page": page, "n_items": len(items),
            "n_single": len(singles), "n_unknown": len(unknown),
            "counts": dict(cnt), "rows": rows,
            "engines": {e: len(t) for e, t in engines.items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contract", required=True)
    ap.add_argument("--page", type=int, default=None)
    ap.add_argument("--json", default=None, help="逐条明细写到该文件")
    ap.add_argument("--show", type=int, default=3, help="每类样例条数")
    a = ap.parse_args()

    r = analyse(a.contract, a.page)
    if not r:
        print("无条目")
        return 1
    print("需求契约：%s" % r["contract"])
    print("条目 %d ｜ SINGLE %d ｜ UNKNOWN %d ｜ 原始读数 %s"
          % (r["n_items"], r["n_single"], r["n_unknown"], r["engines"]))
    print()
    for k in sorted(r["counts"], key=lambda x: -r["counts"][x]):
        print("  %-32s %4d  (%.1f%%)" % (k, r["counts"][k],
                                         100.0 * r["counts"][k] / max(1, r["n_single"])))
    print()
    for k in sorted(r["counts"], key=lambda x: -r["counts"][x]):
        ex = [x for x in r["rows"] if x["cat"] == k][:a.show]
        if not ex:
            continue
        print("== %s" % k)
        for x in ex:
            print("   %s %-22r owner=%s bbox=%s" % (x["item"], x["token"], x["owner"], x["bbox"]))
            for n in x["near"]:
                print("       ← %-11s %-22r iou=%.2f %s bbox=%s"
                      % (n["engine"], n["text"], n["iou"], n["kind"], n["bbox"]))
    if a.json:
        json.dump(r, open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("\n明细：%s" % a.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
