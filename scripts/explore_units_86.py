# -*- coding: utf-8 -*-
"""探索：86 条待人工，用「语义单元整体截图 + 整体读」过一遍，看能解决多少。

## 用户要求（2026-12-14）

> 「86 条你全检查完，用整体语义去理解图，对应你以后要整体上下文截图全过一遍，
>  看看我们当前机制的探索情况。」

## 与前几次的区别

| 之前 | 这次 |
|---|---|
| 按**单条 item** 的 bbox 截图（±20px 紧裁 / ±150px 固定上下文） | 按**语义单元**的联合 bbox 截图（尺寸行+形位框+说明整体） |
| 逐条问「这个 token 是什么」 | 整体问「这一块写的是什么」 |
| 结果：36%/42% 能读出 | 目标：看整体读能不能把碎片拼成完整语义 |

## 流程

1. 全量 items 聚类成语义单元（`src/semantic_unit.build_units`）
2. 找出含待人工条目的单元（一个单元可能含多条）
3. 每个单元按**联合 bbox + pad** 截一张图，放大 2×
4. 批量喂 qwen_l2b，一个单元只问一次
5. 用知识库解释整体读数；对照单元内待人工条目的 token
6. 输出：解决 / 部分 / 未解决

**只探索，不改契约、不给"合格"结论。**

用法：python scripts/explore_units_86.py [--engine qwen_l2b] [--pad 40]
"""
import argparse
import csv
import glob
import json
import os
import re
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, os.path.join(ROOT, "src"))

import semantic_unit as SU   # noqa: E402

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT = os.path.join(ROOT, "out", "explore_units_86")
PROMPT = "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。"


def nums(s):
    return re.findall(r"\d+(?:\.\d+)?", s or "")


def has_sub(seq, sub):
    if not sub:
        return False
    n = len(sub)
    return any(seq[i:i + n] == sub for i in range(len(seq) - n + 1))


def load_review():
    """86 条标注待人工：(需求, id) → 类别"""
    p = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14", "总览.csv")
    rev = {}
    for r in csv.DictReader(open(p, encoding="utf-8-sig")):
        for iid in r["ID"].split("+"):
            rev[(r["需求"], iid)] = r["类别"]
    return rev


def auto_zoom_pad(bbox):
    """按 bbox 尺寸自适应放大与留白。

    ## 为什么

    实测 `2 M50 I0086` 的 bbox 只有 **15×12 px**（一个数字），pad 40 之后
    画面 190×184 里 92% 是空白，字缩成中间一个小点 —— VLM 直接答"没有文字"。
    这不是定位错（截图里非白 10%，确实有墨迹），是**喂图方式不对**：
    小字要放大，大块要上下文，一套参数不能通吃。

    规则（300dpi 基准）：
      高 < 30px  → zoom 6，pad = bbox 的 3 倍（小字特写）
      高 < 60px  → zoom 4，pad = bbox 的 2 倍
      其它       → zoom 2，pad 40（标注块整体）
    """
    w = max(1, bbox[2] - bbox[0])
    h = max(1, bbox[3] - bbox[1])
    # pad 必须有上限：`max(w,h)*2` 对大 bbox 会炸成 3720×3172（实测 761 I0026）
    if h < 30:
        return min(max(w, h) * 3, 100), 6.0
    if h < 60:
        return min(max(w, h) * 2, 80), 4.0
    return 40, 2.0


