# -*- coding: utf-8 -*-
"""剩余问题详查档案生成器（docs/03-剩余问题详查/）。

## 这份文档要解决的问题

汇总指标（"待人工 90 条""已放行 7 条"）看着干净，但**每一条的成因完全不同**。
2026-12-12 实测就翻过两次车：
  · 先说"7 条已放行 = 客户看到脏数据"，挖下去发现其中 4 条是**同簇孪生条**
    （dup_of 指向同位置的采信条，IoU 0.50~1.00）——同一处交付了两条，一好一坏；
  · 先说"paddle 只是符号丢了"，实际是 `4-5.2±0.1` 被压成 `4520.1`，
    分隔符+小数点+公差**整体被吞**。
所以这里不写结论，只写**可核对的原子事实** + **可追溯的推导**。

## 三个分段（不许混）

| 段 | 内容 | 谁负责 |
|---|---|---|
| 客观事实 | 契约里的原始字段，原样照抄 | 机器（本脚本） |
| 推导 | 为什么落在这个状态，指向具体字段/规则/代码位置 | 机器 + 人工分析，必须标依据 |
| 需你确认 | 数据里没有第二证据、只能看图或要真值的点 | 人 |

## 纪律

- 所有数字从 `contract.json` 提取，**不在脚本里手写任何读数**
- 截图由 bbox 渲染，**bbox 本身可能不准**（r29 实测 6 条按坐标找不到），
  所以每条给两张：`crop` 看内容、`page` 看位置
- 文件名纯 ASCII（r15：文件名含 `±` 导致排查困难）
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT = os.path.join(ROOT, "docs", "03-剩余问题详查")
RAW = os.path.join(OUT, "_原始图纸")

sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import output_contract as oc      # noqa: E402
import annot_grammar as ag        # noqa: E402


# ---------------------------------------------------------------- 工具
def safe(s, n=22):
    s = "".join(c if (c.isalnum() and ord(c) < 128) else "_" for c in str(s or ""))
    s = re.sub(r"_+", "_", s).strip("_")
    return (s or "x")[:n]


def rel(p, start=None):
    """相对路径：默认相对 OUT，但写进子目录文档时必须相对**该文档所在目录**，
    否则链接会多一层（实测踩过：`01-xx/img/a.png` 写在了 `01-xx/` 里的文档中）。"""
    return os.path.relpath(p, start or OUT).replace("\\", "/")


def iou(a, b):
    try:
        a = [float(v) for v in a]
        b = [float(v) for v in b]
    except Exception:
        return 0.0
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def pos_mm(bbox, page_w_px=3508.0, page_h_px=2480.0):
    """px@300 → mm（A4 横向按 297×210 估；仅用于人找位置，不作为精确量）"""
    try:
        x = (float(bbox[0]) + float(bbox[2])) / 2.0 / 300.0 * 25.4
        y = (float(bbox[1]) + float(bbox[3])) / 2.0 / 300.0 * 25.4
        return "%.1f, %.1f" % (x, y)
    except Exception:
        return "-"


def load_all():
    """一次读全部契约，返回 [(需求, 契约目录名, 契约目录, contract)]"""
    out = []
    for cp in sorted(glob.glob(os.path.join(BASE, "*", "解析", "*", "contract.json"))):
        dem = cp.replace(BASE + os.sep, "").split(os.sep)[0]
        sub = os.path.basename(os.path.dirname(cp))
        try:
            doc = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        out.append((dem, sub, os.path.dirname(cp), doc))
    return out


def pdf_of(dem, sub):
    d = os.path.join(BASE, dem)
    for ext in (".pdf", ".PDF"):
        p = os.path.join(d, sub + ext)
        if os.path.exists(p):
            return p
    # 退化：同目录唯一 pdf
    cand = [p for p in glob.glob(os.path.join(d, "*.pdf")) + glob.glob(os.path.join(d, "*.PDF"))
            if os.path.splitext(os.path.basename(p))[0].lower() == sub.lower()]
    return cand[0] if cand else None


# ---------------------------------------------------------------- 渲染
def render_crop(pdf, item, out_png):
    import review_list as R
    p, w, h, dark = R.render_item_png(pdf, item, out_png)
    return p, w, h, dark


def render_page(pdf, item, out_png, target_w=760):
    """整页缩略图 + 红框标出 bbox 位置（红框用 --viz-series-8 的红，固定值仅此处取证用）。"""
    try:
        import pymupdf
        from PIL import Image, ImageDraw
    except Exception:
        return None
    try:
        doc = pymupdf.open(pdf)
        pg = int(item.get("page") or 1)
        if not (1 <= pg <= len(doc)):
            doc.close()
            return None
        page = doc[pg - 1]
        z = 300.0 / 72.0
        scale = target_w / max(1.0, page.rect.width * z)
        pm = page.get_pixmap(dpi=int(300 * scale))
        os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
        pm.save(out_png)
        doc.close()
        img = Image.open(out_png).convert("RGB")
        d = ImageDraw.Draw(img)
        b = [float(v) for v in item["bbox"]]
        box = [b[0] * scale, b[1] * scale, b[2] * scale, b[3] * scale]
        pad = 12
        d.rectangle([box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad],
                    outline=(220, 38, 38), width=3)
        img.save(out_png)
        return out_png
    except Exception:
        return None


# ---------------------------------------------------------------- 成因推导（机械规则）
def cause_of(it, idx, doc, neigh=None):
    """返回 (成因分类, 依据说明)。只写能由字段直接支撑的。"""
    dup = it.get("dup_of")
    l4 = it.get("l4") or {}
    st = it.get("status") or ""
    rc = l4.get("reason_code") or ""
    if dup and idx.get(dup):
        t = idx[dup]
        i = iou(it["bbox"], t["bbox"])
        return ("同簇孪生条",
                "`dup_of=%s` 指向同位置的采信条 `%s`（IoU=%.2f，status=%s）。"
                "去重逻辑把本条的 `review_required` 置 False（原条已在交付里），"
                "**但本条自己也仍在 items 里、照样进交付清单** → 同一处两条。"
                % (dup, t.get("token"), i, t.get("status")))
    if neigh:
        n0 = neigh[0]
        other = set(n0["engines"]) - set(it.get("sources") or [])
        if other and n0["iou"] >= 0.5 and (n0["token"] or "").strip() != (it.get("token") or "").strip():
            return ("同位置异读数未配对",
                    "同位置 IoU=%.2f 处另有一条 `%s`（引擎 %s，status=%s，nominal=%s）。"
                    "**两家都读到了同一处，只是读数不同** → 本该进 `C004_CONTRADICT`（两家二选一），"
                    "却被拆成两条各自 `C001_SINGLE_SOURCE`。"
                    "机理：聚类按 bbox 分簇，两条 bbox 不完全重合（IoU %.2f < 1）→ 各自成簇、各自只有一票。"
                    % (n0["iou"], n0["token"], "/".join(n0["engines"]), n0["status"],
                       ("（无值）" if n0["nominal"] is None else n0["nominal"]), n0["iou"]))
    if st == "DIRECT":
        return ("L0 直读通道",
                "`status=DIRECT`：走 `crosscheck.direct()` 文本层直读，"
                "该通道**固定 `review_required=False`**（src/crosscheck.py 的 direct()），"
                "所以形态再怪也不会进待人工。")
    if rc == "C029_XENGINE_CONFIRM":
        return ("跨引擎重读已确认",
                "`l4.reason_code=C029_XENGINE_CONFIRM`：另一引擎重读后数值签名与单源值全等 → 升格放行。"
                "放行是对的；**问题在解析器**：`parse_dimension` 不认该后缀，"
                "所以 `dimension.nominal` 仍为空。")
    if re.match(r"^[（(]\s*\d+(?:\.\d+)?\s*[)）]$", (it.get("token") or "").strip()):
        return ("成对括号参考尺寸（未取值）",
                "括号在工程图里表示**参考尺寸**（不检验，但数值是真的）。本条在 `other` 域，"
                "`parse_dimension` 也不剥括号 → `nominal` 为空。"
                "要做需**连域一起改**（= 新增一条交付尺寸），且部分条目可能是注释编号（如 `(2)`），"
                "有歧义 → 未做。")
    if re.match(r"^[（(]\s*\d+(?:\.\d+)?\s*[)）]$", (it.get("token") or "").strip()):
        return ("成对括号参考尺寸（未取值）",
                "括号在工程图里表示**参考尺寸**（不检验，但数值是真的）。本条在 `other` 域，"
                "`parse_dimension` 也不剥括号 → `nominal` 为空。"
                "要做需**连域一起改**（= 新增一条交付尺寸），且部分条目可能是注释编号（如 `(2)`），"
                "有歧义 → 未做。")
    if st == "ACCEPT" and (it.get("dimension") or {}).get("nominal") is None:
        p = ag.parse(it.get("token") or "")
        legal = ag.legal(p) if p.get("ok") else (False, "parse_fail")
        return ("多引擎一致但形态非法",
                "`status=ACCEPT`（%d 家一致）→ 无需仲裁直接交付；"
                "但 `annot_grammar.legal()` 判 `%s`，`parse_dimension` 也给不出名义值。"
                % (len(it.get("sources") or []), legal[1]))
    _RC = {
        "C004_CONTRADICT": ("两家读数不同（已配对成冲突）",
                            "契约 `status=CONFLICT`：两家在同一位置给出**不同**内容 → 已正确进入冲突队列，"
                            "人工只需二选一。这是设计预期行为，不是缺陷。"),
        "C009_OFFSET_AMBIGUOUS": ("单侧公差（缺另一半偏差）",
                                  "契约只读到一侧偏差（如 `+0.1`），缺下偏差 → 无法确定公差带，"
                                  "`legal()` 因此不收。需人确认另一侧是 0 还是漏读。"),
        "C014_GEOM_AUTHORITY_CONFLICT": ("STP 量测与读数矛盾",
                                         "STP 数模量出的几何量与该处读数不一致（`C014`）→ 二者必有一错，"
                                         "需人判断是读数错还是数模版本不对。"),
        "C020_GRAMMAR_FILTER": ("语法层拒收",
                                "`annot_grammar.legal()` 判形态非法（如一条标注出现两种公差写法），"
                                "语义上不可能是合法尺寸 → 交人工确认原文。"),
        "C023_OCR_NOISE_FRAGMENT": ("OCR 碎片（形态非法）",
                                    "形态上不构成一条尺寸（如数量后接裸零、残片），"
                                    "`legal()` 判为噪声片段 → 交人工确认是否判废。"),
    }
    if rc in _RC:
        return _RC[rc]
    _RC = {
        "C004_CONTRADICT": ("两家读数不同（已配对成冲突）",
                            "契约 `status=CONFLICT`：两家在同一位置给出**不同**内容 → 已正确进入冲突队列，"
                            "人工只需二选一。这是设计预期行为，不是缺陷。"),
        "C009_OFFSET_AMBIGUOUS": ("单侧公差（缺另一半偏差）",
                                  "契约只读到一侧偏差（如 `+0.1`），缺下偏差 → 无法确定公差带，"
                                  "`legal()` 因此不收。需人确认另一侧是 0 还是漏读。"),
        "C014_GEOM_AUTHORITY_CONFLICT": ("STP 量测与读数矛盾",
                                         "STP 数模量出的几何量与该处读数不一致（`C014`）→ 二者必有一错，"
                                         "需人判断是读数错还是数模版本不对。"),
        "C020_GRAMMAR_FILTER": ("语法层拒收",
                                "`annot_grammar.legal()` 判形态非法（如一条标注出现两种公差写法），"
                                "语义上不可能是合法尺寸 → 交人工确认原文。"),
        "C023_OCR_NOISE_FRAGMENT": ("OCR 碎片（形态非法）",
                                    "形态上不构成一条尺寸（如数量后接裸零、残片），"
                                    "`legal()` 判为噪声片段 → 交人工确认是否判废。"),
    }
    if rc in _RC:
        return _RC[rc]
    if st == "STRUCT_EVIDENCE":
        return ("结构通道读到的尺寸",
                "`status=STRUCT_EVIDENCE`：来自 L3 结构通道（技术要求/表格），"
                "按 §M6 **不参与尺寸投票**，因此永远单源、也不会被仲裁升格。")
    if rc == "C001_SINGLE_SOURCE":
        return ("真单源（同位置无其它读数）",
                "`status=SINGLE` 且**同位置（IoU>0.35）没有任何其它条目** → 另一家引擎在该处完全没输出，"
                "不是「读错」，是「没读到」。这类只能靠重读或人眼，不能靠配对。")
    if rc == "C001_SINGLE_SOURCE":
        return ("真单源（同位置无其它读数）",
                "`status=SINGLE` 且**同位置（IoU>0.35）没有任何其它条目** → 另一家引擎在该处完全没输出，"
                "不是「读错」，是「没读到」。这类只能靠重读或人眼，不能靠配对。")
    return ("其它", "无自动化规则可覆盖，见「需你确认」。")


# ---------------------------------------------------------------- 单条文档
TPL = """# {title}

