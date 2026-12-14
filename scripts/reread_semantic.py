# -*- coding: utf-8 -*-
"""语义单元对照重读：紧裁剪 vs 语义单元（本条 + 邻居），看 VLM 能否读全。

## 用户的判断（2026-12-14）

「如果按语义单元取范围、完整截图，我们的 VLM 一定可以读出来。
国标符号拆解完成了，有整体表达的意思，是秒懂的 —— 它是一个完整的语义，
你不要拆得七零八落。」

这跟 D-13/D-16 是同一个道理：M50 的 Ø 当年被吞，不是模型不行，是**整页大 zone 喂太挤**。
这次是反方向：**裁得太紧**，把 `▽1` 和 `650.6±0.4` 拆成两张图，VLM 就看不出
那个 `1` 是焊接符号里的序号。

## 本脚本做什么

对每一条待人工，渲染**两个版本**喂同一个引擎：

  A 紧裁剪    bbox + 20px        （复现"拆碎"：只有那个 `1`）
  B 语义单元  本条 ∪ 邻居 + 40px  （把 `▽1 650.6±0.4` 整个给它）

然后比对：B 的读数是否比 A 更完整（是否包含邻居的数值、是否包含符号）。

**只读诊断，不改契约**。上线要走 D-10 三关。

用法：
  python scripts/reread_semantic.py --limit 5          # 先看 5 条
  python scripts/reread_semantic.py                    # 全部 86 条
  python scripts/reread_semantic.py --engine qwen_l2b
"""
import argparse
import json
import glob
import os
import re
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT_DIR = os.path.join(ROOT, "out", "reread_semantic")

# D-03：不许带模板。只描述"做什么"，不给"填什么"的样式。
PROMPT = "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。"


def nums(s):
    return re.findall(r"\d+(?:\.\d+)?", s or "")


def has_sub(seq, sub):
    """sub 是否为 seq 的连续子序列（D-27 定的口径）。"""
    if not sub:
        return False
    n = len(sub)
    return any(seq[i:i + n] == sub for i in range(len(seq) - n + 1))


def load_items():
    """返回 [(需求, 契约目录, 原始PDF, item, items全表)]"""
    out = []
    for p in sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        ctr = os.path.dirname(p)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr)))
        stem = os.path.basename(ctr)
        src = None
        for ext in (".pdf", ".PDF"):
            q = os.path.join(DEMAND_ROOT, req, stem + ext)
            if os.path.exists(q):
                src = q
                break
        if not src:
            continue
        for it in d.get("review_queue") or []:
            out.append((req, ctr, src, it, d.get("items") or []))
    return out


def neighbors(items, bbox, radius=250, exclude_id=None, k=2):
    if not bbox or bbox == [0, 0, 0, 0]:
        return []
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    cand = []
    for it in items:
        if it.get("id") == exclude_id:
            continue
        b = it.get("bbox") or [0, 0, 0, 0]
        if b == [0, 0, 0, 0]:
            continue
        dx, dy = abs((b[0] + b[2]) / 2 - cx), abs((b[1] + b[3]) / 2 - cy)
        if dx <= radius and dy <= radius * 0.6:
            cand.append((dx + dy, it))
    cand.sort(key=lambda x: x[0])
    return [it for _, it in cand[:k]]


