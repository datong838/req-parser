# -*- coding: utf-8 -*-
"""一键正误图差分审核。

用法：
    python scripts/run_diff.py <正确图或PDF> <待审图或PDF> [--outdir DIR]

产出（默认 out/diff_<待审图名>/）：
    diff.json     差分结构化结果（changed / missing / extra + stats）
    diff.html     自包含报告（裁剪图 base64 内嵌，可单独发给工艺人员）
    metrics.json  指标（供基线比对）

设计要点：
- 用**待审图**的坐标为裁剪基准（人工要看"错误版上这一处长什么样"）；
  missing 项在待审图上不存在，改裁**正确图**对应位置。
- 报告按置信度分组：高置信在前，低置信单独折叠区，**全部保留不隐藏**。
"""
import base64
import html
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import diff_detect as dd          # noqa: E402
import pdf_channel                # noqa: E402
import guards                     # noqa: E402

ART = os.path.join(ROOT, "tests", "artifacts")


def _prepare(path, tag):
    """PDF → 300dpi PNG（第 1 页）；PNG 直接返回。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        pages = pdf_channel.render_pages(path, dpi=300, outdir=ART, prefix=tag)
        return pages[0]["png"]
    return path


def _l1_json(png):
    import subprocess
    out = subprocess.run([sys.executable, os.path.join(ROOT, "src", "ocr_l1.py"),
                          png, "--json"],
                         capture_output=True, text=True, encoding="utf-8",
                         errors="replace")
    for line in reversed(out.stdout.splitlines()):
        if line.strip().startswith("{"):
            return json.loads(line)["tokens"]
    raise RuntimeError("L1 无 JSON 输出：%s" % out.stderr[-400:])


def _crop(png, bbox, out_path, pad=40, scale=4):
    from PIL import Image
    im = Image.open(png)
    x0 = max(0, int(bbox[0]) - pad)
    y0 = max(0, int(bbox[1]) - pad)
    x1 = min(im.width, int(bbox[2]) + pad)
    y1 = min(im.height, int(bbox[3]) + pad)
    if x1 <= x0 or y1 <= y0:
        return None
    c = im.crop((x0, y0, x1, y1))
    c = c.resize((c.width * scale, c.height * scale), Image.LANCZOS)
    c.save(out_path)
    return out_path


def _b64(p):
    if not p or not os.path.exists(p):
        return None
    return base64.b64encode(open(p, "rb").read()).decode()


def _esc(s):
    return html.escape(str(s if s is not None else ""))


_CONF_BADGE = {"high": ("高", "#b93a3a"), "medium": ("中", "#b07d1f"),
               "low": ("低", "#7a7a7a")}


def render_html(doc, crop_map):
    """生成自包含 HTML 报告。crop_map: {"c0": 路径, ...}"""
    st = doc["stats"]
    parts = []
    parts.append("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
                 "<title>正误图差分审核报告</title><style>"
                 "body{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;"
                 "margin:24px;color:#222;background:#fafafa}"
                 "h1{font-size:20px;margin:0 0 6px}h2{font-size:15px;margin:22px 0 8px;"
                 "border-left:4px solid #4a6fa5;padding-left:8px}"
                 "table{border-collapse:collapse;width:100%;background:#fff;"
                 "box-shadow:0 1px 3px rgba(0,0,0,.08)}"
                 "th,td{border:1px solid #e3e3e3;padding:7px 9px;font-size:13px;"
                 "vertical-align:top;text-align:left}"
                 "th{background:#f2f5f9;font-weight:600}"
                 "code{background:#f5f5f5;padding:1px 4px;border-radius:3px;"
                 "font-family:Consolas,monospace;font-size:12.5px}"
                 "img{max-width:260px;border:1px solid #ddd;background:#fff}"
                 ".meta{color:#666;font-size:12.5px;line-height:1.7}"
                 ".warn{background:#fff5f5;border:1px solid #f0c0c0;padding:10px 12px;"
                 "border-radius:4px;color:#8a2b2b;font-size:13px;margin:12px 0}"
                 ".badge{display:inline-block;padding:1px 6px;border-radius:3px;"
                 "color:#fff;font-size:11.5px;margin-right:4px}"
                 "</style></head><body>")

    parts.append("<h1>正误图差分审核报告</h1>")
    parts.append("<div class='meta'>正确图：<code>%s</code><br>待审图：<code>%s</code><br>"
                 "%s</div>" % (_esc(doc["ok_file"]), _esc(doc["ng_file"]),
                               _esc(doc["page"]["note"])))

    if not st["reliable"]:
        parts.append("<div class='warn'><b>⚠ 差分结果不可作为结论</b><br>%s</div>"
                     % _esc(st["unreliable_reason"]))

    parts.append("<h2>总览</h2><table><tr>"
                 "<th>配对率</th><th>改动</th><th>缺失</th><th>多出</th>"
                 "<th>高置信</th><th>低置信（含印章/字形变体）</th></tr>")
    parts.append("<tr><td>%d/%d（%.0f%%）</td><td>%d</td><td>%d</td><td>%d</td>"
                 "<td>%d</td><td>%d</td></tr></table>"
                 % (st["matched"], max(st["n_ok"], st["n_ng"]), st["pair_ratio"] * 100,
                    st["changed"], st["missing"], st["extra"],
                    st.get("high_conf", 0), st.get("low_conf", 0)))

    def _rows(bucket, kind, start):
        rows = []
        for i, it in enumerate(bucket):
            cid = "c%d" % (start + i)
            b64 = _b64(crop_map.get(cid))
            img = ("<img src='data:image/png;base64,%s'>" % b64) if b64 \
                else "<span style='color:#999'>（无裁剪图）</span>"
            lvl = it.get("confidence") or "—"
            label, color = _CONF_BADGE.get(lvl, ("—", "#888"))
            badge = "<span class='badge' style='background:%s'>%s</span>" % (color, label)
            if kind == "changed":
                body = "<code>%s</code> → <code>%s</code>" % (
                    _esc(it["ok_text"]), _esc(it["ng_text"]))
            else:
                body = "<code>%s</code>" % _esc(it["text"])
            rows.append("<tr><td>%s%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                        % (badge, _esc(it["signal"]), body, _esc(it.get("note")), img))
        return rows

    order = [("改动（同位置读数不同）", doc["changed"], "changed"),
             ("缺失（正确图有、待审图没有）", doc["missing"], "missing"),
             ("多出（待审图多出来的）", doc["extra"], "extra")]
    idx = 0
    for title, bucket, kind in order:
        if not bucket:
            continue
        parts.append("<h2>%s（%d 项）</h2>" % (_esc(title), len(bucket)))
        parts.append("<table><tr><th style='width:110px'>信号/置信</th>"
                     "<th>读数</th><th>说明</th><th style='width:280px'>裁剪图</th></tr>")
        parts.extend(_rows(bucket, kind, idx))
        idx += len(bucket)
        parts.append("</table>")

    if not (doc["changed"] or doc["missing"] or doc["extra"]):
        parts.append("<h2>未发现差异</h2><div class='meta'>两图读到的文字集合一致"
                     "（注意：图形/线型类差异不在本报告能力范围内）。</div>")

    parts.append("<hr><div class='meta'>本报告仅覆盖<b>文本类</b>差异。"
                 "线型、线宽、剖面线方向、投影方向等图形类差异不在此能力范围，"
                 "详见 <code>docs/04-边界/差分审核能力边界.md</code>。</div>")
    parts.append("</body></html>")
    return "".join(parts)


def run(ok_path, ng_path, outdir=None):
    ok_png = _prepare(ok_path, "diff_ok")
    ng_png = _prepare(ng_path, "diff_ng")
    ok_tokens = _l1_json(ok_png)
    ng_tokens = _l1_json(ng_png)
    from PIL import Image
    res = dd.diff(ok_tokens, ng_tokens, Image.open(ok_png).size, Image.open(ng_png).size)

    name = os.path.splitext(os.path.basename(ng_path))[0]
    outdir = outdir or os.path.join(ROOT, "out", "diff_%s" % name)
    os.makedirs(outdir, exist_ok=True)
    cropdir = os.path.join(outdir, "crops")
    os.makedirs(cropdir, exist_ok=True)

    # 裁剪：changed/extra 裁待审图；missing 裁正确图（待审图上本来就没有）
    crop_map = {}
    idx = 0
    for it in res["changed"]:
        crop_map["c%d" % idx] = _crop(ng_png, it["ng_bbox"],
                                      os.path.join(cropdir, "c%d.png" % idx))
        idx += 1
    for it in res["missing"]:
        crop_map["c%d" % idx] = _crop(ok_png, it["ok_bbox"],
                                      os.path.join(cropdir, "c%d.png" % idx))
        idx += 1
    for it in res["extra"]:
        crop_map["c%d" % idx] = _crop(ng_png, it["ng_bbox"],
                                      os.path.join(cropdir, "c%d.png" % idx))
        idx += 1

    doc = {
        "schema": "DrawingDiff",
        "schema_version": "1.0",
        "ok_file": ok_path,
        "ng_file": ng_path,
        "ok_png": ok_png,
        "ng_png": ng_png,
        "page": res["page"],
        "stats": res["stats"],
        "changed": res["changed"],
        "missing": res["missing"],
        "extra": res["extra"],
    }
    with io.open(os.path.join(outdir, "diff.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)

    html_text = render_html(doc, crop_map)
    with io.open(os.path.join(outdir, "diff.html"), "w", encoding="utf-8") as f:
        f.write(html_text)

    with io.open(os.path.join(outdir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump({"file": os.path.basename(ng_path), "stats": res["stats"],
                   "n_crops": len(crop_map)}, f, ensure_ascii=False, indent=2)

    # G6：交付目录不得含模型权重
    guards.assert_no_weights(outdir)
    return {"outdir": outdir, "result": res, "doc": doc}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 2:
        print(__doc__)
        return 2
    outdir = None
    if "--outdir" in sys.argv:
        outdir = sys.argv[sys.argv.index("--outdir") + 1]
    r = run(args[0], args[1], outdir)
    for ln in dd.report_lines(r["result"], max_per_bucket=8):
        print(ln)
    st = r["result"]["stats"]
    print("\n[交付] %s" % r["outdir"])
    print("  diff.json / diff.html / metrics.json")
    # 空结果不算成功（避免"生成了个空文件"）
    if st["n_ok"] == 0 and st["n_ng"] == 0:
        print("❌ 两图均未读出文字，结果为空")
        return 1
    if not st["reliable"]:
        print("⚠ 差分不可信（见上）——已生成报告但不可作结论")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
