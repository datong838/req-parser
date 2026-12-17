# -*- coding: utf-8 -*-
"""build_layout_overview.py — ① 通道「整体图解」交付物生成器（2026-12-17 升级试点）。

## 解决什么问题
① 通道过去产出的是散明细（有 bbox 但拼不回原图、讲不清、没法向上游交付）。
本脚本把契约里每条带 `position_semantics` 的明细**标回原页坐标**，产出：

  1) <页>_语义整体图.jpg   整页图上逐条标框，按置信/角色着色，能"看着图讲清每条明细在哪、是什么"
  2) 整体图解.html         能力边界声明 + 统计 + 明细清单（位置/角色/置信/规则链/国标/指边能力）

## 诚实边界（写进产物，不回避）
- 框是**文字/条目 bbox**，不是精确尺寸界线；`edge_claim=degraded` 表示只到"位置+角色"，
  不宣称"指到具体边"。low 置信强制标"需人工确认"，不冒充已解析结论。
- 只做呈现，不改任何读数/判定；输入是已完成契约。

用法：
  python scripts/build_layout_overview.py <pdf> <contract.json> <out_dir>
"""
import html
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import page_overview as po  # 复用绘图原语（字体/框缩放/标签避让）

# 置信着色（沿用交付包语义图例：high 绿 / medium 橙 / low 红）
CONF_COLOR = {"high": (27, 138, 58), "medium": (230, 145, 18), "low": (200, 40, 40)}
CONF_MARK = {"high": "●", "medium": "◐", "low": "○"}
PAGE_SIZE = (3507, 2480)   # 与契约 bbox 同口径（300dpi A3）


def _load(pdf, contract_path, out_dir, dpi=170):
    doc = __import__("pymupdf").open(pdf)
    os.makedirs(out_dir, exist_ok=True)
    j = json.load(open(contract_path, encoding="utf-8"))
    return doc, j


def render_page_jpg(doc, j, page_no, out_path, page_size=PAGE_SIZE, dpi=170):
    """渲染一页语义整体图。返回 (ok, n_drawn)。"""
    try:
        if page_no < 1 or page_no > doc.page_count:
            return False, 0
        page = doc[page_no - 1]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = po.Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    except Exception:
        return False, 0
    W, H = img.size
    pw, ph = float(page_size[0]), float(page_size[1])
    sx, sy = W / max(pw, 1.0), H / max(ph, 1.0)

    items = [it for it in j.get("items", [])
             if (it.get("page") or 1) == page_no
             and it.get("position_semantics") and po._valid_bbox(it.get("bbox"))]
    # 顶部图例条
    dr0 = po.ImageDraw.Draw(img)
    f_lg = po._font(max(10, int(W / 110.0)), cjk=True, bold=True)
    line1 = ("语义整体图 · 第 %d 页　|　绿=高置信(规则命中) %d　橙=中置信 %d　红虚线=低置信(需人工) %d"
             % (page_no,
                sum(1 for i in items if i["position_semantics"]["confidence"] == "high"),
                sum(1 for i in items if i["position_semantics"]["confidence"] == "medium"),
                sum(1 for i in items if i["position_semantics"]["confidence"] == "low")))
    line2 = ("框=条目位置(非尺寸界线)；本图只到『位置+角色』(edge_claim=degraded)，"
             "不宣称精确指到某条边；红虚线框(低置信说明/辅标)只画框不写字，逐条见 HTML 清单。")
    _, lh1, _, _ = po._text_size(dr0, line1, f_lg)
    f_hint = po._font(max(9, int(W / 140.0)), cjk=True, bold=False)
    _, lh2, _, _ = po._text_size(dr0, line2, f_hint)
    pad = max(8, int(W / 180.0))
    hdr = pad + lh1 + 4 + lh2 + pad
    canvas = po.Image.new("RGB", (W, H + hdr), (255, 255, 255))
    canvas.paste(img, (0, hdr))
    dr = po.ImageDraw.Draw(canvas)
    dr.text((pad, pad), line1, font=f_lg, fill=po.LEGEND_FG)
    dr.text((pad, pad + lh1 + 4), line2, font=f_hint, fill=po.HINT_FG)
    dr.line((0, hdr - 1, W, hdr - 1), fill=(200, 204, 210), width=1)

    placed, drawn = [], []
    w_line = max(2, int(round(W / 700.0)))
    f_lbl = po._font(max(11, int(W / 105.0)), cjk=True, bold=True)
    # 角色缩写：标签短，减少拥挤
    _SHORT = {"overall_span": "外跨", "major_section": "主断", "cavity_span": "腔跨",
              "wall_run": "壁段", "detail_small": "细部", "title_field": "标题",
              "tech_note": "说明", "bom_item": "明细", "aux_mark": "辅标", "unknown": "?"}
    n_labeled = 0
    for it in items:
        ps = it["position_semantics"]
        conf = ps.get("confidence", "low")
        color = CONF_COLOR.get(conf, CONF_COLOR["low"])
        box = po._vis_box(it["bbox"], sx, sy, W, H, min_px=4.0)
        sh = [box[0], box[1] + hdr, box[2], box[3] + hdr]
        # low 用虚线框（视觉上区分"未定论"）
        if conf == "low":
            _dashed_rect(dr, sh, color, 1)
        else:
            dr.rectangle(sh, outline=color, width=w_line)
        # 标签只给 high/medium 的实质条目；low 文本(说明/辅标)只画框不写字，避免淹没尺寸
        if conf == "low" and ps.get("semantic_role") in ("tech_note", "aux_mark", "unknown"):
            continue
        tok = (it.get("token") or "").strip()[:12]
        role = _SHORT.get(ps.get("semantic_role"), ps.get("role_cn") or "")
        drawn.append((sh, "%s·%s" % (tok, role), color))
        n_labeled += 1

    for box, label, color in drawn:
        po._place_label(dr, box, label, f_lbl, color, placed, W, H + hdr, top=hdr)

    try:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        canvas.save(out_path, quality=88)
    except Exception:
        return False, 0
    return True, len(drawn)