def union(boxes):
    boxes = [b for b in boxes if b and len(b) == 4 and b != [0, 0, 0, 0]]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def render_crop(src, page_no, bbox, out_path, page_size=(3507, 2480), dpi=300, zoom=2.0):
    """渲染指定 bbox 区域到 png（dpi 控制基础分辨率，zoom 再放大）。"""
    import pymupdf
    doc = pymupdf.open(src)
    if page_no - 1 >= doc.page_count:
        return False
    page = doc[page_no - 1]
    k = 72.0 / 300.0
    rect = pymupdf.Rect(bbox[0] * k, bbox[1] * k, bbox[2] * k, bbox[3] * k) & page.rect
    if rect.is_empty or rect.width < 2 or rect.height < 2:
        return False
    pix = page.get_pixmap(clip=rect, dpi=int(dpi))
    pix.save(out_path)
    if zoom and zoom != 1.0:
        try:
            import cv2
            import numpy as np
            im = cv2.imdecode(np.fromfile(out_path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if im is not None:
                im = cv2.resize(im, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
                ok, buf = cv2.imencode(".png", im)
                if ok:
                    buf.tofile(out_path)
        except Exception:
            pass
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--engine", default="qwen_l2b")
    ap.add_argument("--pad", type=int, default=40)
    ap.add_argument("--zoom", type=float, default=2.0)
    a = ap.parse_args()

    allrows = load_items()
    if a.limit:
        allrows = allrows[:a.limit]
    print("待验证 %d 条，引擎 %s" % (len(allrows), a.engine))

    os.makedirs(OUT_DIR, exist_ok=True)
    jobs = []          # [(idx, tag, item, path)]
    for i, (req, ctr, src, it, items) in enumerate(allrows):
        b = it.get("bbox") or [0, 0, 0, 0]
        if b == [0, 0, 0, 0]:
            continue
        pg = it.get("page") or 1
        nb = neighbors(items, b, exclude_id=it.get("id"), k=2)
        unit = union([b] + [o.get("bbox") for o in nb]) or b

        # A 紧裁剪
        pa = os.path.join(OUT_DIR, "%03d_A_tight.png" % i)
        # B 语义单元
        pb = os.path.join(OUT_DIR, "%03d_B_unit.png" % i)
        okA = render_crop(src, pg, [b[0] - 20, b[1] - 20, b[2] + 20, b[3] + 20], pa, zoom=a.zoom)
        okB = render_crop(src, pg, [unit[0] - a.pad, unit[1] - a.pad,
                                    unit[2] + a.pad, unit[3] + a.pad], pb, zoom=a.zoom)
        if okA:
            jobs.append((i, "A", it, pa))
        if okB:
            jobs.append((i, "B", it, pb))

    print("生成裁剪 %d 张（A 紧裁剪 / B 语义单元）" % len(jobs))

    # 批量推理（一次加载跑完，D-02）
    import gpu_lease
    outs = gpu_lease.run_batch(
        a.engine,
        [{"image": p, "prompt": PROMPT, "max_tokens": 160} for _i, _t, _it, p in jobs])

    by = {}
    for (i, tag, it, _p), o in zip(jobs, outs):
        by.setdefault(i, {})[tag] = (o.get("text") or "").strip().replace("\n", " ")

    # 汇总
    report = []
    print("\n%-4s %-16s %-22s %-30s %-30s" % ("#", "契约token", "邻居", "A 紧裁剪读数", "B 语义单元读数"))
    print("-" * 120)
    n_b_better = n_a_ok = n_b_ok = 0
    for i, (req, ctr, src, it, items) in enumerate(allrows):
        if i not in by:
            continue
        tok = (it.get("token") or "").strip()
        nb = neighbors(items, it.get("bbox") or [0, 0, 0, 0], exclude_id=it.get("id"), k=2)
        nbdesc = "、".join((o.get("token") or "")[:8] for o in nb) or "—"
        A = by[i].get("A", "")
        B = by[i].get("B", "")
        # 判据：契约数字序列是否连续出现在读数里（D-27）
        tk = nums(tok)
        okA = has_sub(nums(A), tk)
        okB = has_sub(nums(B), tk)
        n_a_ok += 1 if okA else 0
        n_b_ok += 1 if okB else 0
        # B 更完整：B 里出现了邻居的数字，而 A 没有
        nb_nums = [x for o in nb for x in nums(o.get("token") or "")]
        b_richer = any(x in nums(B) for x in nb_nums) and not any(x in nums(A) for x in nb_nums)
        if b_richer:
            n_b_better += 1
        print("%-4d %-16s %-22s %-30s %-30s" % (i, tok[:16], nbdesc[:20], A[:28], B[:28]))
        report.append({"idx": i, "demand": req, "id": it.get("id"), "token": tok,
                       "neighbors": [o.get("token") for o in nb],
                       "A": A, "B": B, "A_ok": okA, "B_ok": okB, "B_richer": b_richer})

    print("\n=== 汇总（%d 条）===" % len(report))
    print("  契约数字在 A（紧裁剪）读数里出现: %d (%.0f%%)" % (n_a_ok, n_a_ok / len(report) * 100))
    print("  契约数字在 B（语义单元）读数里出现: %d (%.0f%%)" % (n_b_ok, n_b_ok / len(report) * 100))
    print("  B 比 A 多读出邻居内容（说明语义更完整）: %d" % n_b_better)

    rp = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "reread_semantic.json")
    os.makedirs(os.path.dirname(rp), exist_ok=True)
    json.dump({"engine": a.engine, "prompt": PROMPT, "n": len(report), "rows": report},
              open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n报告：%s" % rp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
