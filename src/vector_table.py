# -*- coding: utf-8 -*-
"""vector_table.py — 从矢量 DXF 解析「未注公差表」（STANDARD TOLERANCE LIMITS）。

背景（2026-12-16 用户指出 H66A二排 I0236 / H66A三排 I0070）
----------------------------------------------------------------
交付的客户图 PDF 是**单层位图**（整页 1 张 image，无 PDF 文本层），表格是图片表；
但部分图纸在《结果内部图纸》侧保留了 DWG（内部加工图），DXF 里公差表是
**真实 TEXT 实体 + LINE 网格**，可以零 OCR 直读出单元格原文。

本模块只管「能确定读到的」：
  - 定位锚点文本 `STANDARD TOLERANCE LIMITS`；
  - 收集锚点附近区域的 TEXT/MTEXT；
  - 按行（同一 baseline ±2 图元单位）聚合：区间 token（`0~6`/`600~`）左侧的 `>`
    拼回区间；同行右侧的 `%%P0.08`（CAD 控制码 → `±0.08`）按 x 排序成允差列；
  - 不猜缺失值：若 DXF 原文只写了 `600~`（末档上界 1200 未写入 TEXT），原样保留
    `600~`，由调用方对照图像/双通道读数补全并留痕。

纪律
----
- 只读 DXF，不写文件；
- 锚点找不到 / 行不齐 → 返回 None（调用方走图像读数路径，绝不拿猜测填表）；
- 所有数值保留原样（`±0.08` 而非 float），避免 0.10/0.1 形态漂移。
"""
import re

_RANGE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*~\s*(\d+(?:\.\d+)?)?\s*$")
_TOL_RE = re.compile(r"^\s*(?:%%[Pp]|[±+])\s*\d+(?:\.\d+)?\s*$")


def _decode(s):
    """CAD 控制码 → 符号（与 dxf_channel.decode_cad_text 同口径，只处理本表需要的）。"""
    return (s or "").replace("%%P", "±").replace("%%p", "±").strip()


def _read_texts(path):
    """读 DXF modelspace 的 TEXT/MTEXT → [(x, y, text)]（MTEXT 取单行化明文）。"""
    import ezdxf
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    out = []
    for e in msp:
        t = e.dxftype()
        if t == "TEXT":
            out.append((float(e.dxf.insert.x), float(e.dxf.insert.y), e.dxf.text or ""))
        elif t == "MTEXT":
            out.append((float(e.dxf.insert.x), float(e.dxf.insert.y),
                        e.plain_text().replace("\n", " ")))
    return out


def _parse_at(anchor, texts):
    ax, ay, _ = anchor
    region = [t for t in texts
              if ax - 45 <= t[0] <= ax + 230 and ay - 150 <= t[1] <= ay + 40]
    ranges = [t for t in region if _RANGE_RE.match(t[2])]
    if not ranges:
        return None
    rows = []
    for rx, ry, rtext in sorted(ranges, key=lambda t: -t[1]):
        band = [t for t in region if abs(t[1] - ry) <= 2.0]
        prefix = ">" if any(t[2].strip() == ">" and t[0] < rx + 5 for t in band) else ""
        rng = (prefix + rtext.strip()).replace(" ", "")
        tols = sorted([t for t in band if _TOL_RE.match(t[2]) and t[0] > rx],
                      key=lambda t: t[0])
        if not tols:
            return None
        rows.append([rng] + [_decode(t[2]) for t in tols])
    ncol = {len(r) for r in rows}
    if len(ncol) != 1:
        return None
    ntol = ncol.pop() - 1
    cols = ["RANGE"] + ["TOLERANCE (mm) %s" % chr(ord("A") + i) for i in range(ntol)]
    title = [t[2].strip() for t in sorted(region, key=lambda t: -t[1])
             if "STANDARD TOLERANCE" in t[2] or "UNLESS OTHER" in t[2]]
    return {"title": title, "columns": cols, "rows": rows}


def tolerance_limit_table(path, anchor="STANDARD TOLERANCE LIMITS"):
    """解析 DXF 中的未注公差表。返回 dict 或 None。

    dict: {title:[...], columns:[...], rows:[[区间, 允差A, 允差B,...]], copies:int}
    多份副本（同名表重复绘制）必须逐格一致，否则返回 None（宁可不用矢量）。
    """
    try:
        texts = _read_texts(path)
    except Exception:                     # noqa: BLE001 —— 读不了就当无矢量，走读数路径
        return None
    anchors = [t for t in texts if anchor in t[2]]
    if not anchors:
        return None
    parsed = []
    for a in anchors:
        one = _parse_at(a, texts)
        if one is None:
            return None
        parsed.append(one)
    base = parsed[0]
    for other in parsed[1:]:
        if other["rows"] != base["rows"] or other["columns"] != base["columns"]:
            return None
    base = dict(base)
    base["copies"] = len(parsed)
    return base
