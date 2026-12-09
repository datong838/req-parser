# -*- coding: utf-8 -*-
"""跨线证据融合（PDF 文本差分 × DXF 矢量审查）。

## 为什么要融合（实测依据 2026-11-26，T01）

同一条错误，两条线能看到不同侧面：

| 数值 | DXF 侧 | PDF 侧 |
|---|---|---|
| 72 | 仅正确版有 `DIMENSION 72` **+ 3 个同心圆(r=36/29.5/31)** | 仅正确版有 `φ72` |
| 110 | 仅错误版有 `DIMENSION 110` | —（OCR 漏读） |
| 花键符号 | 代理实体不可比 | `8×42×48×8 EQS` → `□8×42×48×8 EQS` |

→ **72 两线印证（高置信）；110 只有 DXF 看到；花键符号只有 PDF 看到。**

## 融合的正确形态：并列 + 标注来源，不是"自动匹配"

自动按数值匹配只能对上 1/5 处（实测）。若强行"只报匹配上的"，
会丢掉 4 条真发现。所以：
- 匹配上的 → `cross`（两线印证，置信度最高）
- 只在 DXF → `dxf_only`（矢量精确，可信）
- 只在 PDF → `pdf_only`（含 OCR 噪声，**必须标注噪声比例**）

## 关键约束

**数值只从结构化字段取，不从文本正则取**：
DXF 发现的文本里含坐标（`@(320,169)`），正则提取会把坐标当数值 → 假匹配。
"""

# 数值匹配容差（0.5%）——吸收 "72" vs "72.00" 这类表示差异
NUM_TOL = 0.005


def _norm_num(v):
    try:
        return round(float(v), 3)
    except (TypeError, ValueError):
        return None


def values_from_dxf_finding(f):
    """从 DXF 发现里取"设计数值"（measurement / radius）。

    只认结构化字段 `detail.values` 或 `detail.measurement/radius`；
    **不从 text 里正则提取**——text 里含坐标，会导致假匹配。
    """
    d = f.get("detail") or {}
    out = []
    vs = d.get("values")
    if isinstance(vs, (list, tuple)):
        for v in vs:
            n = _norm_num(v)
            if n is not None:
                out.append(n)
    for k in ("measurement", "radius"):
        n = _norm_num(d.get(k))
        if n is not None:
            out.append(n)
    return sorted(set(out))


def values_from_pdf_finding(f):
    """从 PDF 发现里取数值（token 文本里除直径/公差符号外的数值）。

    PDF 侧 text 是纯标注文本（无坐标），可安全正则提取；
    但**结果精度低于 DXF**，且可能带 OCR 噪声（如把 110 读成 10）。
    """
    import re
    text = ""
    if isinstance(f, dict):
        text = str(f.get("text") or f.get("ok_text") or "")
    else:
        text = str(f)
    out = []
    for m in re.findall(r"\d+(?:\.\d+)?", text):
        n = _norm_num(m)
        if n is not None:
            out.append(n)
    return sorted(set(out))


def _match(a, b, tol=NUM_TOL):
    if not a or not b:
        return False
    if abs(a - b) <= tol * max(abs(a), abs(b), 1e-9):
        return True
    return abs(a - b) <= 0.05          # 绝对值兜底（小数场景）


def cross_match(dxf_findings, pdf_findings, tol=NUM_TOL):
    """按设计数值做交叉匹配。

    返回 {"cross": [...], "dxf_only": [...], "pdf_only": [...]}
    cross 项为 {"dxf": 发现, "pdf": 发现, "value": 数值}。

    无任何数值的发现**不参与匹配**，直接归入各自的 only（不丢）。
    """
    dxf = list(dxf_findings or [])
    pdf = list(pdf_findings or [])

    dxf_with = [(f, values_from_dxf_finding(f)) for f in dxf]
    pdf_with = [(f, values_from_pdf_finding(f)) for f in pdf]

    used_pdf = set()
    cross, dxf_only = [], []
    for f, vals in dxf_with:
        hit = None
        for j, (p, pvals) in enumerate(pdf_with):
            if j in used_pdf:
                continue
            for a in vals:
                for b in pvals:
                    if _match(a, b, tol):
                        hit = (j, p, a)
                        break
                if hit:
                    break
            if hit:
                break
        if hit:
            j, p, a = hit
            used_pdf.add(j)
            cross.append({"dxf": f, "pdf": p, "value": a})
        else:
            dxf_only.append({"finding": f, "values": vals})

    pdf_only = [{"finding": p, "values": pvals}
                for j, (p, pvals) in enumerate(pdf_with) if j not in used_pdf]

    return {"cross": cross, "dxf_only": dxf_only, "pdf_only": pdf_only}


def summarize(merged, pdf_stats=None):
    """给融合结果做统计（供报告展示）。"""
    pdf_stats = pdf_stats or {}
    n_pdf = len(merged["cross"]) + len(merged["pdf_only"])
    return {
        "n_cross": len(merged["cross"]),
        "n_dxf_only": len(merged["dxf_only"]),
        "n_pdf_only": len(merged["pdf_only"]),
        "n_pdf_total": n_pdf,
        "pdf_reliable": pdf_stats.get("reliable"),
        "pdf_noise": pdf_stats.get("noise", 0),
        "note": ("PDF 侧共 %d 条发现，其中 %d 条为疑似印章/字形变体噪声；"
                 "DXF 侧无 OCR 噪声。两侧并列展示，不互相覆盖。"
                 % (n_pdf, pdf_stats.get("noise", 0))),
    }
