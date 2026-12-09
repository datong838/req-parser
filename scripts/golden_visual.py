# -*- coding: utf-8 -*-
"""golden_visual.py — 把 golden 逐条判定画回原图，供人工核对"解析结果 vs 图上内容"。

输出：
  tmp/golden_<req>_<page>.png   —— 原图上框出每条标注，编号 + 判定色
  docs/02-执行/golden_<req>.md  —— 对照表（编号/图上原文/我的解析/契约实际/判定）

颜色：绿=完全正确  黄=形态不全（值对）  红=数值错  灰=漏
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

import annot_grammar as G            # noqa: E402
import golden_check as GC            # noqa: E402

COLORS = {
    "OK": (0, 170, 0),
    "SHAPE_PARTIAL": (0, 190, 255),
    "VALUE_WRONG": (0, 0, 230),
    "MISS": (140, 140, 140),
}
MARK = {"OK": "OK", "SHAPE_PARTIAL": "SHAPE", "VALUE_WRONG": "WRONG", "MISS": "MISS"}


def _imread_cn(p):
    return cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_COLOR)


def _imwrite_cn(p, img):
    ext = os.path.splitext(p)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if ok:
        buf.tofile(p)


def draw(page_png, rows, out_png, scale=1.0):
    img = _imread_cn(page_png)
    if img is None:
        raise IOError("读不到 %s" % page_png)
    if scale != 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    for r in rows:
        b = [int(round(v * scale)) for v in r["bbox"]]
        col = COLORS.get(r["verdict"], (0, 0, 0))
        cv2.rectangle(img, (b[0] - 6, b[1] - 6), (b[2] + 6, b[3] + 6), col, 3)
        tag = "%d %s" % (r["no"], MARK.get(r["verdict"], "?"))
        org = (max(2, b[0] - 6), max(26, b[1] - 12))
        cv2.putText(img, tag, org, cv2.FONT_HERSHEY_SIMPLEX, 1.05, (255, 255, 255), 6, cv2.LINE_AA)
        cv2.putText(img, tag, org, cv2.FONT_HERSHEY_SIMPLEX, 1.05, col, 2, cv2.LINE_AA)
    _imwrite_cn(out_png, img)
    return out_png


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--radius", type=int, default=120)
    ap.add_argument("--scale", type=float, default=1.0)
    a = ap.parse_args()

    g = json.load(open(a.golden, encoding="utf-8"))
    items = GC._load_items(a.run)

    all_rows = {}
    for page, lst in g["pages"].items():
        rows = []
        for e in lst:
            e = dict(e, page=page)
            r = GC.check_one(e, items, a.radius)
            # 补上"我的解析"（用语法层对图上原文解析）
            p = G.parse(e["text"])
            r["parsed_kind"] = p.get("kind") if p["ok"] else ("FAIL@" + str(p.get("fail_state")))
            r["parsed_nom"] = p.get("nominal")
            r["parsed_shape"] = p.get("shape")
            r["parsed_count"] = p.get("count")
            r["parsed_tol"] = p.get("tol")
            rows.append(r)
        all_rows[page] = rows

        png = os.path.join(a.run, page, "pages")
        cands = [f for f in os.listdir(png) if f.endswith(".png")]
        if not cands:
            print("跳过 %s：没有页图" % page)
            continue
        page_png = os.path.join(png, sorted(cands)[0])
        out = os.path.join(ROOT, "tmp", "golden_%s_%s.png"
                           % (g["req"].replace(" ", ""), page))
        draw(page_png, rows, out, scale=a.scale)
        print("画出 %s" % out)

    # 对照表
    md = os.path.join(ROOT, "docs", "02-执行", "golden_%s.md" % g["req"].replace(" ", ""))
    lines = ["# %s 逐条对照（人工核对用）" % g["req"], "",
             "> 判定口径：OK=收录且数值形态都对；SHAPE=值对但结构要素缺（Ø/数量/上下偏差/形位符号）；"
             "WRONG=数值错；MISS=漏。", "",
             "| 页 | 编号 | 图上原文 | 我的解析 | 契约实际 | 判定 | 说明 |",
             "|---|---|---|---|---|---|---|"]
    for page, rows in all_rows.items():
        for r in rows:
            tol = r.get("parsed_tol") or {}
            if tol.get("mode") == "sym":
                ttxt = "±%g" % tol["sym"]
            elif tol.get("mode") == "asym":
                ttxt = "+%g/-%g" % (tol["up"], tol["down"])
            elif tol.get("mode") == "one":
                ttxt = ("+%g" % tol["up"]) if tol.get("up") is not None else ("-%g" % tol["down"])
            else:
                ttxt = ""
            mine = "%s %s%s%s" % (r.get("parsed_kind"),
                                  ("Ø" if r.get("parsed_shape") == "dia" else
                                   ("R" if r.get("parsed_shape") == "rad" else "")),
                                  ("" if r.get("parsed_nom") is None else "%g" % r["parsed_nom"]),
                                  ttxt)
            got = " / ".join(x["token"] for x in (r.get("near") or [])[:3])
            lines.append("| %s | %s | `%s` | %s | %s | %s | %s |"
                         % (page, r["no"], r["text"], mine, got or "—",
                            MARK.get(r["verdict"], "?"), (r["detail"] or "").replace("|", "/")))
    open(md, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("写出 %s" % md)


if __name__ == "__main__":
    main()