> 桶：**{bucket}** ｜ 需求：**{dem}** ｜ 条目 id：`{iid}`
> 本文档由 `scripts/issue_dossier.py` 生成，**所有读数原样取自 contract.json**，未手写。

## 一、定位（客观）

| 项 | 值 |
|---|---|
| 需求 | {dem} |
| 原始 PDF | [`{pdf_rel}`]({pdf_rel}) |
| 契约目录 | `{sub}` |
| 页 | {page} |
| bbox（px@300） | `{bbox}` |
| bbox 宽 | {bw} |
| bbox 高 | {bh} |
| 裁剪图像素 | {crop_px} |
| 裁剪图墨迹占比 | {ink} |

{warn}
| 中心位置（mm，粗算） | {pos} |
| 问题处裁剪 | ![crop]({crop_rel}) |
| 整页定位（红框） | ![page]({page_rel}) |

## 二、客观事实（契约原样，未改动）

| 字段 | 值 |
|---|---|
| 交付读数 `token` | `{token}` |
| `domain` | `{domain}` |
| `status` | `{status}` |
| `review_required` | `{rev}` |
| `l4.reason_code` | `{rc}` |
| `l4.decision` | `{dec}` |
| `sources`（读到它的引擎） | `{sources}` |
| `votes`（逐引擎原始读数） | `{votes}` |
| `dimension` | `{dim}` |
| `dup_of` | `{dup}` |
| `conf` | `{conf}` |
| `note` | {note} |
| `extra` | `{extra}` |