def _dashed_rect(dr, box, color, width, dash=6, gap=4):
    x0, y0, x1, y1 = box
    for x in range(int(x0), int(x1), dash + gap):
        dr.line((x, y0, min(x + dash, x1), y0), fill=color, width=width)
        dr.line((x, y1, min(x + dash, x1), y1), fill=color, width=width)
    for y in range(int(y0), int(y1), dash + gap):
        dr.line((x0, y, x0, min(y + dash, y1)), fill=color, width=width)
        dr.line((x1, y, x1, min(y + dash, y1)), fill=color, width=width)


def _esc(x):
    return html.escape(str(x if x is not None else "—"))


def build_html(j, pdf, out_path, jpgs):
    """产明细清单 HTML：能力边界 + 统计 + 逐条（位置/角色/置信/规则链/国标/指边）。"""
    import collections
    items = [it for it in j.get("items", []) if it.get("position_semantics")]
    conf = collections.Counter(it["position_semantics"].get("confidence") for it in items)
    roles = collections.Counter(it["position_semantics"].get("role_cn") for it in items)
    low_n = conf.get("low", 0)
    rows = []
    for it in items:
        ps = it["position_semantics"]
        mk = CONF_MARK.get(ps.get("confidence"), "○")
        cls = "low" if ps.get("confidence") == "low" else ""
        rows.append(
            "<tr class='%s'><td>%s</td><td class='num'>%s</td><td>%s</td><td>%s</td>"
            "<td>%s</td><td><b>%s%s</b></td><td>%s</td><td class='ev'>%s</td>"
            "<td class='ev'>%s</td></tr>" % (
                cls, _esc(it.get("id")), _esc(it.get("token")),
                _esc(ps.get("region")), _esc(ps.get("orient")),
                _esc(ps.get("semantic_role")), mk, _esc(ps.get("confidence")),
                _esc(ps.get("edge_claim")),
                _esc("；".join(ps.get("evidence") or [])),
                _esc(ps.get("gb_basis"))))
    imgs = "".join(
        "<div class='pg'><h3>第 %d 页 语义整体图</h3><img src='%s' style='width:100%%'></div>"
        % (p, _esc(os.path.basename(fp))) for p, fp in sorted(jpgs.items()))
    doc = """<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>① 通道语义整体图解</title><style>
body{font-family:system-ui,'Microsoft YaHei';margin:0;padding:18px;background:#fafafa;color:#222}
h1{margin:0 0 4px} .sub{color:#666;margin-bottom:14px}
.card{background:#fff;border:1px solid #e0e0e0;border-radius:8px;padding:14px;margin-bottom:14px}
.warn{background:#fff4e5;border-left:4px solid #ff9800;padding:10px 12px;font-size:13px}
.pill{display:inline-block;background:#eef;padding:5px 11px;border-radius:14px;font-size:13px;margin:2px}
table{border-collapse:collapse;width:100%;font-size:12px}
th,td{border:1px solid #e6e6e6;padding:5px 7px;text-align:left;vertical-align:top}
th{background:#f2f2f2;position:sticky;top:0} td.num{font-variant-numeric:tabular-nums}
td.ev{color:#555;font-size:11px} tr.low{background:#fff1f0}
.pg{margin-bottom:18px} .pg img{border:1px solid #ddd;border-radius:6px}
</style></head><body>
<h1>① 矢量+文字层通道 · 语义整体图解</h1>
<div class="sub">来源：__PDF__ ｜ 逐条明细标回原图坐标，解决"散明细拼不回原图、讲不清、没法交付"</div>
<div class="card warn"><b>能力边界（诚实声明）</b>：本图只到「位置 + 语义角色 + 置信 + 规则链」，
<b>不宣称</b>"精确指到某条尺寸界线"（edge_claim 为 degraded/none，无 closed）。
●高置信=规则命中；◐中=半启发；○低=就近启发，<b>必须人工确认</b>（本页 __LOW__ 条）。
国标条款多为待核(confirmed=false)，交付前按原文复核。</div>
<div class="card"><span class="pill">明细 __N__ 条</span>
<span class="pill">高 __HI__ / 中 __MID__ / 低 __LO__</span>
__ROLES__</div>
__IMGS__
<div class="card"><h3>逐条位置明细</h3><table><thead><tr>
<th>ID</th><th>尺寸/文本</th><th>位置(带区·区段)</th><th>方位</th>
<th>语义角色</th><th>置信</th><th>指边能力</th><th>规则链(可回查)</th><th>国标依据</th>
</tr></thead><tbody>__ROWS__</tbody></table></div>
</body></html>"""
    repl = {
        "__PDF__": _esc(os.path.basename(pdf)),
        "__LOW__": str(low_n), "__N__": str(len(items)),
        "__HI__": str(conf.get("high", 0)), "__MID__": str(conf.get("medium", 0)),
        "__LO__": str(low_n),
        "__ROLES__": "".join("<span class='pill'>%s %d</span>" % (_esc(k), v)
                             for k, v in roles.most_common()),
        "__IMGS__": imgs, "__ROWS__": "".join(rows),
    }
    for k, v in repl.items():
        doc = doc.replace(k, v)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("contract")
    ap.add_argument("out_dir")
    a = ap.parse_args()
    doc, j = _load(a.pdf, a.contract, a.out_dir)
    jpgs = {}
    for p in sorted({it.get("page") or 1 for it in j.get("items", [])
                     if it.get("position_semantics")}):
        fp = os.path.join(a.out_dir, "语义整体图_p%d.jpg" % p)
        ok, n = render_page_jpg(doc, j, p, fp)
        if ok:
            jpgs[p] = fp
            print("jpg p%d: %d 条" % (p, n))
    doc.close()
    build_html(j, a.pdf, os.path.join(a.out_dir, "整体图解.html"), jpgs)
    print("html ok ->", a.out_dir)


if __name__ == "__main__":
    main()
