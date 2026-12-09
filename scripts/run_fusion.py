# -*- coding: utf-8 -*-
"""跨线融合审核：同一零件同时有 PDF 与 DXF 时，把两条线的发现并列呈现。

用法：
    python scripts/run_fusion.py <dxf> <正确pdf> <错误pdf> [--drawing-no T01] [--outdir DIR]

产出：fusion.html / fusion.txt / fusion.json

## 为什么并列而不"合并成一条"

实测（T01）：两条线看到的侧面不同——
- `72`：DXF 看到「DIMENSION 72 缺失 + 3 个同心圆(36/29.5/31)缺失」，PDF 看到「φ72 缺失」
  → 两线印证，置信度最高
- `110`：DXF 看到「仅错误版有 DIMENSION 110」，PDF **因 OCR 漏读看不到**
- 花键符号：PDF 看到 `8×42×48×8 EQS → □8×42×48×8 EQS`，DXF 的符号是加密代理实体读不到

若强行"只保留两边都有的"，会丢掉 4/5 的真发现。所以：
**cross 两线印证 / dxf_only / pdf_only 三栏并列，并标注来源与噪声。**

## PDF 噪声必须单独标注（不能混进结论）

PDF 侧含印章杂字、旋转文字字形变体等噪声（清单盲区 20）。
这些**不参与匹配**，单独列在"PDF 噪声（已排除）"区，保持透明。
"""
import html
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import merge_evidence as me       # noqa: E402
import guards                     # noqa: E402


def _esc(s):
    return html.escape(str(s if s is not None else ""))


def _guess_drawing_no(pdf_path):
    """从文件名猜图样代号（T01_xxx.pdf → T01）。

    注意：不能用 `\b` 边界——中文文件名里 `T01_矩形花键套.pdf` 的 `1` 与 `_`
    都是 word 字符，`\b` 不成立（实测踩过）。
    """
    name = os.path.basename(pdf_path)
    m = re.search(r"(?<![A-Za-z0-9])(T\d{2})(?![0-9])", name, re.IGNORECASE)
    return m.group(1).upper() if m else None


def _is_weak_text(text):
    """短 token / 纯中文短串判为弱证据（与 diff_detect 的 low 置信同口径）。

    实测（T01）：PDF 的 missing/extra 里混着单个 `1`、`国`、`R`、`O`、`A` ——
    这些没有 confidence 字段（只有 changed 有），若不额外过滤会污染融合结论。
    """
    t = (text or "").strip()
    if len(t) < 3:
        return True
    if len(t) <= 3 and all("\u4e00" <= c <= "\u9fa5" for c in t):
        return True
    return False


def _pdf_findings(pdf_result):
    """把 run_diff 的结果转成统一 findings；噪声单独分组。"""
    res = pdf_result["result"] if "result" in pdf_result else pdf_result
    clean, noise = [], []
    for c in res.get("changed", []):
        item = {"check": "PDF 改动", "level": "diff",
                "text": "%r → %r" % (c.get("ok_text"), c.get("ng_text")),
                "signal": c.get("signal"), "confidence": c.get("confidence"),
                "note": c.get("note")}
        (noise if c.get("confidence") == "low" else clean).append(item)
    for m in res.get("missing", []):
        weak = _is_weak_text(m.get("text"))
        item = {"check": "PDF 缺失", "level": "diff", "text": m.get("text"),
                "signal": m.get("signal"),
                "confidence": "low" if weak else (m.get("confidence") or "medium")}
        (noise if weak else clean).append(item)
    for e in res.get("extra", []):
        weak = _is_weak_text(e.get("text"))
        item = {"check": "PDF 多出", "level": "diff", "text": e.get("text"),
                "signal": e.get("signal"),
                "confidence": "low" if weak else (e.get("confidence") or "medium")}
        (noise if weak else clean).append(item)
    return clean, noise


def _sev(level):
    m = {"high": ("确定", "#b93a3a"), "diff": ("差异", "#4a6fa5"),
         "medium": ("需确认", "#b07d1f"), "info": ("提示", "#8a8a8a")}
    t, c = m.get(level, ("—", "#888"))
    return "<span class='b' style='background:%s'>%s</span>" % (c, t)


