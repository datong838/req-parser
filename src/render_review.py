# -*- coding: utf-8 -*-
"""render_review.py — 复核清单 HTML（自包含，可离线/可打印）。

设计纪律：
  - **自包含**：裁剪图 base64 内嵌 → 发给工艺/设计人员不用带一堆图片
  - **全部转义**：token 可能含 `<`/`&`/`±`，必须 escape，否则页面破相（也是注入面）
  - **按语义区分组**：BOM/主视图/技术要求/标题栏/说明区，人工按区批更快
  - **缺失裁剪图不崩**：显示占位，不隐藏该行（隐藏=丢项）
  - 只读交付物，不改裁决状态

用法：
  python src/render_review.py <parsed_requirement.json> [out.html]
"""
import base64
import html
import json
import os
import sys


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def _img_tag(path, width=260):
    """裁剪图 → data URI。缺失返回占位（不隐藏行）。"""
    if not path or not os.path.exists(path):
        return '<span class="nocrop">（无裁剪图）</span>'
    try:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        return '<img src="data:image/png;base64,%s" style="width:%dpx">' % (b64, width)
    except Exception as e:
        return '<span class="nocrop">（读取失败: %s）</span>' % esc(type(e).__name__)


POS_ORDER = None   # 由 output_contract.POS_ORDER 决定（避免两处定义漂移）


def _group(items):
    """按**位置分组**聚合（事实），语义角色只做行内提示。"""
    g = {}
    for it in items:
        g.setdefault(it.get("pos_group") or "未知", []).append(it)
    return g


def render(doc, crop_width=260):
    m = doc.get("metrics") or {}
    c = doc.get("counts") or {}
    src = doc.get("source") or {}

    rows_by_role = _group(doc.get("review_queue") or [])
    parts = []

    parts.append("""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>需求解析 · 复核清单</title>
<style>
 body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
      margin:0;padding:24px;background:#fafafa;color:#1a1a1a;line-height:1.5}
 h1{font-size:20px;margin:0 0 4px}
 h2{font-size:15px;margin:26px 0 8px;padding-bottom:5px;border-bottom:2px solid #e5e5e5}
 .meta{color:#666;font-size:12px;margin-bottom:16px}
 .cards{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0 4px}
 .card{background:#fff;border:1px solid #e5e5e5;border-radius:8px;padding:10px 14px;min-width:110px}
 .card b{display:block;font-size:20px;font-weight:600}
 .card span{color:#666;font-size:11px}
 table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}
 th,td{border:1px solid #e5e5e5;padding:7px 9px;vertical-align:top;text-align:left}
 th{background:#f5f5f5;font-weight:600;font-size:12px}
 .tok{font-family:Consolas,monospace;font-size:14px;font-weight:600}
 .st{display:inline-block;padding:1px 7px;border-radius:9px;font-size:11px;white-space:nowrap}
 .SINGLE{background:#fff4e5;color:#a45b00}
 .ASYM_TOLERANCE{background:#ffe9e9;color:#b00020}
 .CONFLICT{background:#ffe9e9;color:#b00020}
 .SYMBOL_SUSPECT{background:#fff0f6;color:#a0206a}
 .LOW_CONF{background:#fff4e5;color:#a45b00}
 .note{color:#555;font-size:12px}
 .votes{color:#777;font-size:11px;font-family:Consolas,monospace}
 .nocrop{color:#999;font-size:11px}
 .dim{font-size:11px;color:#666;font-family:Consolas,monospace}
 footer{margin-top:28px;color:#999;font-size:11px}
 @media print{body{background:#fff}.card{break-inside:avoid}}
</style></head><body>""")

    parts.append("<h1>需求解析 · 复核清单</h1>")
    parts.append('<div class="meta">文件 %s ｜ 第 %s 页 ｜ 分流 %s ｜ schema %s</div>' % (
        esc(src.get("file")), esc(src.get("page")), esc(src.get("route")),
        esc(doc.get("schema_version"))))

    parts.append('<div class="cards">')
    for label, key, val in [
        ("识别项", "items", c.get("items", 0)),
        ("待人工", "review", c.get("review", 0)),
        ("捕获率", "cap", "%.1f%%" % (float(m.get("capture_rate", 0)) * 100)),
        ("无人值守率", "una", "%.1f%%" % (float(m.get("unattended_rate", 0)) * 100)),
    ]:
        parts.append('<div class="card"><b>%s</b><span>%s</span></div>' % (esc(val), esc(label)))
    parts.append("</div>")

    if not rows_by_role:
        parts.append("<h2>无需人工复核</h2>")
    import output_contract as _oc
    order = _oc.POS_ORDER
    keys = [k for k in order if k in rows_by_role] + \
           [k for k in rows_by_role if k not in order]
    for grp in keys:
        items = rows_by_role[grp]
        if not items:
            continue
        parts.append("<h2>%s 区（%d 项）</h2>" % (esc(grp), len(items)))
        parts.append("<table><tr><th style='width:64px'>编号</th><th>读到的内容</th>"
                     "<th style='width:110px'>状态</th><th>说明 / 各方读数</th>"
                     "<th style='width:270px'>原图位置</th></tr>")
        for it in items:
            votes = it.get("votes") or {}
            vtxt = " ｜ ".join("%s=%s" % (k, v) for k, v in votes.items())
            d = it.get("dimension") or {}
            dxt = ""
            if d.get("nominal") is not None:
                dxt = '<div class="dim">标称 %s ｜ 上 %s ｜ 下 %s ｜ 模式 %s%s</div>' % (
                    esc(d.get("nominal")), esc(d.get("upper")), esc(d.get("lower")),
                    esc(d.get("mode")),
                    " ｜ <b style='color:#b00020'>符号不可信</b>"
                    if d.get("symbol_reliable") is False else "")
            parts.append(
                "<tr><td>%s</td><td class='tok'>%s%s</td><td><span class='st %s'>%s</span></td>"
                "<td><div class='note'>%s</div><div class='votes'>%s</div></td>"
                "<td>%s</td></tr>" % (
                    esc(it.get("id")), esc(it.get("token")), dxt,
                    esc(it.get("status")), esc(it.get("status")),
                    esc(it.get("note")), esc(vtxt),
                    _img_tag(it.get("crop"), crop_width)))
        parts.append("</table>")

    parts.append("<footer>由 req-parser 生成 · 本清单只读，改动请回到解析流程 · "
                 "裁剪图为原图 4 倍放大，便于核对符号与小数位</footer>")
    parts.append("</body></html>")
    return "\n".join(parts)


def dump(doc, out_path, crop_width=260):
    h = render(doc, crop_width)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(h)
    return out_path


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    doc = json.load(open(args[0], encoding="utf-8"))
    out = args[1] if len(args) > 1 else os.path.splitext(args[0])[0] + "_review.html"
    p = dump(doc, out)
    n = (doc.get("counts") or {}).get("review", 0)
    print("[review] %d 项待人工 → %s（%.0f KB）" % (n, p, os.path.getsize(p) / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
