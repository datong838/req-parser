# -*- coding: utf-8 -*-
"""engine_number_truth.py — 引擎数值准确率（**同图同位置**，文本层作真值）

## 为什么重做

上一版（`engine_number_audit.py`，2026-12-08 17:10）拿"交付结果图"的几何尺寸
去比"客户图"的引擎读数——**张冠李戴**：客户图上 `安装孔，标记为'b'，共9处` 的 9
是数量，被当成"尺寸读数 9.0"去和交付图的槽宽 `8.6±0.08` 配对。那份结论作废。

本版换掉整个口径：**只在同一张图上比**。

    客户图 PDF 的文本层（矢量码点，精确）  = 真值
    同位置的 OCR 引擎读数（paddle / hunyuan）= 待验

两边坐标同一空间（page_px@300），位置重叠就一定是"同一个标注"，不存在张冠李戴。

## 为什么 teleocr 不参与

`reads_raw` 落盘时 L3 的 bbox 全是 `[0,0,0,0]`（它只有分区级位置），无法做位置配对。
强行靠文本匹配会退化成 v1 的老问题，所以**标 N/A 而不是凑一个数字**。

## 判据

- **配对**：OCR token 的中心落入某个 pdf_text token 的框内，或两者框重叠。
  一个 OCR token 可能对应多个 pdf_text token（文本层是 span 级、更碎）→ 拼接后再比。
- **取主数值**：两边都取"第一个数"（剥掉 `±`/`~` 之后的公差与区间端点），
  避免拿公差值去比尺寸。
- **正确**：OCR 的主数值出现在该位置 pdf_text 的数值集合里（容差 0.01）。
- **错误分类**：
  - `digits`  —— 位数/小数点错（`8.6` vs `86`、`50.95` vs `5095`）
  - `value`   —— 数值不同但量级一致（`8.6` vs `8.3`）
  - `miss`    —— 该位置文本层有数字、OCR token 里没有数字

输出：每引擎 × 每页的配对数、正确数、错误明细；全批次汇总。
"""
import argparse
import glob
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import crosscheck  # noqa: E402

_RE_NUM = re.compile(r"\d+(?:\.\d+)?")
_GEOM_ENGINES = ("paddle_l1", "hunyuan_l2")      # 有原生坐标的 OCR 引擎


def _inside(pt, box):
    return box[0] <= pt[0] <= box[2] and box[1] <= pt[1] <= box[3]


def _center(b):
    return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)


def _overlap(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return x1 > x0 and y1 > y0


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    ua = ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)
    return inter / max(1e-6, ua)


def _size_ok(a, b):
    ha = max(1.0, a[3] - a[1])
    hb = max(1.0, b[3] - b[1])
    return min(ha, hb) / max(ha, hb) >= 0.55


def _text_similar(t_text, tr_text):
    import difflib
    a = re.sub(r"\s+", "", (t_text or ""))
    b = re.sub(r"\s+", "", (tr_text or ""))
    if not a or not b:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.34


def _same_thing(t_bbox, t_text, tr):
    """两个框是否在说"同一个标注"。

    光靠"框重叠"不够：图纸密集区里 `V3±0.1`（孔标记）和序号 `17` 的框会互相压住，
    按重叠配对就会拿 `V3±0.1` 去比 `17`——**同图内的张冠李戴**（实测 L97 p2 有 6 例）。
    所以要求：框高度重合（IoU≥0.45 或 中心落入且尺寸相近）**且**文本有相似性。
    """
    tb = tr.get("bbox")
    if not _overlap(t_bbox, tr.get("bbox")):
        return False
    iou = _iou(t_bbox, tb)
    c_in = _inside(_center(t_bbox), tb)
    ha = max(1.0, t_bbox[3] - t_bbox[1])
    hb = max(1.0, tb[3] - tb[1])
    size_ratio = min(ha, hb) / max(ha, hb)
    if not (iou >= 0.45 or (c_in and size_ratio >= 0.55)):
        return False
    import difflib
    a = re.sub(r"\s+", "", (t_text or ""))
    b = re.sub(r"\s+", "", (tr.get("text") or ""))
    if not a or not b:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.34