def render_html(dxf_part, merged, stats, pdf_meta, noise):
    P = []
    P.append("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
             "<title>跨线融合审核 · %s</title><style>"
             "body{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;"
             "margin:0;padding:28px 32px;background:#f6f8fa;color:#1f2328;line-height:1.6}"
             "h1{font-size:21px;margin:0 0 4px}h2{font-size:16px;margin:24px 0 10px;"
             "padding-left:9px;border-left:4px solid #4a6fa5}"
             ".sub{color:#656d76;font-size:13px;margin-bottom:16px}"
             "table{border-collapse:collapse;width:100%;background:#fff;margin-bottom:14px;"
             "box-shadow:0 1px 3px rgba(0,0,0,.07)}"
             "th,td{border:1px solid #d8dee4;padding:8px 10px;font-size:13px;"
             "text-align:left;vertical-align:top}th{background:#eef2f6}"
             "code{background:#eff1f3;padding:1px 5px;border-radius:3px;"
             "font-family:Consolas,monospace;font-size:12.5px}"
             ".b{display:inline-block;padding:1px 7px;border-radius:3px;color:#fff;"
             "font-size:11.5px;white-space:nowrap}"
             ".cards{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0}"
             ".card{background:#fff;border:1px solid #d8dee4;border-radius:6px;"
             "padding:12px 18px;min-width:110px}"
             ".card b{display:block;font-size:21px}.card span{font-size:12px;color:#656d76}"
             ".note{background:#fff8e6;border:1px solid #f0dca8;padding:12px 14px;"
             "border-radius:6px;font-size:13px;color:#7a5c00;margin:14px 0}"
             ".ok{background:#eefaf0;border:1px solid #b7e0c0;padding:12px 14px;"
             "border-radius:6px;font-size:13px;color:#1a7f37;margin:14px 0}"
             "footer{margin-top:26px;padding-top:12px;border-top:1px solid #d8dee4;"
             "color:#656d76;font-size:12px}</style></head><body>")

    P.append("<h1>跨线融合审核：%s %s</h1>"
             % (_esc(dxf_part["drawing_no"]), _esc(dxf_part["name"])))
    P.append("<div class='sub'>DXF 矢量审查 + PDF 文本差分，两条线的发现<b>并列呈现</b>，"
             "不互相覆盖</div>")

    P.append("<div class='cards'>"
             "<div class='card'><b>%d</b><span>两线印证</span></div>"
             "<div class='card'><b>%d</b><span>仅 DXF</span></div>"
             "<div class='card'><b>%d</b><span>仅 PDF</span></div>"
             "<div class='card'><b>%d</b><span>PDF 噪声（已排除）</span></div>"
             "</div>" % (stats["n_cross"], stats["n_dxf_only"],
                         stats["n_pdf_only"], len(noise)))

    # ---- 两线印证 ----
    P.append("<h2>两线印证（置信度最高）</h2>")
    if not merged["cross"]:
        P.append("<div class='note'>本次没有两线同时指向的项。"
                 "这不代表没问题——见下方两栏的单边发现。</div>")
    else:
        P.append("<table><tr><th style='width:70px'>数值</th>"
                 "<th>DXF 侧（矢量，无 OCR 噪声）</th><th>PDF 侧（文本，含 OCR）</th></tr>")
        for c in merged["cross"]:
            P.append("<tr><td><code>%s</code></td><td>%s</td><td>%s</td></tr>"
                     % (_esc(c["value"]), _esc(c["dxf"].get("text")),
                        _esc(c["pdf"].get("text"))))
        P.append("</table>")

    # ---- 仅 DXF ----
    P.append("<h2>仅 DXF 发现（矢量精确）</h2>")
    if not merged["dxf_only"]:
        P.append("<div class='note'>无。</div>")
    else:
        P.append("<table><tr><th style='width:80px'>数值</th>"
                 "<th style='width:120px'>检查项</th><th>发现</th></tr>")
        for o in merged["dxf_only"]:
            f = o["finding"]
            P.append("<tr><td><code>%s</code></td><td>%s %s</td><td>%s</td></tr>"
                     % (_esc(", ".join(str(v) for v in o["values"]) or "—"),
                        _sev(f.get("level", "diff")), _esc(f.get("check")),
                        _esc(f.get("text"))))
        P.append("</table>")

    # ---- 仅 PDF ----
    P.append("<h2>仅 PDF 发现（文本层唯一线索）</h2>")
    if not merged["pdf_only"]:
        P.append("<div class='note'>无。</div>")
    else:
        P.append("<table><tr><th style='width:120px'>检查项</th>"
                 "<th>发现</th><th style='width:110px'>说明</th></tr>")
        for o in merged["pdf_only"]:
            f = o["finding"]
            P.append("<tr><td>%s %s</td><td>%s</td><td>%s</td></tr>"
                     % (_sev(f.get("level", "diff")), _esc(f.get("check")),
                        _esc(f.get("text")),
                        _esc(f.get("note") or f.get("signal") or "")))
        P.append("</table>")

    # ---- PDF 噪声 ----
    P.append("<h2>PDF 噪声（已排除，不参与匹配）</h2>")
    if not noise:
        P.append("<div class='ok'>本次 PDF 侧无低置信噪声。</div>")
    else:
        P.append("<div class='note'>以下 %d 条为印章杂字/旋转文字字形变体等，"
                 "<b>不作为结论</b>，仅为透明起见列出。</div>" % len(noise))
        P.append("<table><tr><th style='width:120px'>类型</th><th>内容</th></tr>")
        for n in noise[:40]:
            P.append("<tr><td>%s</td><td>%s</td></tr>"
                     % (_esc(n.get("check")), _esc(n.get("text"))))
        if len(noise) > 40:
            P.append("<tr><td colspan='2'>…另 %d 条</td></tr>" % (len(noise) - 40))
        P.append("</table>")

    P.append("<footer>融合规则：按设计数值（直径/半径/测量值）匹配，容差 0.5%%；"
             "DXF 侧数值取自结构化字段（不解析坐标文本）；"
             "PDF 侧低置信项不参与匹配。两侧发现并列保留，不做取舍。</footer>")
    P.append("</body></html>")
    return "".join(P)


