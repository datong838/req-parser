# -*- coding: utf-8 -*-
"""DWG 矢量直读 → 契约。

## 为什么需要这条通道

用户定的规则（2026-12-14）：客户资料应当**可精确解析**就是最好的，
不能因为"没有 PDF"就判成"没料"。

8 557 实测：目录只有 `.dwg` + `.stp`，但 DWG 里
  118 个 DIMENSION（上下两视图各一套，文本 45 种）
  6 档标准公差表（A/B 两列，逐格独立 TEXT）
  10 个 TOLERANCE 形位公差框
  技术要求 / 标题栏 / 视图说明
**这是完整的需求描述，而且比 PDF 更精确**（矢量原生，无 OCR 误差）。

旧实现 `run_dwg` 只做 `dxf_channel.read()` 就停手，token 停在 dwg_l0.json，
理由是"bbox 是 DWG 模型空间、coord.py 无该空间"。本模块补上这件事。

## 坐标口径

契约要求 `coord.space == "page_px@300"`（A4 300dpi = 3507×2480）。
DWG 是模型空间（8 557 实测 x 3314~6268、y 1521~3542），
所以本模块做一次**等比缩放 + 居中 + Y 翻转**：
  s = min(page_w / frame_w, page_h / frame_h)
  px = ox + (mx - x0) * s
  py = oy + (y1 - my) * s      ← CAD 的 y 向上，图像 y 向下

映射参数写进 `coord.map`（frame/scale/origin），可复核。
原始模型坐标保留在 item 的 `model_bbox`，不丢证据。

## 确定性

DWG 的 DIMENSION 文字是 CAD 文件里存的原生字符串（`%%c28%%p0.2` → `φ28±0.2`），
不是 OCR 猜的。所以状态用 `DIRECT`（同 L0_TEXT 的道理），不标 SINGLE。
—— 这与"单源 VLM 读数"不是一回事：那是模型猜，这是文件里写着。
"""
import json
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import dxf_channel as DC          # noqa: E402
import output_contract as OC      # noqa: E402
from crosscheck import domain_of  # noqa: E402

PAGE_W, PAGE_H = 3507, 2480       # A4 300dpi
ROUTE = "L0_DWG"

# 形位公差符号（GB/T 1182-2018 表1；与 config/lexicon.json 的 gt_symbols 同源）
_TOL_GLYPHS = {
    "⏤": "直线度", "⏥": "平面度", "○": "圆度", "⌭": "圆柱度",
    "⌒": "线轮廓度", "⌓": "面轮廓度", "∥": "平行度", "⊥": "垂直度",
    "∠": "倾斜度", "⌖": "位置度", "◎": "同轴度", "⌯": "对称度",
    "↗": "圆跳动", "⌰": "全跳动",
}


def frame_of(doc):
    """取图纸图框范围：所有 LINE 的外包。

    DWG 的图纸边界通常是最大的矩形框线。实测 8 557：
      x 3314~6268（宽 2954）、y 1521~3542（高 2021），比例 1.462 ≈ A4 横向 1.414。
    没有 LINE 时退化为全实体 extents；仍取不到则返回 None（调用方报错，不猜）。
    """
    xs, ys = [], []
    for e in doc.modelspace():
        if e.dxftype() != "LINE":
            continue
        try:
            xs += [e.dxf.start.x, e.dxf.end.x]
            ys += [e.dxf.start.y, e.dxf.end.y]
        except Exception:
            continue
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def map_bbox(bbox, frame, page=(PAGE_W, PAGE_H), pad_ratio=0.0):
    """模型空间 bbox → page_px@300。返回 (bbox, meta)。

    等比缩放并居中；pad_ratio>0 时在四周留白（避免贴边）。
    """
    if not bbox or len(bbox) != 4 or not frame:
        return bbox, None
    x0, y0, x1, y1 = frame
    fw, fh = x1 - x0, y1 - y0
    if fw <= 0 or fh <= 0:
        return bbox, None
    pw, ph = page
    if pad_ratio:
        pw_e, ph_e = pw * (1 - 2 * pad_ratio), ph * (1 - 2 * pad_ratio)
        ox_base, oy_base = pw * pad_ratio, ph * pad_ratio
    else:
        pw_e, ph_e = pw, ph
        ox_base = oy_base = 0.0
    s = min(pw_e / fw, ph_e / fh)
    ox = ox_base + (pw_e - fw * s) / 2
    oy = oy_base + (ph_e - fh * s) / 2

    def _x(v):
        return ox + (v - x0) * s

    def _y(v):
        return oy + (y1 - v) * s

    bx = [_x(bbox[0]), _y(bbox[1]), _x(bbox[2]), _y(bbox[3])]
    bx = [round(bx[0], 2), round(bx[1], 2), round(bx[2], 2), round(bx[3], 2)]
    # 归一化到左上/右下顺序（Y 翻转后需要重新排序）
    out = [min(bx[0], bx[2]), min(bx[1], bx[3]), max(bx[0], bx[2]), max(bx[1], bx[3])]
    meta = {"frame": [round(v, 2) for v in frame], "scale": round(s, 6),
            "origin": [round(ox, 2), round(oy, 2)], "src": "dwg_model"}
    return out, meta


