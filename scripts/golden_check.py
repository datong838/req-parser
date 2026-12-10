# -*- coding: utf-8 -*-
"""golden_check.py — 按"标注正确率"口径验收（100% = golden 每一条都收录且数值正确）。

为什么不用 text_recall：它的分母是 PDF 文本层，而 M50 这类图图形区的标注是
**曲线化**的（文本层 101 个 token 全是零件表/公差表/发行章），分母里没有一条
交付标注 → 恒 100%，测不出问题（2026-12-08 实测：指标全绿、真账 26%）。

口径（三条分开报，不合并成一个数）：
  RECALL   : golden 每一条，契约里有没有对应条目（有 = 收录）
  VALUE    : 收录了的，数值对不对（名义值/公差值）
  SHAPE    : 数值对的，形态要素齐不齐（Ø / 数量前缀 / 上下偏差 / 基准）

用法：
  python scripts/golden_check.py --golden "golden/2 M50.json" \
      --run "D:/work/.../2 M50/解析/36111A00939-0101A"
"""
import argparse
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

_NUM = re.compile(r"\d+(?:\.\d+)?")
_DIA = "φΦØø∅⌀"


def _f(v):
    try:
        return float(str(v).lstrip(_DIA))
    except (TypeError, ValueError):
        return None


def _norm_text(s):
    s = (s or "").strip()
    for a, b in (("～", "~"), ("－", "-"), ("—", "-"), ("–", "-"), ("　", "")):
        s = s.replace(a, b)
    s = "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in s)
    return re.sub(r"\s+", "", s)


def _page_name(dirname, it, is_file_level=False):
    """把产物结构映射成 golden 用的页名 `p1/p2`。

    交付实际是 `解析/<PDF名>/contract.json`（一件一份，page 是整数 1/2），
    而 golden 的页名是 `p1/p2`；老的 `run/p1/contract.json` 结构也得继续认。
    """
    if not is_file_level and re.match(r"^p\d+$", dirname or ""):
        return dirname
    v = it.get("page")
    try:
        return "p%d" % int(v)
    except (TypeError, ValueError):
        return str(v if v is not None else (dirname or "p1"))


def _iter_contracts(run_dir):
    """依次给出 (目录名, 是否单文件, 契约 doc)。

    两种结构都认：
      · `run/p1/contract.json`（历史 out/ 结构）
      · `run/<PDF名>/contract.json`（批次交付结构，一件一份，page 为整数）
      · `run/contract.json`（直接指到某个 run 目录）
    """
    for pg in sorted(os.listdir(run_dir)):
        f = os.path.join(run_dir, pg, "contract.json")
        if os.path.isfile(f):
            yield pg, False, json.load(open(f, encoding="utf-8"))
    f = os.path.join(run_dir, "contract.json")
    if os.path.isfile(f):
        yield None, True, json.load(open(f, encoding="utf-8"))


def _load_items(run_dir):
    """读该 run 下所有页的契约条目，合并成一张表（带 page 字段）。"""
    out = []
    for dirname, is_file, d in _iter_contracts(run_dir):
        for it in d.get("items") or []:
            b = it.get("bbox") or [0, 0, 0, 0]
            if not b or len(b) < 4 or b[2] <= b[0] or b[3] <= b[1]:
                continue
            out.append({"page": _page_name(dirname, it, is_file), "bbox": b,
                        "token": it.get("token") or "",
                        "dup_of": it.get("dup_of"),
                        "domain": it.get("domain"), "status": it.get("status"),
                        "dim": it.get("dimension") or {},
                        "l4": it.get("l4") or {},
                        "sources": it.get("sources") or [],
                        "cx": (b[0] + b[2]) / 2.0, "cy": (b[1] + b[3]) / 2.0})
    return out


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / max(1e-6, ua)


def _find(items, page, bbox, radius):
    """在指定页里找 golden 对应的契约条目（中心最近，且在 radius 内）。"""
    gx, gy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
    cands = []
    for it in items:
        if it["page"] != page:
            continue
        d = _dist((gx, gy), (it["cx"], it["cy"]))
        if d <= radius:
            cands.append((d, it))
    if not cands:
        return None, None
    cands.sort(key=lambda t: t[0])
    return cands[0][1], round(cands[0][0])


def _numbers_in(items):
    """把一组条目里的所有数值抓出来（含公差），用于"值在不在"的判断。"""
    vals = []
    for it in items:
        for m in _NUM.finditer(it["token"]):
            v = _f(m.group(0))
            if v is not None:
                vals.append(v)
        dim = it.get("dim") or {}
        v = _f(dim.get("nominal"))
        if v is not None:
            vals.append(v)
    return vals


