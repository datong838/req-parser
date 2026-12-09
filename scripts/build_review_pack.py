# -*- coding: utf-8 -*-
"""生成人工核对包（模式 C：先给图，不给答案）。

原则
----
页面上**只出现事实**：检查项、原文、标注值、实测值、图框内位置、局部特写。
不写"我怀疑这是误报"——那会污染核对人的独立判断。

产出
----
    out/review_pack/index.html    逐条核对页（每条带特写图 + 勾选项）
    out/review_pack/checklist.csv 可直接用 Excel 填的核对表
    out/review_pack/crops/*.svg   特写图（单独存一份，便于放大看）

用法
----
    python scripts/build_review_pack.py --groups 3 4 5 6 7 8 9 10
"""

import argparse
import html
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

LEVEL_CN = {"high": "确定", "diff": "差异", "medium": "需确认", "info": "提示"}


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--groups", nargs="*", default=None)
    ap.add_argument("--outdir", default=os.path.join(ROOT, "out", "review_pack"))
    ap.add_argument("--crop-size", type=float, default=200.0, help="特写边长 mm")
    args = ap.parse_args()

    import ezdxf
    import svg_render as sr
    import run_audit as ra

    man = json.load(open(os.path.join(ROOT, "tests", "validate",
                                      "heldout_manifest.json"), encoding="utf-8"))
    conv = json.load(open(os.path.join(ROOT, "tests", "validate", "dxf",
                                       "convert_report.json"), encoding="utf-8"))["results"]
    want = set(args.groups) if args.groups else None

    cropdir = os.path.join(args.outdir, "crops")
    os.makedirs(cropdir, exist_ok=True)

    rows = []
    for r in conv:
        if r.get("side") != "internal" or not r.get("ok"):
            continue
        if want and r["group"] not in want:
            continue
        g, fname = r["group"], os.path.basename(r["src"])
        try:
            res = ra._collect(r["dst"])
        except Exception as ex:                 # noqa: BLE001
            rows.append({"group": g, "file": fname, "error": "%s: %s"
                         % (type(ex).__name__, ex)})
            continue
        findings = []
        for p in res["parts"]:
            for fd in p["findings"]:
                findings.append((p["drawing_no"], fd))
        if not findings:
            rows.append({"group": g, "file": fname, "n": 0})
            continue

        doc = ezdxf.readfile(r["dst"])
        from frames import split_by_frames
        frames = split_by_frames(doc.modelspace())
        for no, fd in findings:
            entry = {"group": g, "file": fname, "no": no,
                     "frame": fd.get("frame"), "check": fd.get("check"),
                     "level": fd.get("level"), "text": fd.get("text")}
            det = fd.get("detail") or {}
            entry["raw_text"] = det.get("raw_text")
            entry["measured"] = det.get("measured")
            entry["labeled"] = det.get("labeled")
            pos = fd.get("pos")
            entry["pos"] = pos
            if pos and 1 <= (fd.get("frame") or 0) <= len(frames):
                try:
                    svg = sr.crop_svg(frames[fd["frame"] - 1]["entities"], doc,
                                      pos, size=args.crop_size,
                                      markers=[{"pos": pos, "n": 1,
                                                "level": fd.get("level")}])
                    if svg:
                        cn = "g%s_%s_%d.svg" % (g, os.path.splitext(fname)[0][:12].replace(" ", "_"),
                                                len(rows))
                        with io.open(os.path.join(cropdir, cn), "w",
                                     encoding="utf-8") as f:
                            f.write(svg)
                        entry["crop"] = "crops/" + cn
                        entry["svg"] = svg
                except Exception:               # noqa: BLE001
                    pass
            rows.append(entry)

    # -------- CSV --------
    import csv
    csvp = os.path.join(args.outdir, "checklist.csv")
    with io.open(csvp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "组", "文件", "图框", "检查项", "等级",
                    "程序结论", "标注原文", "标注值", "实测值",
                    "位置x", "位置y", "人工核对(真问题/误报/不确定)", "备注"])
        n = 0
        for r in rows:
            if r.get("error") or r.get("n") == 0:
                continue
            n += 1
            w.writerow([n, r["group"], r["file"], r.get("frame"),
                        r.get("check"), LEVEL_CN.get(r.get("level"), r.get("level")),
                        r.get("text"), r.get("raw_text"), r.get("labeled"),
                        r.get("measured"),
                        (r.get("pos") or ["", ""])[0], (r.get("pos") or ["", ""])[1],
                        "", ""])

    # -------- HTML --------
    P = ["""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>待核对清单</title><style>
body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
 margin:0;padding:24px;background:#f6f8fa;color:#1f2328;font-size:14px;line-height:1.6}
h1{font-size:20px;margin:0 0 6px}
.sub{color:#656d76;font-size:13px;margin-bottom:18px}
.card{background:#fff;border:1px solid #d8dee4;border-radius:8px;padding:14px 16px;margin:0 0 14px}
.hd{font-size:13px;color:#656d76;margin-bottom:8px}
.kv{display:grid;grid-template-columns:96px 1fr;gap:4px 10px;font-size:13px;margin-bottom:10px}
.kv .k{color:#656d76}
.txt{background:#fff8c5;border-left:3px solid #d4a72c;padding:8px 10px;border-radius:4px;
 font-size:13px;margin:8px 0}
.svgbox{border:1px solid #d8dee4;border-radius:6px;overflow:auto;background:#fff;margin-top:8px}
.svgbox svg{max-width:100%;height:auto;display:block}
.ask{background:#f6f8fa;border:1px dashed #b4b2a9;border-radius:6px;padding:8px 10px;
 font-size:13px;color:#444;margin-top:10px}
.ok{color:#1a7f37}
.err{color:#b42318}
table{border-collapse:collapse;width:100%%;font-size:12px;margin-top:10px}
th,td{border:1px solid #d8dee4;padding:5px 8px;text-align:left;vertical-align:top}
th{background:#f6f8fa;font-weight:500}
</style></head><body>"""]
    P.append("<h1>待核对清单</h1>")
    total = sum(1 for r in rows if not r.get("error") and r.get("n") != 0)
    nfile = len({(r["group"], r["file"]) for r in rows})
    P.append("<div class='sub'>共 %d 个文件、%d 条待核对。"
             "本页只提供事实（原文 / 标注值 / 实测值 / 位置 / 局部特写），"
             "<b>不含程序对错判断</b>。请逐条勾选后回填 checklist.csv。</div>"
             % (nfile, total))

    if any(r.get("error") for r in rows):
        P.append("<div class='card'><div class='hd'>处理失败</div>")
        for r in rows:
            if r.get("error"):
                P.append("<div class='err'>%s · %s — %s</div>"
                         % (esc(r["group"]), esc(r["file"]), esc(r["error"])))
        P.append("</div>")

    n = 0
    for r in rows:
        if r.get("error") or r.get("n") == 0:
            continue
        n += 1
        P.append("<div class='card'>")
        P.append("<div class='hd'>#%d ｜ 组%s ｜ %s ｜ 图框 %s</div>"
                 % (n, esc(r["group"]), esc(r["file"]), esc(r.get("frame"))))
        P.append("<div class='kv'>")
        P.append("<div class='k'>检查项</div><div>%s（%s）</div>"
                 % (esc(r.get("check")), esc(LEVEL_CN.get(r.get("level"), r.get("level")))))
        P.append("<div class='k'>标注原文</div><div><code>%s</code></div>"
                 % esc(r.get("raw_text") or "—"))
        P.append("<div class='k'>标注值</div><div>%s</div>" % esc(r.get("labeled") or "—"))
        P.append("<div class='k'>实测值</div><div>%s</div>" % esc(r.get("measured") or "—"))
        if r.get("pos"):
            P.append("<div class='k'>位置</div><div>(%.1f, %.1f)</div>"
                     % (r["pos"][0], r["pos"][1]))
        P.append("</div>")
        P.append("<div class='txt'>%s</div>" % esc(r.get("text")))
        if r.get("svg"):
            P.append("<div class='svgbox'>%s</div>" % r["svg"])
        P.append("<div class='ask'>请判断：☐ 真问题　☐ 误报　☐ 不确定　｜　备注：____________</div>")
        P.append("</div>")

    if total == 0:
        P.append("<div class='card ok'>本批%s没有产出任何发现。"
                 "这**不等于图纸正确**——也可能是检查项在这套图纸上未生效，需另行验证。</div>"
                 % ("（指定组）" if want else ""))
    P.append("</body></html>")

    os.makedirs(args.outdir, exist_ok=True)
    with io.open(os.path.join(args.outdir, "index.html"), "w", encoding="utf-8") as f:
        f.write("".join(P))

    print("核对包已生成：%s" % args.outdir)
    print("  待核对 %d 条 ｜ 文件 %d 个" % (total, nfile))
    print("  index.html（带特写）/ checklist.csv（回填用）/ crops/（特写 SVG）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