def read_tolerances(doc, frame):
    """读 TOLERANCE 实体（特征控制框）。

    旧 `dxf_channel.read()` 不处理 TOLERANCE，8 557 的 10 个全丢。

    **实测这 10 个不是形位公差**：内容分别是 `C1`/`C2`（倒角）和 `A`/`B`/`D`/`E`（基准标记），
    上下两视图各一套。所以不能一律标 form_tol，要按内容分：
      `C<数字>`  → chamfer（倒角）
      单字母     → datum（基准记号，按 D-24 不进标注队列）
      其余       → form_tol

    内容取自 `dxf.content`，格式是 `%%v` 分隔的槽位（`%%v%%v%%vC1%%v%%v` → 有效段 `C1`）。
    旧实现读 `dxf.text` 拿不到（TOLERANCE 没有 text 属性），所以全空。
    """
    out = []
    for e in doc.modelspace():
        if e.dxftype() != "TOLERANCE":
            continue
        raw = ""
        try:
            raw = e.dxf.get("content", "") or ""
        except Exception:
            pass
        parts = [p.strip() for p in raw.split("%%v") if p.strip()]
        text = "|".join(parts)
        pos = None
        try:
            ip = e.dxf.insert
            pos = (ip.x, ip.y)
        except Exception:
            pass
        out.append({"raw": raw, "text": text, "parts": parts, "pos": pos,
                    "kind": _gdt_kind(text)})
    return out


def _gdt_kind(text):
    """特征控制框的类型：chamfer / datum / form_tol。"""
    t = (text or "").strip()
    if not t:
        return "form_tol"
    if re.fullmatch(r"[Cc]\s*\d+(?:\.\d+)?", t):
        return "chamfer"
    if re.fullmatch(r"[A-Z]{1,2}\d?", t):
        return "datum"
    return "form_tol"


def normalize_dim_text(text):
    """把 CAD 的写法归一成解析器认的形式（**只归一，不改数值**）。

    实测 8 557 两种写法 `parse_dimension` 认不出：

    ① `7.1+0.1^ -0.3;`
       `^` 是 AutoCAD 堆叠公差的槽位分隔符，`;` 是多余尾字符。
       转成 `7.1+0.1/-0.3` → mode=asym, up=+0.1, low=-0.3（实测可解析）
    ② `(21.1)`
       括号内是**参考尺寸**（GB/T 4458.4：参考尺寸不注公差）。
       剥括号后能解析出 nominal=21.1，条目本身保留括号以示参考性质。

    只在这两种形态上动，其余原样返回（保守，不做通用清洗）。
    """
    t = (text or "").strip()
    if not t:
        return t
    # ① 堆叠公差：数字 + 上偏差 ^ 下偏差（可带尾随分号）
    m = re.match(r"^(\d+(?:\.\d+)?)\s*\+\s*(\d+(?:\.\d+)?)\s*\^\s*([-−]\s*\d+(?:\.\d+)?)\s*;?$", t)
    if m:
        return "%s+%s/%s" % (m.group(1), m.group(2), m.group(3).replace(" ", "").replace("−", "-"))
    # ② 参考尺寸：(21.1)
    m = re.match(r"^\((\d+(?:\.\d+)?)\)$", t)
    if m:
        return m.group(1)
    return t