def render_text(dxf_part, merged, stats, noise):
    L = ["跨线融合审核：%s %s" % (dxf_part["drawing_no"], dxf_part["name"]),
         "=" * 74,
         "两线印证 %d | 仅 DXF %d | 仅 PDF %d | PDF 噪声(排除) %d"
         % (stats["n_cross"], stats["n_dxf_only"], stats["n_pdf_only"], len(noise)),
         ""]
    L.append("【两线印证】")
    if not merged["cross"]:
        L.append("  （无）")
    for c in merged["cross"]:
        L.append("  值 %-8s DXF: %s" % (c["value"], c["dxf"].get("text")))
        L.append("   %-9s PDF: %s" % ("", c["pdf"].get("text")))
    L.append("")
    L.append("【仅 DXF 发现】")
    if not merged["dxf_only"]:
        L.append("  （无）")
    for o in merged["dxf_only"]:
        L.append("  %-10s %s" % (str(o["values"]), o["finding"].get("text")))
    L.append("")
    L.append("【仅 PDF 发现】")
    if not merged["pdf_only"]:
        L.append("  （无）")
    for o in merged["pdf_only"]:
        L.append("  %-12s %s" % (o["finding"].get("check"), o["finding"].get("text")))
    if noise:
        L.append("")
        L.append("【PDF 噪声（已排除，仅列前 10 条）】")
        for n in noise[:10]:
            L.append("  %-10s %s" % (n.get("check"), n.get("text")))
    return "\n".join(L)


def run(dxf_path, pdf_ok, pdf_ng, drawing_no=None, outdir=None):
    import run_audit as ra
    import run_diff as rd

    dxf_result = ra._collect(dxf_path)
    no = drawing_no or _guess_drawing_no(pdf_ok)
    if not no:
        raise SystemExit("无法从文件名判断图样代号，请用 --drawing-no 指定")
    part = next((p for p in dxf_result["parts"] if p["drawing_no"] == no), None)
    if part is None:
        raise SystemExit("DXF 里找不到图样代号 %s（可用零件：%s）"
                         % (no, ", ".join(p["drawing_no"] for p in dxf_result["parts"])))

    dxf_findings = [f for f in part["findings"] if f["check"] == "双版矢量差分"]

    pdf_res = rd.run(pdf_ok, pdf_ng)
    clean, noise = _pdf_findings(pdf_res)
    pdf_stats = (pdf_res["result"] or {}).get("stats") or {}
    merged = me.cross_match(dxf_findings, clean)
    stats = me.summarize(merged, {"noise": len(noise),
                                  "reliable": pdf_stats.get("reliable")})

    outdir = outdir or os.path.join(ROOT, "out", "fusion_%s" % no)
    os.makedirs(outdir, exist_ok=True)
    doc = {"drawing_no": no, "name": part["name"],
           "dxf": dxf_path, "pdf_ok": pdf_ok, "pdf_ng": pdf_ng,
           "stats": stats,
           "cross": [{"value": c["value"], "dxf": c["dxf"], "pdf": c["pdf"]}
                     for c in merged["cross"]],
           "dxf_only": [{"values": o["values"], "finding": o["finding"]}
                        for o in merged["dxf_only"]],
           "pdf_only": [{"values": o["values"], "finding": o["finding"]}
                        for o in merged["pdf_only"]],
           "pdf_noise": noise}
    with io.open(os.path.join(outdir, "fusion.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    html_text = render_html(part, merged, stats, None, noise)
    with io.open(os.path.join(outdir, "fusion.html"), "w", encoding="utf-8") as f:
        f.write(html_text)
    txt = render_text(part, merged, stats, noise)
    with io.open(os.path.join(outdir, "fusion.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    guards.assert_no_weights(outdir)
    return {"outdir": outdir, "doc": doc, "text": txt}


def main():
    argv = sys.argv[1:]
    if len(argv) < 3:
        print(__doc__)
        return 2
    dxf_path, pdf_ok, pdf_ng = argv[0], argv[1], argv[2]
    no = None
    if "--drawing-no" in argv:
        no = argv[argv.index("--drawing-no") + 1]
    outdir = None
    if "--outdir" in argv:
        outdir = argv[argv.index("--outdir") + 1]
    r = run(dxf_path, pdf_ok, pdf_ng, no, outdir)
    print(r["text"])
    print("\n[交付] %s" % r["outdir"])
    print("  fusion.html / fusion.json / fusion.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