def render_unit(src, page_no, bbox, out_path, page_size=(3507, 2480), pad=40, zoom=2.0):
    """按语义单元联合 bbox 截图（300dpi × zoom）。"""
    import pymupdf
    doc = pymupdf.open(src)
    if page_no - 1 >= doc.page_count:
        return False
    page = doc[page_no - 1]
    k = 72.0 / 300.0
    x0, y0, x1, y1 = bbox
    rect = pymupdf.Rect((x0 - pad) * k, (y0 - pad) * k,
                        (x1 + pad) * k, (y1 + pad) * k) & page.rect
    if rect.is_empty or rect.width < 3 or rect.height < 3:
        return False
    pix = page.get_pixmap(clip=rect, dpi=int(300 * zoom))
    pix.save(out_path)
    return True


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="qwen_l2b")
    ap.add_argument("--pad", type=int, default=0, help="0=按 bbox 自适应")
    ap.add_argument("--zoom", type=float, default=0, help="0=按 bbox 自适应")
    a = ap.parse_args()

    rev = load_review()
    print("待人工 %d 条" % len(rev))

    # 1) 逐需求聚类，找含待人工的单元
    units = []
    for cp in sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json"))):
        d = json.load(open(cp, encoding="utf-8"))
        ctr = os.path.dirname(cp)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr)))
        items = d.get("items") or []
        if not items:
            continue
        src = find_src(req, ctr)
        if not src:
            continue
        c0 = (items[0].get("coord") or {})
        psize = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))
        for u in SU.build_units(items):
            ids = [it.get("id") for it in u["members"]]
            rv = [(i, rev[(req, i)]) for i in ids if (req, i) in rev]
            if not rv:
                continue
            units.append({"req": req, "ctr": ctr, "src": src, "unit": u,
                          "review": rv, "page_size": psize,
                          "page": u["members"][0].get("page") or 1})

    n_rev_in = sum(len(u["review"]) for u in units)
    print("落在 %d 个语义单元里（覆盖待人工 %d 条次）" % (len(units), n_rev_in))

    # 2) 截图
    os.makedirs(OUT, exist_ok=True)
    jobs = []
    for i, u in enumerate(units):
        p = os.path.join(OUT, "u%03d.png" % i)
        if a.pad and a.zoom:      # 显式给了就照给的
            pad, zoom = a.pad, a.zoom
        else:
            pad, zoom = auto_zoom_pad(u["unit"]["bbox"])
        u["pad"], u["zoom"] = pad, zoom
        if render_unit(u["src"], u["page"], u["unit"]["bbox"], p,
                       u["page_size"], pad=pad, zoom=zoom):
            jobs.append((i, p))
    print("生成单元截图 %d 张" % len(jobs))

    # 3) 批量推理（一次加载跑完）
    import gpu_lease
    outs = gpu_lease.run_batch(
        a.engine,
        [{"image": p, "prompt": PROMPT, "max_tokens": 180} for _i, p in jobs])
    by = {i: (o.get("text") or "").strip().replace("\n", " ") for (i, _p), o in zip(jobs, outs)}

    # 4) 对照
    import kb
    k = kb.get_kb()
    from collections import Counter
    stat = Counter()
    rows = []
    print("\n%-4s %-12s %-5s %-40s %s" % ("#", "需求", "条数", "整体读数", "解释"))
    print("-" * 120)
    for i, u in enumerate(units):
        read = by.get(i, "")
        # 用**整体读数**解释（不是拿契约碎片拼）
        unit_x = SU.explain_unit(u["unit"], k, read_text=read)
        rv_ids = [x[0] for x in u["review"]]
        # 判据（改）：不给碎片 token 去匹配整体读数 —— 碎片本身就是错的
        # （`8-.80.2` vs 读数 `38-∅5.8±0.2`，数字天然对不上）。
        # 改看：整体读数能不能解释出**完整语义**（有尺寸或形位框），且非"读不出"。
        no_read = (not read) or bool(re.search(r"没有文字|无文字|没写|无任何", read))
        unit_x2 = unit_x
        if no_read:
            verdict = "未解决"
            got = 0
        elif unit_x2.get("complete"):
            # 完整语义：有尺寸 + （有公差或形位框）→ 解决；只有尺寸 → 部分
            has_tol = bool(re.search(r"±|\+\s*\d", read)) or bool(unit_x2.get("frame"))
            if has_tol:
                verdict = "解决"
                got = len(rv_ids)
            else:
                verdict = "部分"
                got = max(1, len(rv_ids) // 2)
        else:
            verdict = "部分"
            got = 0
        miss = [] if verdict == "解决" else [t for t in
                                             [(m.get("token") or "") for m in u["unit"]["members"]
                                              if m.get("id") in rv_ids]]
        stat[verdict] += 1
        print("%-4d %-12s %-5d %-40s %s" % (
            i, u["req"][:10], len(rv_ids), read[:38], unit_x["explain"][:52]))
        rows.append({"idx": i, "req": u["req"], "ids": rv_ids,
                     "cats": [x[1] for x in u["review"]],
                     "tokens": [(m.get("token") or "") for m in u["unit"]["members"]],
                     "read": read, "unit_kind": unit_x["kind"],
                     "unit_explain": unit_x["explain"],
                     "got": got, "miss": miss, "verdict": verdict,
                     "bbox": u["unit"]["bbox"]})

    print("\n=== 汇总（%d 个单元）===" % len(units))
    for kk in ("解决", "部分", "未解决"):
        print("  %-4s %d" % (kk, stat[kk]))
    n_solved_items = sum(r["got"] for r in rows if r["verdict"] == "解决")
    print("\n  按条数：%d 条待人工里，%d 条被整体读覆盖（%.0f%%）" % (
        len(rev), n_solved_items, n_solved_items / len(rev) * 100))

    rp = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "explore_units_86.json")
    json.dump({"engine": a.engine, "prompt": PROMPT, "n_units": len(units),
               "n_review": len(rev), "n_solved_items": n_solved_items,
               "stat": dict(stat), "rows": rows},
              open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n报告：%s" % rp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
