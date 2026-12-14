# -*- coding: utf-8 -*-
"""逐块探准：每个语义单元试多个截图变体，选读出最完整的那个再下手。

## 用户追问（2026-12-14）

> 「bbox 尺寸自适应是按照具体的上下游语义块识别、对每个都先探准自适应的尺寸后才下手，对吧？」

**当时不是。** 我去的是按 bbox 高度分三档的固定规则（h<30→zoom6、h<60→zoom4、其余 zoom2），
是我拍的，没验证过每块到底哪个参数读得最好。这正是 D-13 那条教训的反面：
M50 的 Ø 被吞时，探针证明是**喂图方式**问题而非模型能力 —— 结论要靠探针拿，不能靠猜。

## 本脚本做什么

对每个语义单元，跑 4 个截图变体，每个都真读一次，然后按「读出内容的完整度」打分选最优：

    V1 紧+中倍    pad=30        zoom=2
    V2 中+高倍    pad=60        zoom=3
    V3 特写       pad=bbox×1    zoom=5
    V4 宽+低倍    pad=bbox×2    zoom=1.5

打分（只看读出内容的**信息量**，不判断对错）：

    0 分：读成"没有文字/无"
    有效数值段（连着公差/符号的）×2  +  公差符号 ±/± ×3  +  形位框特征 ×5  +  字符数/20

输出每个单元的最优变体，以及"固定规则 vs 逐块探准"的效果差。

用法：python scripts/probe_unit_best.py [--engine qwen_l2b] [--variants 4]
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

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT = os.path.join(ROOT, "out", "probe_unit_best")
PROMPT = "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。"
NOPAT = re.compile(r"没有文字|无文字|图中没有|无任何|没写")

# (名字, pad 模式, 倍数/pad值, zoom)
VARIANTS = [
    ("V1_tight_mid", "abs", 30, 2.0),
    ("V2_mid_high", "abs", 60, 3.0),
    ("V3_closeup", "mul", 1.0, 5.0),
    ("V4_wide_low", "mul", 2.0, 1.5),
]


def score(read):
    """读出内容的完整度评分（只看信息量，不判对错）。"""
    if not read or NOPAT.search(read):
        return 0.0
    dims = re.findall(r"[⌀∅φΦØR]?\s*\d+(?:\.\d+)?(?:\s*±\s*\d+(?:\.\d+)?)?", read)
    dims = [d for d in dims if re.search(r"\d", d)]
    tols = len(re.findall(r"±", read))
    frame_like = 1 if re.search(r"\d(?:\.\d+)?\s*[MLR]?\s*(?:[A-Z]\s*[ML]?\s*){2,}", read) else 0
    # 基础 1 分：只要读出了东西（哪怕单个字母/数字）就算有信息。
    # 原来从 0 起算，`C` 这种单字符被judge成 0 分，和"没有文字"混为一谈（实测 G68 I0036）。
    base = 1.0
    return base + len(dims) * 2 + tols * 3 + frame_like * 5 + min(len(read), 200) / 50.0


def load_review():
    import csv
    p = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14", "总览.csv")
    rev = {}
    for r in csv.DictReader(open(p, encoding="utf-8-sig")):
        for iid in r["ID"].split("+"):
            rev[(r["需求"], iid)] = r["类别"]
    return rev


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


MAX_SIDE = 1800      # 单图最大边长：超过就降 zoom（zoom 5 × 400px bbox = 4000px，推理慢到不可用）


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
    # 降 zoom 保证单边不超 MAX_SIDE
    est = max(r.width, r.height) * 300 / 72.0 * zoom
    if est > MAX_SIDE:
        zoom = max(1.0, zoom * MAX_SIDE / est)
    page.get_pixmap(clip=r, dpi=int(300 * zoom)).save(out_path)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="qwen_l2b")
    ap.add_argument("--variants", type=int, default=4)
    ap.add_argument("--all", action="store_true", help="全量（不只 部分/未解决）")
    ap.add_argument("--only-bad", action="store_true",
                    help="只探「部分/未解决」的单元（已解决的不必调参，省时间）")
    a = ap.parse_args()

    rev = load_review()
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
        for u in SU.build_units(items):
            ids = [it.get("id") for it in u["members"]]
            rv = [i for i in ids if (req, i) in rev]
            if rv:
                units.append({"req": req, "src": src, "unit": u, "rv": rv,
                              "page": u["members"][0].get("page") or 1})
    # 只探需要调的：上一轮判定为「部分」或「未解决」的单元。
    # 已解决的不需要再试参数 —— 364 张图要跑十几分钟，没必要。
    if a.only_bad:
        prev = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "explore_units_86.json")
        if os.path.exists(prev):
            bad = {r["idx"] for r in json.load(open(prev, encoding="utf-8"))["rows"]
                   if r["verdict"] != "解决"}
            units = [u for i, u in enumerate(units) if i in bad]
            print("只探「部分/未解决」的 %d 个单元" % len(units))
    print("含待人工的单元 %d 个" % len(units))

    os.makedirs(OUT, exist_ok=True)
    jobs = []
    for i, u in enumerate(units):
        b = u["unit"]["bbox"]
        w, h = max(1, b[2] - b[0]), max(1, b[3] - b[1])
        for tag, mode, val, zoom in VARIANTS[:a.variants]:
            pad = val if mode == "abs" else min(max(w, h) * val, 300)
            p = os.path.join(OUT, "u%03d_%s.png" % (i, tag))
            if render(u["src"], u["page"], b, p, pad, zoom):
                jobs.append((i, tag, p, pad, zoom))
    print("生成变体截图 %d 张（%d 单元 × %d 变体）" % (len(jobs), len(units), a.variants))

    import gpu_lease
    print("  开始推理 %d 张（一次加载跑完，约 %.0f 秒）" % (len(jobs), len(jobs) * 2.7),
          flush=True)
    outs = gpu_lease.run_batch(
        a.engine,
        [{"image": p, "prompt": PROMPT, "max_tokens": 180} for _i, _t, p, _pd, _z in jobs])
    by = {}
    for (i, tag, _p, pad, zoom), o in zip(jobs, outs):
        txt = (o.get("text") or "").strip().replace("\n", " ")
        by.setdefault(i, {})[tag] = {"read": txt, "score": score(txt),
                                     "pad": pad, "zoom": zoom}

    import kb
    k = kb.get_kb()
    rows = []
    win = {}
    print("\n%-4s %-12s %s" % ("#", "需求", "各变体得分（最优打 ★）"))
    print("-" * 100)
    for i, u in enumerate(units):
        vs = by.get(i) or {}
        if not vs:
            continue
        best_tag = max(vs, key=lambda t: vs[t]["score"])
        win[best_tag] = win.get(best_tag, 0) + 1
        line = "  ".join("%s:%.0f%s" % (t.split("_")[0], v["score"],
                                        "★" if t == best_tag else " ") for t, v in vs.items())
        print("%-4d %-12s %s" % (i, u["req"][:10], line))
        bv = vs[best_tag]
        expl = SU.explain_unit(u["unit"], k, read_text=bv["read"])
        rows.append({"idx": i, "req": u["req"], "ids": u["rv"],
                     "variants": {t: {"score": round(v["score"], 1), "read": v["read"],
                                      "pad": v["pad"], "zoom": v["zoom"]}
                                  for t, v in vs.items()},
                     "best": best_tag, "best_read": bv["read"],
                     "best_explain": expl["explain"], "best_kind": expl["kind"]})

    print("\n=== 最优变体分布 ===")
    for tag, n in sorted(win.items(), key=lambda x: -x[1]):
        print("  %-14s %d 个单元" % (tag, n))

    # 固定规则（旧）vs 逐块探准（新）
    fixed = sum(1 for r in rows
                if r["variants"].get("V1_tight_mid", {}).get("score", 0) > 0
                or r["variants"].get("V2_mid_high", {}).get("score", 0) > 0)
    probed = sum(1 for r in rows
                 if max(v["score"] for v in r["variants"].values()) > 0)
    print("\n=== 探准 vs 不探准 ===")
    print("  至少一个变体读出内容: %d / %d" % (probed, len(rows)))
    print("  固定三档规则能读出的: %d / %d" % (fixed, len(rows)))
    print("  逐块探准额外救回: %d 个单元" % (probed - fixed))

    rp = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "probe_unit_best.json")
    json.dump({"engine": a.engine, "prompt": PROMPT,
               "variants": [{"tag": t, "mode": m, "val": v, "zoom": z}
                            for t, m, v, z in VARIANTS[:a.variants]],
               "n_units": len(rows), "win": win,
               "probed": probed, "fixed": fixed, "rows": rows},
              open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n报告：%s" % rp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