def _mark_range_rows(items, doc, frame, page):
    """把公差表的尺寸段名（`0~6` / `>` / `120<`）从 dimension 域改到 range 域。

    为什么必须改：8 557 的公差表是 6 档 × 2 列，段名 `0~6`/`6~30`… 被
    `crosscheck.domain_of` 按形态判成 dimension，于是 256 条尺寸里混进 12 条段名。
    段名不是零件尺寸，混进来会让"这份图有多少尺寸"这个数虚高。

    判据（保守，两条都满足才改）：
      ① 形态是段名：`^\\d+~\\d+$` 或 `^\\d+[<>]$` 或单个 `>` / `<`
      ② 同一 y 带（模型坐标 ±30）里存在带 `±` 的文本 —— 那是该档的公差值
    不满足 ② 的一律不动（可能是真实的范围尺寸 `120~300`）。
    """
    import ezdxf
    msp = doc.modelspace()
    # 收集所有带 ± 的文本的模型 y
    tol_ys = []
    for e in msp:
        if e.dxftype() not in ("TEXT", "MTEXT"):
            continue
        try:
            t = e.dxf.text if e.dxftype() == "TEXT" else e.text
        except Exception:
            continue
        if t and "±" in DC.decode_cad_text(str(t)):
            ip = getattr(e.dxf, "insert", None)
            if ip is not None:
                tol_ys.append(ip.y)
    if not tol_ys:
        return 0
    pat = re.compile(r"^(\d+~\d+|\d+[<>]|[<>])$")
    n = 0
    for it in items:
        if it.get("domain") != "dimension":
            continue
        tok = (it.get("token") or "").strip()
        if not pat.match(tok):
            continue
        mb = it.get("model_bbox")
        if not mb:
            continue
        my = (mb[1] + mb[3]) / 2.0
        if any(abs(my - y) <= 30 for y in tol_ys):
            it["domain"] = "range"
            it["note"] = "公差表尺寸段（同带有 ± 公差值），非零件尺寸"
            n += 1
    return n


def _fix_metrics(doc):
    """按实际 counts 重算 metrics，避免 unattended_rate 停在预设值上虚报。"""
    m = doc.setdefault("metrics", {})
    c = doc.get("counts") or {}
    n = c.get("items") or m.get("n_items") or 0
    rv = c.get("review") or 0
    m["n_items"] = n
    m["capture_rate"] = 1.0              # 零丢弃：n_items 就是全部读到的
    m["unattended_rate"] = round((n - rv) / n, 4) if n else 0.0
    m["review_count"] = rv
    m["review_count_total"] = rv
    m["review_annotation_count"] = c.get("review_annotation") or 0
    pp = m.get("per_page")
    if isinstance(pp, list) and pp:
        for p in pp:
            p["n_items"] = n
            p["capture_rate"] = 1.0
            p["unattended_rate"] = m["unattended_rate"]
            p["review_count"] = rv
            p["review_count_total"] = rv
    return m