## 三、同位置旁证（IoU > 0.35 的其它条目）

{neigh}

## 四、推导：它为什么是现在这个样子

**成因分类：{cause}**

{basis}

## 五、破坏形态

{damage}

## 六、需你确认

{asks}

## 七、备注

{remarks}
"""


def damage_of(it, neigh):
    """只写能由读数差直接支撑的形态描述（不含看图结论）。"""
    tok = (it.get("token") or "").strip()
    lines = []
    dm = it.get("dimension") or {}
    if dm.get("nominal") is None:
        lines.append("- `parse_dimension` 对整串给不出名义值（`mode=%r`）→ 交付的是「没有数值的尺寸」。"
                     % (dm.get("mode"),))
    for n in neigh:
        a, b = tok, (n["token"] or "").strip()
        if a and b and a != b:
            sa, sb = set(a), set(b)
            lost = "".join(c for c in b if c not in sa and not c.isspace())
            gained = "".join(c for c in a if c not in sb and not c.isspace())
            bits = []
            if lost:
                bits.append("本条**缺少** `%s`" % lost)
            if gained:
                bits.append("本条**多出** `%s`" % gained)
            if not bits:
                bits.append("字符集合相同但顺序不同")
            role = "采信条" if n["status"] == "ACCEPT" else "同位置候选条"
            lines.append("- 对照%s `%s`（引擎 %s，status=%s，nominal=%s）：%s；长度 %d → %d。"
                         % (role, b, "/".join(n["engines"]), n["status"],
                            "—" if n["nominal"] is None else n["nominal"],
                            "，".join(bits), len(b), len(a)))
            if "±" in a and "±" not in b:
                lines.append("  - 判断：**本条保留了公差符号 `±`，对照条没有** → 该处的真实读数更可能在本条。")
            elif "±" in b and "±" not in a:
                lines.append("  - 判断：**对照条保留了公差符号 `±`，本条没有** → 该处的真实读数更可能在对照条。")
    if not lines:
        lines.append("- 无。同位置没有其它读数可比，无法从数据推出破坏形态。")
    return "\n".join(lines)


def gen_item(bucket, dem, sub, item, doc, out_dir, img_dir):
    idx = {x.get("id"): x for x in doc.get("items") or []}
    pdf = pdf_of(dem, sub)
    stem = "%s_%s" % (item.get("id") or "noid", safe(item.get("token")))
    crop_rel = page_rel = "-"
    crop_px = "-"
    ink = "-"
    warn = ""
    if pdf:
        pdf_copy = os.path.join(RAW, dem, os.path.basename(pdf))
        os.makedirs(os.path.dirname(pdf_copy), exist_ok=True)
        if not os.path.exists(pdf_copy):
            shutil.copy2(pdf, pdf_copy)
        pdf_rel = rel(pdf_copy, out_dir)
        c = render_crop(pdf_copy, item, os.path.join(img_dir, stem + "_crop.png"))
        p = render_page(pdf_copy, item, os.path.join(img_dir, stem + "_page.png"))
        if c[0]:
            crop_rel = rel(c[0], out_dir)
            crop_px = "%d × %d（含 pad 30、zoom 3）" % (c[1], c[2])
            ink = "**%.2f%%**" % (c[3] * 100)
            if c[3] < 0.02:
                warn = ("> ⚠ **bbox 可能不准**：裁剪图墨迹仅 %.2f%%。"
                        "这不是「图上是空白」，而是**框住了空白区或框得过大**（r29 已实测同类）。\n"
                        "> 请以左侧整页红框图为准判断位置；该条的 bbox / 截图不能当作原文位置的证明。\n"
                        % (c[3] * 100))
        if p:
            page_rel = rel(p, out_dir)
        bw = "%.1f px（%.1f mm）" % (float(item["bbox"][2]) - float(item["bbox"][0]),
                                    (float(item["bbox"][2]) - float(item["bbox"][0])) / 300.0 * 25.4)
        bh = "%.1f px（%.1f mm）" % (float(item["bbox"][3]) - float(item["bbox"][1]),
                                    (float(item["bbox"][3]) - float(item["bbox"][1])) / 300.0 * 25.4)
    else:
        pdf_rel = "-"
        bw = bh = "-"

    neigh = []
    for x in doc.get("items") or []:
        if x.get("id") == item.get("id") or x.get("page") != item.get("page"):
            continue
        v = iou(item["bbox"], x.get("bbox") or [0, 0, 0, 0])
        if v > 0.35:
            neigh.append({"id": x.get("id"), "token": x.get("token"), "iou": round(v, 2),
                          "domain": x.get("domain"), "status": x.get("status"),
                          "engines": list((x.get("votes") or {}).keys()),
                          "nominal": (x.get("dimension") or {}).get("nominal")})
    neigh.sort(key=lambda r: -r["iou"])
    if neigh:
        nb = ["| id | token | domain | status | 引擎票 | nominal | IoU |", "|---|---|---|---|---|---|---:|"]
        for n in neigh:
            nb.append("| `%s` | `%s` | %s | %s | %s | %s | %.2f |" % (
                n["id"], n["token"], n["domain"], n["status"],
                "/".join(n["engines"]),
                "—" if n["nominal"] is None else n["nominal"], n["iou"]))
        neigh_md = "\n".join(nb)
    else:
        neigh_md = "（同页无 IoU>0.35 的其它条目）"

    cause, basis = cause_of(item, idx, doc, neigh)
    asks = ["- 小图（`%s`）是否确实是该标注？" % crop_rel]
    if (item.get("dimension") or {}).get("nominal") is None:
        asks.append("- 该处的真实读数是什么？（契约给不出，需看图或真值）")
    if neigh:
        asks.append("- 它与同位置（IoU %.2f）的 `%s` 是同一处标注、还是相邻两处？"
                    % (neigh[0]["iou"], neigh[0]["token"]))
    remarks = []
    if item.get("dup_of"):
        remarks.append("- `dup_of=%s`：本条被当作重复条处理。" % item["dup_of"])
    nte = (item.get("note") or "").strip()
    if nte:
        remarks.append("- 契约 note：%s" % nte.replace("|", "\\|"))

    md = TPL.format(
        title="%s · %s · `%s`" % (item.get("id"), dem, (item.get("token") or "")[:24]),
        bucket=bucket, dem=dem, iid=item.get("id"), pdf_rel=pdf_rel, sub=sub,
        page=item.get("page"), bbox="[%s]" % ", ".join("%.1f" % float(v) for v in item["bbox"]),
        bw=bw, bh=bh, crop_px=crop_px, ink=ink, warn=warn, pos=pos_mm(item["bbox"]),
        crop_rel=crop_rel, page_rel=page_rel,
        token=(item.get("token") or "").replace("|", "\\|"),
        domain=item.get("domain"), status=item.get("status"), rev=item.get("review_required"),
        rc=((item.get("l4") or {}).get("reason_code") or "-"),
        dec=((item.get("l4") or {}).get("decision") or "-"),
        sources=json.dumps(item.get("sources"), ensure_ascii=False),
        votes=json.dumps(item.get("votes"), ensure_ascii=False).replace("|", "\\|"),
        dim=json.dumps(item.get("dimension"), ensure_ascii=False).replace("|", "\\|"),
        dup=item.get("dup_of") or "-", conf=item.get("conf"),
        note=(item.get("note") or "-").replace("|", "\\|"),
        extra=json.dumps(item.get("extra"), ensure_ascii=False)[:400].replace("|", "\\|"),
        neigh=neigh_md, cause=cause, basis=basis,
        damage=damage_of(item, neigh), asks="\n".join(asks),
        remarks="\n".join(remarks) or "-")
    os.makedirs(out_dir, exist_ok=True)
    fn = os.path.join(out_dir, stem + ".md")
    with open(fn, "w", encoding="utf-8") as f:
        f.write(md)
    return fn, {"id": item.get("id"), "token": item.get("token"), "dem": dem,
                "doc": os.path.abspath(fn),
                "crop": os.path.abspath(os.path.join(out_dir, crop_rel)) if crop_rel != "-" else "-",
                "cause": cause,
                "status": item.get("status"), "rev": item.get("review_required")}


# ---------------------------------------------------------------- 桶
def bucket_items(allc):
    b1, b2, b3, b4 = [], [], [], []
    for dem, sub, pdir, doc in allc:
        for it in doc.get("items") or []:
            if (it.get("domain") or "") != "dimension":
                continue
            dm = it.get("dimension") or {}
            bad = dm.get("nominal") is None or dm.get("mode") in (None, "none")
            if not bad:
                continue
            if it.get("review_required"):
                b2.append((dem, sub, doc, it))
            else:
                b1.append((dem, sub, doc, it))
    for dem, sub, pdir, doc in allc:
        for it in doc.get("review_queue") or []:
            b3.append((dem, sub, doc, it))
    # 不可自动化 13 条 = 成对括号 6（other 域）+ D 档 7（已在 b1 里）
    seen = {id(x[3]) for x in b1}
    for dem, sub, pdir, doc in allc:
        for it in doc.get("items") or []:
            if (it.get("domain") or "") == "other" and re.match(
                    r"^[（(]\s*\d+(?:\.\d+)?\s*[)）]$", (it.get("token") or "").strip()):
                b4.append((dem, sub, doc, it))
    return b1, b2, b3, b4, seen


def write_index(path, title, rows, note=""):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    L = ["# %s" % title, "", note, "",
         "| # | 需求 | 条目 id | 读数 | status | 已放行 | 成因分类 | 详查文档 | 问题处截图 |",
         "|---:|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        d0 = os.path.dirname(os.path.abspath(path))
        L.append("| %d | %s | `%s` | `%s` | %s | %s | %s | [`%s`](%s) | ![](%s) |" % (
            i, r["dem"], r["id"], (r["token"] or "").replace("|", "\\|"), r["status"],
            "是" if not r["rev"] else "**否**", r["cause"],
            os.path.basename(r["doc"]),
            os.path.relpath(r["doc"], d0).replace("\\", "/"),
            os.path.relpath(r["crop"], d0).replace("\\", "/") if r["crop"] != "-" else "-"))
    if rows:
        import collections as _c
        cnt = _c.Counter(r["cause"] for r in rows)
        L += ["", "**成因分布**（同一原因码下仍然五花八门，逐条看文档）：", "",
              "| 成因分类 | 条数 |", "|---|---:|"]
        for k, v in cnt.most_common():
            L.append("| %s | %d |" % (k, v))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    return len(rows)


def _neigh_of(it, doc, thr=0.35):
    out = []
    for x in doc.get("items") or []:
        if x.get("id") == it.get("id") or x.get("page") != it.get("page"):
            continue
        v = iou(it.get("bbox") or [0, 0, 0, 0], x.get("bbox") or [0, 0, 0, 0])
        if v > thr:
            out.append({"id": x.get("id"), "token": x.get("token"), "iou": round(v, 2),
                        "status": x.get("status"),
                        "engines": list((x.get("votes") or {}).keys()),
                        "nominal": (x.get("dimension") or {}).get("nominal")})
    out.sort(key=lambda r: -r["iou"])
    return out


def stem_of(item):
    return "%s_%s" % (item.get("id") or "noid", safe(item.get("token")))


def link_row(dem, item, cause, doc_abs, crop_abs):
    return {"id": item.get("id"), "token": item.get("token"), "dem": dem,
            "doc": doc_abs, "crop": crop_abs, "cause": cause,
            "status": item.get("status"), "rev": item.get("review_required")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="all", help="01|02|03|04|05|all")
    a = ap.parse_args()
    allc = load_all()
    b1, b2, b3, b4, _ = bucket_items(allc)
    os.makedirs(OUT, exist_ok=True)

    # 原始图纸：全量拷贝（无论生成哪个桶）
    cmap = {dem: sub for dem, sub, _p, _d in allc}
    for dem in sorted(cmap):
        for p_ in glob.glob(os.path.join(BASE, dem, "*.pdf")) + glob.glob(os.path.join(BASE, dem, "*.PDF")):
            dst = os.path.join(RAW, dem, os.path.basename(p_))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if not os.path.exists(dst):
                shutil.copy2(p_, dst)
    print("原始图纸已拷贝 %d 个 PDF → %s" % (len(glob.glob(os.path.join(RAW, "*", "*"))), rel(RAW)))

    # ---- 第一遍：真正建单条档案的两个桶 ----
    d1 = os.path.join(OUT, "01-已放行无值_7条")
    rows1, where = [], {}
    for dem, sub, doc, it in b1:
        fn, r = gen_item("01-已放行无值（dimension 域 · 已放行 · 无名义值）",
                         dem, sub, it, doc, d1, os.path.join(d1, "img"))
        rows1.append(r)
        where[it.get("id")] = (r["doc"], r["crop"])
    write_index(os.path.join(d1, "README.md"), "01 · 已放行无值（%d 条）" % len(rows1), rows1,
                "这些条目**已经交付出去**，但 `dimension.nominal` 为空。\n"
                "其中多数不是「没人管」，而是**同簇孪生条**（`dup_of` 指向同位置的采信条）"
                "—— 同一处交付两条，一好一坏。逐条见下。")
    print("01 生成 %d 份" % len(rows1))

    base3 = os.path.join(OUT, "03-待人工90条")
    groups = {}
    for dem, sub, doc, it in b3:
        rc = ((it.get("l4") or {}).get("reason_code") or "无码")
        groups.setdefault(rc, []).append((dem, sub, doc, it))
    allrows3 = []
    for rc in sorted(groups):
        d = os.path.join(base3, "%s_%d" % (rc, len(groups[rc])))
        rows = []
        for dem, sub, doc, it in groups[rc]:
            fn, r = gen_item("03-待人工 · %s" % rc, dem, sub, it, doc, d, os.path.join(d, "img"))
            rows.append(r)
            where[it.get("id")] = (r["doc"], r["crop"])
        write_index(os.path.join(d, "README.md"), "%s（%d 条）" % (rc, len(rows)), rows)
        allrows3.extend(rows)
        print("03/%-28s 生成 %d 份" % (rc, len(rows)))
    write_index(os.path.join(base3, "README.md"),
                "03 · 待人工 %d 条（按原因码分小类）" % len(allrows3), allrows3)

    # ---- 04b：成对括号（other 域，不在 01/02/03 里）----
    d4b = os.path.join(OUT, "04-不可自动化_13条", "成对括号_6条")
    rows4b = []
    for dem, sub, doc, it in b4:
        fn, r = gen_item("04-不可自动化 · 成对括号参考尺寸（在 other 域，未做）",
                         dem, sub, it, doc, d4b, os.path.join(d4b, "img"))
        rows4b.append(r)
        where[it.get("id")] = (r["doc"], r["crop"])
    write_index(os.path.join(d4b, "README.md"),
                "04b · 成对括号参考尺寸 %d 条" % len(rows4b), rows4b,
                "它们在 `other` 域、`nominal=None`。要做得连**域**一起改（= 新增交付条目），"
                "且部分条目有歧义（可能是注释编号），因此未做。")
    print("04b 生成 %d 份" % len(rows4b))

    # ---- 02 / 04a：只做索引，链接到上面已建的档案（不重复建档）----
    d2 = os.path.join(OUT, "02-尺寸域待人工_8条")
    r2 = []
    for dem, sub, doc, it in b2:
        w = where.get(it.get("id"))
        if not w:
            continue
        cause, _ = cause_of(it, {x.get("id"): x for x in doc.get("items") or []}, doc,
                            _neigh_of(it, doc))
        r2.append(link_row(dem, it, cause, w[0], w[1]))
    write_index(os.path.join(d2, "README.md"), "02 · 尺寸域待人工（%d 条）" % len(r2), r2,
                "**视图页**：这 %d 条同时在 `03-待人工90条/` 里，单条档案只建了一份，"
                "这里只做「尺寸域无值」这个视角的索引。" % len(r2))
    print("02 索引 %d 行（档案复用 03）" % len(r2))

    d4a = os.path.join(OUT, "04-不可自动化_13条", "D档_7条_证据不足")
    r4a = []
    for dem, sub, doc, it in b1:
        w = where.get(it.get("id"))
        if not w:
            continue
        cause, _ = cause_of(it, {x.get("id"): x for x in doc.get("items") or []}, doc,
                            _neigh_of(it, doc))
        r4a.append(link_row(dem, it, cause, w[0], w[1]))
    write_index(os.path.join(d4a, "README.md"),
                "04a · D 档 %d 条（证据不足，明确不动）" % len(r4a), r4a,
                "**视图页**：这 %d 条就是 `01-已放行无值_7条/` 里那 7 条，档案只建一份。"
                "这里给的是「为什么判不了」的视角：bbox / 旁证 / 引擎票 / 紧邻几何四类证据已用尽。"
                % len(r4a))
    print("04a 索引 %d 行（档案复用 01）" % len(r4a))

    # ---- 05：外部依赖（需求级，无条目粒度）----
    if a.only in ("05", "all"):
        gen_ext_dependency(allc)
    return 0


def gen_ext_dependency(allc):
    """未注公差：**按需求**一份（一个需求可能有多个 PDF，逐个列出事实）。"""
    d5 = os.path.join(OUT, "05-外部依赖_未注公差")
    os.makedirs(d5, exist_ok=True)
    by_dem = {}
    for dem, sub, pdir, doc in allc:
        by_dem.setdefault(dem, []).append((sub, doc))

    rows = []
    for dem in sorted(by_dem):
        fn = os.path.join(d5, "%s.md" % safe(dem, 16))
        md = ["# 未注公差 · %s" % dem, "",
              "> 外部依赖：判定「图上一处尺寸没写公差」的合规值，需要 GB/T 1804 等级表"
              "＋该图的等级声明。**代码只能找出「说明」和「表」，不能替客户选等级。**", "",
              "## 客观事实（逐 PDF）", "",
              "| PDF | 公差表档数 | 有未注说明 | 有国标号 | tol_tables 档位 |",
              "|---|---:|---|---|---|"]
        for sub, doc in by_dem[dem]:
            tts = (doc.get("extra") or {}).get("tol_tables") or []
            txt = " ".join((x.get("token") or "") for x in (doc.get("items") or [])
                           if (x.get("domain") or "") in ("text", "text_en", "kv"))
            has_note = bool(re.search(r"未注|UNLESS OTHERWISE|STANDARD TOLERANCE|一般公差", txt, re.I))
            has_std = bool(re.search(r"GB/?T\s*1804|GB/T\s*1184", txt, re.I))
            ranges = []
            for t in tts:
                for e in (t.get("entries") or []):
                    if e.get("range"):
                        ranges.append("`%s`" % e["range"])
            md.append("| `%s` | %d | %s | %s | %s |" % (
                sub, len(tts), "是" if has_note else "**否**",
                "是" if has_std else "否", ", ".join(ranges) or "无"))
            rows.append({"dem": dem, "sub": sub, "doc": fn, "tt": len(tts),
                         "note": has_note, "std": has_std})
        md += ["", "## 缺什么", ""]
        n_tt = sum(1 for r in rows if r["dem"] == dem and r["tt"])
        n_note = sum(1 for r in rows if r["dem"] == dem and r["note"])
        if not n_note:
            md.append("- 缺「未注公差说明」原文 → 无法确认该图执行哪一档。")
        else:
            md.append("- 有未注说明；说明指向的档位与 `tol_tables` 的对应关系仍需人工确认。")
        if not n_tt:
            md.append("- 缺公差表本体 → 即使知道等级也查不到具体公差值。")
        else:
            md.append("- 有公差表；需确认 `general` / `孔` / `axis` 三列分别作用于哪类尺寸。")
        md += ["", "## 需你确认", "",
               "- 该图执行 GB/T 1804 的哪一档（f 精密 / m 中等 / c 粗糙 / v 很粗）？",
               "- 表里三列的选择规则是什么？", ""]
        with open(fn, "w", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")

    L = ["# 05 · 外部依赖：未注公差（%d 个需求）" % len(by_dem), "",
         "这不是解析问题，是**知识库问题**。", "",
         "| 需求 | 契约目录 | 公差表档数 | 有未注说明 | 有国标号 | 文档 |",
         "|---|---|---:|---|---|---|"]
    seen = set()
    for r in rows:
        L.append("| %s | `%s` | %d | %s | %s | %s |" % (
            r["dem"], r["sub"], r["tt"], "是" if r["note"] else "**否**",
            "是" if r["std"] else "否",
            "[`%s.md`](%s.md)" % (safe(r["dem"], 16), safe(r["dem"], 16)) if r["dem"] not in seen else "同上"))
        seen.add(r["dem"])
    with open(os.path.join(d5, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("05 生成 %d 份（按需求）" % len(by_dem))


if __name__ == "__main__":
    sys.exit(main())