def _has(seq, target, tol=1e-6):
    return any(abs(x - target) <= tol for x in seq)


def check_one(g, items, radius):
    page = g.get("page")
    bbox = g.get("bbox")
    # 公差表行距只有 44px（M50 p1 实测 2194/2238/2282/2321/2365），
    # 用通用半径 120 会整片错位（第 19 条匹配到第 21 行的值）。
    rad = min(radius, 26) if (g.get("kind") or "").startswith("tol_table_row") else radius
    near, d = _find(items, page, bbox, rad)
    rec = {"no": g["no"], "page": page, "text": g["text"], "kind": g.get("kind"),
           "bbox": bbox, "verdict": None, "detail": None}

    if near is None:
        rec["verdict"] = "MISS"
        rec["detail"] = "半径 %dpx 内没有契约条目" % radius
        return rec

    # 把 golden bbox 附近的条目**都收进来**（一条标注常被拆成 名义/±/前缀 多条）
    gx, gy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
    cluster = [it for it in items
               if it["page"] == page and _dist((gx, gy), (it["cx"], it["cy"])) <= rad]
    rec["near"] = [{"token": it["token"], "status": it["status"],
                    "domain": it["domain"]} for it in cluster[:6]]

    # ---- 0. 主条目：契约**真正交付**的那一条 ----
    # 不能拿 cluster 里"任意一条含该数值的 token"就算过：p2 #1 实测
    # 交付的是 `5+0.3`（9.5 被读成 5，错）和 `F299.5`（整串误读），
    # 但同处另有引擎读对了 `F 20 9.5+0.3 -0.1`（domain=other，不进交付），
    # 按 cluster 松散匹配会把这处判成 ✅ —— 那是假阳性。
    _kind0 = (g.get("kind") or "")
    if _kind0.startswith("tol_table_row"):
        # 公差表行是 `range` 域，本来就不是尺寸；有没有收录看 range 条目
        _rg = [it for it in cluster if it["domain"] == "range"
               or re.search(r"\d\s*[~～]\s*\d", it["token"]) or it["token"].strip() in ("5>", "0")]
        if _rg:
            rec["verdict"] = "OK"
            rec["detail"] = "range 条目 %r" % _rg[0]["token"]
        else:
            rec["verdict"] = "MISS"
            rec["detail"] = "该处没有 range 条目"
        return rec

    # 被标成"从"的条目（dup_of 非空）不参与主条目竞争——它们只是同处的污染读数
    _dims = [it for it in cluster
             if it["domain"] in ("dimension", "form_tol") and not it.get("dup_of")]
    if not _dims:
        rec["verdict"] = "MISS"
        rec["detail"] = "该处没有尺寸类条目（只有 %s）" % sorted({it["domain"] for it in cluster})
        return rec
    main = max(_dims, key=lambda it: _iou(it["bbox"], bbox))
    ov = _iou(main["bbox"], bbox)
    rec["main"] = {"token": main["token"], "status": main["status"], "iou": round(ov, 2)}
    if ov < 0.04:
        rec["verdict"] = "MISS"
        rec["detail"] = "最接近的条目 %r 与本条标注不重叠（IoU=%.2f）" % (main["token"], ov)
        return rec

    # ---- 1. 数值（只看主条目 + 与它同处的公差条目）----
    _core = [main] + [it for it in cluster
                      if it["domain"] == "tolerance" and _iou(it["bbox"], main["bbox"]) > 0.05]
    if (g.get("kind") or "") == "form":
        # 形位框的"主条目"常是数值格（Ø0.4），而符号/基准在另一条 form_tol 里。
        # 不把同处的 form_tol 收进来，就会永远判"符号=无 基准=无"（实测 7 条全中）。
        _core += [it for it in cluster
                  if it["domain"] == "form_tol" and it not in _core
                  and _iou(it["bbox"], bbox) > 0.02]
    want = []
    if g.get("nominal") is not None:
        want.append(float(g["nominal"]))
    if g.get("value") is not None:
        want.append(float(g["value"]))
    if g.get("sym") is not None:
        want.append(float(g["sym"]))
    if g.get("up") is not None:
        want.append(float(g["up"]))
    if g.get("down") not in (None, 0):
        want.append(float(g["down"]))
    if g.get("both") is not None:
        want.append(float(g["both"]))

    got = _numbers_in(_core)
    missing = [v for v in want if not _has(got, v)]

    if missing:
        # 名义值找不到 → 数值错；只有公差找不到 → 也算错（公差是标注的一部分）
        rec["verdict"] = "VALUE_WRONG"
        rec["detail"] = "缺 %s；实得 %s" % (missing, sorted(set(got))[:8])
        return rec

    # ---- 2. 形态 ----
    kind = g.get("kind") or ""
    toks = " ".join(it["token"] for it in _core)
    tn = _norm_text(toks)
    shape_bad = []

    if "dia" in kind and not any(c in tn for c in _DIA):
        shape_bad.append("缺Ø")
    if "count" in kind:
        cnt = g.get("count")
        if cnt and not re.search(r"(^|[^0-9])%d-" % cnt, tn):
            shape_bad.append("缺数量前缀%d-" % cnt)
    if "asym" in kind:
        modes = {(it.get("dim") or {}).get("mode") for it in _core}
        if not (modes & {"asym", "one"}):
            shape_bad.append("未合成上下偏差(mode=%s)" % sorted(m for m in modes if m))
    if kind == "form":
        # 判定"形位框有没有被当整体"：cluster 里存在 form_tol 域的条目，
        # 或存在带形位符号的条目，或存在基准字母序列，三者有其一即算结构化。
        # （原判据要求"domain∈{form_tol,tolerance,dimension} 且含 ⊕"，把
        #  `⊕` 单独被判成 other/OCR_NOISE 的情况误判成"未结构化"。）
        _has_sym = any(it["domain"] == "form_tol" or
                       any(c in it["token"] for c in "⊕⌖⊥∥◎▱") for it in _core)
        # 基准字母可能单独成条（`A`/`BM`），也可能整串写在一条里（`⊕0.4 A B M C M`）
        _has_datum = any(re.search(r"(?<![A-Z])[A-C](?![A-Z])",
                                   (it["token"] or "").upper()) for it in _core)
        # golden 没写 datum 的（如 `▱0.5` 面轮廓、图上本来就没有基准），
        # 只要求符号；写了 datum 才要求基准。
        _need_datum = bool(g.get("datum"))
        if not _has_sym or (_need_datum and not _has_datum):
            shape_bad.append("形位框未整体化(符号=%s 基准=%s)"
                             % ("有" if _has_sym else "无", "有" if _has_datum else "无"))

    if shape_bad:
        rec["verdict"] = "SHAPE_PARTIAL"
        rec["detail"] = "、".join(shape_bad)
        return rec

    rec["verdict"] = "OK"
    rec["detail"] = "dist=%d" % d
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--radius", type=int, default=120)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    g = json.load(open(a.golden, encoding="utf-8"))
    items = _load_items(a.run)

    rows = []
    for page, lst in g["pages"].items():
        for e in lst:
            e = dict(e, page=page)
            rows.append(check_one(e, items, a.radius))

    from collections import Counter
    c = Counter(r["verdict"] for r in rows)
    n = len(rows)
    ok = c.get("OK", 0)
    shape = c.get("SHAPE_PARTIAL", 0)
    wrong = c.get("VALUE_WRONG", 0)
    miss = c.get("MISS", 0)

    print("=== %s 标注正确率（golden %d 条）===" % (g["req"], n))
    print("  RECALL : 收录 %d/%d = %.0f%%" % (n - miss, n, (n - miss) / n * 100))
    print("  VALUE  : 数值正确 %d/%d = %.0f%%（收录的里面）"
          % (ok + shape, n - miss, (ok + shape) / max(1, n - miss) * 100))
    print("  SHAPE  : 形态完整 %d/%d = %.0f%%（数值对的里面）"
          % (ok, ok + shape, ok / max(1, ok + shape) * 100))
    print("  ---- 合计：完全正确 %d/%d = **%.0f%%** ｜ 形态不全 %d ｜ 数值错 %d ｜ 漏 %d"
          % (ok, n, ok / n * 100, shape, wrong, miss))
    print()
    for r in rows:
        mark = {"OK": "✅", "SHAPE_PARTIAL": "⚠", "VALUE_WRONG": "❌", "MISS": "∅"}[r["verdict"]]
        print("  %s %-3s %-24s %s" % (mark, r["no"], r["text"][:24], r["detail"] or ""))

    if a.json:
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "out",
                           "golden_%s.json" % g["req"].replace(" ", "_"))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        json.dump({"req": g["req"], "summary": dict(c), "n": n,
                   "rate": round(ok / n, 4), "rows": rows},
                  open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("\n写出 %s" % out)


if __name__ == "__main__":
    main()