def build(dxf_path, out_path, demand, page=(PAGE_W, PAGE_H), extra_meta=None):
    """从 DXF 生成契约。返回 (contract_dict, report_dict)。"""
    import ezdxf
    doc = ezdxf.readfile(dxf_path)
    frame = frame_of(doc)
    if not frame:
        raise RuntimeError("取不到图框范围（无 LINE 实体），无法做坐标映射")

    r = DC.read(dxf_path)
    tokens = r.get("tokens") or []
    errors = list(r.get("errors") or [])

    items = []
    n_mapped = 0
    for t in tokens:
        text = (t.get("text") or "").strip()
        if not text:
            continue
        bbox, _ = map_bbox(t.get("bbox"), frame, page)
        is_dim = t.get("entity") == "DIMENSION"
        # `N-<>` 形态：`4-<>` 的 `<>` 按测量值填成 `4-3.5` 后，parse_dimension 会按
        # P2-A6 判成**范围**（4 到 3.5，lower>upper 本身就不成立），真实语义是
        # 「N 处 X」。这里直接给 dimension_override（不改 token，原文仍是 `4-3.5`）。
        _ov = None
        if is_dim and t.get("dim_filled"):
            _m = re.match(r"^(\d+)-<>$", (t.get("dim_text_raw") or "").strip())
            _mm = re.match(r"^(\d+)-(\d+(?:\.\d+)?)$", (t.get("text") or "").strip())
            if _m and _mm:
                _ov = {"nominal": _mm.group(2), "count": int(_mm.group(1)),
                       "mode": "plain", "upper": None, "lower": None,
                       "raw": t.get("text"),
                       "note": "`%s-` 是数量前缀不是范围下限；数值来自 `<>` 测量值" % _mm.group(1)}
        # 归一化必须落在 **token 上**：`output_contract._item_out` 内部会拿
        # `it["token"]` 重新跑一遍 parse_dimension，item 里自带的 dimension 会被覆盖
        # （实测第一版就是这么失效的 —— 传了 dimension 却仍是 nominal=None）。
        # 原文进 `superseded_token`（白名单字段），证据不丢。
        norm = normalize_dim_text(text)
        tok_text = text
        sup = None
        if is_dim and norm != text:
            tok_text, sup = norm, text
        # 分域：DIMENSION 实体必然是尺寸标注；其余按形态判（同 PDF 侧口径）。
        # 不用 domain_fix 二次修正 —— 那套针对"同页同值歧义"，DWG 原生文本无歧义，
        # 且全 DIRECT 不进 review_queue，改域只会让 outcome 与域不一致。
        dom = "dimension" if is_dim else domain_of(text)
        it = {
            "token": tok_text,
            "bbox": bbox or [0, 0, 0, 0],
            "page": 1,
            "sources": ["dxf"],
            "votes": {"dxf": tok_text},
            "conf": 1.0,                      # 矢量原生文本，不是概率读数
            "entity": t.get("entity"),
            "layer": t.get("layer"),
            "model_bbox": t.get("bbox"),
            "status": "DIRECT",
            "review_required": False,
            "domain": dom,
            "superseded_token": sup,
            "dimension_override": _ov,
            "note": ("DXF 矢量原生文本（非 OCR）"
                     + ("｜原文 %r 已归一为 %r" % (sup, tok_text) if sup else "")
                     + ("；括号为参考尺寸（GB/T 4458.4 不注公差）" if str(text).strip().startswith("(") else "")),
        }
        if it["bbox"] != [0, 0, 0, 0]:
            n_mapped += 1
        items.append(it)

    # 形位公差框
    gdt = read_tolerances(doc, frame)
    for g in gdt:
        bbox = [0, 0, 0, 0]
        if g.get("pos"):
            bbox, _ = map_bbox([g["pos"][0], g["pos"][1], g["pos"][0], g["pos"][1]], frame, page)
        dom = {"chamfer": "tolerance", "datum": "datum"}.get(g.get("kind"), "form_tol")
        items.append({
            "token": g["text"] or g["raw"],
            "bbox": bbox,
            "page": 1,
            "sources": ["dxf"],
            "votes": {"dxf": g["text"] or g["raw"]},
            "conf": 1.0,
            "entity": "TOLERANCE",
            "layer": None,
            "model_pos": g.get("pos"),
            "status": "DIRECT",
            "review_required": False,
            "domain": dom,
            "note": "DXF 特征控制框（TOLERANCE 实体，内容 %r）" % (g["text"] or g["raw"]),
        })

    # 公差表档位名（`0~6` / `6~30` / `120<`）被 domain_of 判成 dimension，
    # 它们不是零件尺寸，是**公差表的尺寸段**。判据：形如段名，且同一 y 带
    # （±30 模型单位内）存在 `±x` 的文本 —— 那是该档的公差值。
    # 只改域，不删条目（零丢弃不变）。
    _mark_range_rows(items, doc, frame, page)

    metrics = {
        "n_items": len(items),
        "capture_rate": 1.0,          # 零丢弃：读到的 token 全部进 items
        "unattended_rate": 1.0,       # 先按全 DIRECT 填，dump 前按实际 counts 重算
        "review_count": 0,
        "review_count_total": 0,
        "review_annotation_count": 0,
    }
    doc_out = OC.build(
        file=os.path.basename(dxf_path),
        route=ROUTE,
        items=items,
        metrics=metrics,
        page=1,
        quality={
            "reads": {"dxf": {"tokens": len(tokens), "errors": errors[:20]}},
            "warnings": [],
            # build() 的 finish_reason 是「推理是否被截断」的校验，DWG 没有推理。
            # 传 "stop" 的语义是「正常结束、未被截断」——DXF 读完了就属于这一类，
            # 不属于 BAD_FINISH 里的 length/max_tokens/abort/None。
            # 真正来源记在这里，不让人误读成「LLM 输出 stop」。
            "finish_reason_source": "dxf_eof（非 LLM 推理，文件读取完整结束）",
        },
        extra=dict(extra_meta or {}, coord_map=map_bbox([0, 0, 0, 0], frame, page)[1]),
        img_size=page,
        finish_reason="stop",
    )
    # 按实际 review 重算，绝不让 unattended_rate 停留在预设值上虚报
    _fix_metrics(doc_out)
    OC.dump(doc_out, out_path)
    report = {"demand": demand, "dxf": dxf_path, "frame": frame,
              "metrics": metrics, "n_tolerance": len(gdt)}
    return doc_out, report


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("dxf")
    ap.add_argument("--out", required=True)
    ap.add_argument("--demand", default="")
    a = ap.parse_args()
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    doc, rep = build(a.dxf, a.out, a.demand)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    print("items:", len(doc.get("items") or []))


if __name__ == "__main__":
    main()