def prime_number(text):
    """取"主尺寸数值"：剥掉 ± / ~ 之后的部分，再取第一个数。"""
    s = (text or "").strip()
    for sep in ("±", "~", "～"):
        i = s.find(sep)
        if i > 0:
            s = s[:i]
    m = _RE_NUM.search(s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def all_numbers(text):
    out = []
    for m in _RE_NUM.finditer((text or "")):
        try:
            out.append(float(m.group(0)))
        except ValueError:
            pass
    return out


def is_dim_box(text):
    """这个 token 是否在说"尺寸"（域判据 + 形态兜底）。"""
    t = (text or "").strip()
    if not t:
        return False
    if crosscheck.domain_of(t) == "dimension":
        return True
    if any(ch in t for ch in "φΦØø∅±"):
        return True
    # 日期/标准号不是尺寸：`2026.10.20`、`GB/T 23263-2009`
    if re.fullmatch(r"\d{2,4}\.\d{1,2}\.\d{1,2}", t) or re.search(r"GB/?T?\s*\d", t):
        return False
    return re.search(r"\d\.\d", t) is not None


def audit_page(raw):
    """一页的 raw 读数 → {engine: {pairs, ok, wrong:[...], miss}}。"""
    engs = raw.get("engines") or {}
    truth_toks = [t for t in (engs.get("pdf_text") or [])
                  if (t.get("bbox") or [0, 0, 0, 0]) != [0.0, 0.0, 0.0, 0.0]]
    if not truth_toks:
        return {}, 0
    res = {}
    for eng in _GEOM_ENGINES:
        toks = [t for t in (engs.get(eng) or [])
                if (t.get("bbox") or [0, 0, 0, 0]) != [0.0, 0.0, 0.0, 0.0]
                and is_dim_box(t.get("text"))]
        used_truth = set()
        pairs, ok, wrong, miss, ambiguous = 0, 0, [], 0, 0
        conflicts = []
        for t in toks:
            b = t["bbox"]
            c = _center(b)
            hits = []
            for i, tr in enumerate(truth_toks):
                tb = tr["bbox"]
                if _overlap(b, tb) and (_iou(b, tb) >= 0.45
                                        or (_inside(c, tb) and _size_ok(b, tb))):
                    hits.append((i, tr))
            if not hits:
                continue                       # 该位置文本层没有东西 → 无真值，跳过
            if len(hits) > 1:
                # 与多个文本层 token 重叠 → **配对有歧义**（OCR 的框常把相邻标注一起框住：
                # 实测 paddle 在 L97 p2 把 `15/16/17/26/27` 这些序号一起圈进尺寸框），
                # 这种不算数值错，单独记，不进准确率分母。
                ambiguous += 1
                for i, _tr in hits:
                    used_truth.add(i)
                continue
            for i, _tr in hits:
                used_truth.add(i)
            truth_text = " ".join(tr.get("text") or "" for _i, tr in hits)
            tv = all_numbers(truth_text)
            if not tv:
                continue                       # 文本层这里没有数字 → 不比
            if not all(_text_similar(t.get("text"), tr.get("text")) for _i, tr in hits):
                # 几何重合但文本不像 → 可能是**真误读**（`5±0.15` 被读成 `50.15`），
                # 也可能是两个标注的框互相压住。不猜，单独列出来人工判读，
                # 既不放进"准确率"（避免用答案筛样本），也不当作"读错"。
                conflicts.append({"read": t.get("text"), "truth": truth_text.strip()[:40],
                                  "nums": tv[:4], "bbox": [round(x) for x in b]})
                continue
            pairs += 1
            v = prime_number(t.get("text"))
            if v is None:
                miss += 1
                wrong.append({"kind": "miss", "read": t.get("text"),
                              "truth": truth_text.strip()[:40],
                              "bbox": [round(x) for x in b]})
                continue
            if any(abs(v - x) < 0.011 for x in tv):
                ok += 1
            else:
                # 位数级差异：把小数点抹掉后相等
                def digits(x):
                    return str(x).replace(".", "").lstrip("0")
                kind = "digits" if any(digits(v) == digits(x) for x in tv) else "value"
                wrong.append({"kind": kind, "read": t.get("text"),
                              "read_num": v, "truth": truth_text.strip()[:40],
                              "truth_nums": tv[:4],
                              "bbox": [round(x) for x in b]})
        # 文本层有数字、但该引擎在那个位置根本没有 token → 记"未覆盖"
        uncovered = 0
        for i, tr in enumerate(truth_toks):
            if i in used_truth:
                continue
            if not all_numbers(tr.get("text")):
                continue
            tb = tr["bbox"]
            if any(_overlap(tb, t["bbox"]) for t in toks):
                continue
            uncovered += 1
        if pairs or uncovered:
            res[eng] = {"pairs": pairs, "ok": ok, "wrong": wrong,
                        "miss_nonnum": miss, "truth_uncovered": uncovered,
                        "ambiguous": ambiguous, "text_conflicts": conflicts}
    return res, len(truth_toks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parse", required=True, help="需求客户图纸目录")
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "engine_number_truth.json"))
    a = ap.parse_args()

    files = sorted(glob.glob(os.path.join(a.parse, "*", "解析", "**", "reads_raw_p*.json"),
                             recursive=True))
    print("口径：同一张图上，文本层（矢量码点）为真值，按**位置重叠**配对；"
          "teleocr_l3 无坐标不参与\n")
    print("%-14s %-6s %-12s %6s %6s %6s %8s" %
          ("需求", "页", "引擎", "配对", "正确", "错误", "文本层未覆盖"))
    report = {}
    agg = {}
    for f in files:
        parts = os.path.normpath(f).split(os.sep)
        # .../<需求>/解析/<stem>/p1/reads_raw_p1.json
        req = parts[-5] if len(parts) >= 5 else "?"
        page = os.path.basename(os.path.dirname(f)).replace("reads_raw_", "").replace(".json", "")
        raw = json.load(io.open(f, encoding="utf-8"))
        if not any((raw.get("engines") or {}).get(e) for e in _GEOM_ENGINES):
            continue                        # 直读页没跑 OCR，不参与（否则"未覆盖"虚高）
        res, n_truth = audit_page(raw)
        if not res:
            continue
        report.setdefault(req, {})[page] = {"n_truth": n_truth, "engines": res}
        for eng, r in res.items():
            A = agg.setdefault(eng, {"pairs": 0, "ok": 0, "wrong": 0, "unc": 0, "amb": 0})
            A["pairs"] += r["pairs"]
            A["ok"] += r["ok"]
            A["wrong"] += len(r["wrong"])
            A["unc"] += r["truth_uncovered"]
            A["amb"] += r.get("ambiguous", 0)
            A["conf"] = A.get("conf", 0) + len(r.get("text_conflicts") or [])
            print("%-14s %-6s %-12s %6d %6d %6d %8d" %
                  (req[:14], page, eng, r["pairs"], r["ok"], len(r["wrong"]),
                   r["truth_uncovered"]))

    print("\n=== 全批次汇总 ===")
    for eng, A in sorted(agg.items(), key=lambda kv: -(kv[1]["ok"] / max(1, kv[1]["pairs"]))):
        acc = A["ok"] / max(1, A["pairs"])
        print("  %-12s 唯一配对 %4d ｜ 数值正确 %4d（%.1f%%）｜ 数值错 %3d ｜ 配对歧义 %3d ｜ "
              "文本冲突（待判读） %3d ｜ 未覆盖 %d"
              % (eng, A["pairs"], A["ok"], acc * 100, A["wrong"], A["amb"],
                 A.get("conf", 0), A["unc"]))

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with io.open(a.out, "w", encoding="utf-8") as fo:
        json.dump({"summary": agg, "by_req": report}, fo, ensure_ascii=False, indent=1)
    print("\n写入 %s" % a.out)


if __name__ == "__main__":
    sys.exit(main())
