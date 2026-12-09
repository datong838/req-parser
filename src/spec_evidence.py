# -*- coding: utf-8 -*-
"""spec_evidence — 规格级互证进 evidence 票型系统（L3 → 契约字段）。

为什么需要它
------------
`scripts/spec_agree.py` 已经能对"需求侧 PDF ↔ 内部侧 DXF"做材料/公差表互证，
但结果是**独立报告**，不进契约。这有两个问题：
1. 票型逻辑写了两遍（spec_agree 的 vote_materials 与 evidence 的 tally 同构）；
2. 契约的 material 字段只有 DXF 单源——PDF 侧的证据没进来。

本模块把规格互证**接进 evidence.tally 的同一套票型**，产出契约的
`material` 与 `general_tol` 字段级证据。方案 §7.3 表12（多源融合判定表）
的落地：PDF+DXF 一致 → confirmed；不一致 → conflict（阻塞）；单侧 → inferred。

用法：
    from spec_evidence import agree_fields
    fields = agree_fields(pdf_path, dxf_paths)
    # fields["material"] = {"verdict": ..., "conf": ..., "value": ..., "provenance": [...]}
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import evidence as ev  # noqa: E402  同一套票型，不写第二份
from lexicon import RE_MAT  # noqa: E402

RE_TOL_PDF = r"±\s*([0-9]+(?:\.[0-9]+)?)"
RE_TOL_DXF = r"%%[Pp]\s*([0-9]+(?:\.[0-9]+)?)"


def _pdf_mats(pdf_path):
    import pymupdf
    doc = pymupdf.open(pdf_path)
    text = "\n".join(p.get_text("text") for p in doc)
    doc.close()
    return sorted(set(RE_MAT.findall(text)))


def _dxf_mats(dxf_paths):
    import ezdxf
    out = set()
    for p in dxf_paths:
        doc = ezdxf.readfile(p)
        for e in doc.modelspace():
            if e.dxftype() in ("TEXT", "MTEXT"):
                s = e.plain_text() if e.dxftype() == "MTEXT" else (e.dxf.get("text") or "")
                out.update(RE_MAT.findall(s or ""))
    return sorted(out)


def _pdf_tols(pdf_path):
    import re
    import pymupdf
    doc = pymupdf.open(pdf_path)
    text = "\n".join(p.get_text("text") for p in doc)
    doc.close()
    return [float(x) for x in re.findall(RE_TOL_PDF, text)]


def _dxf_tols(dxf_paths):
    import re
    import ezdxf
    out = []
    for p in dxf_paths:
        doc = ezdxf.readfile(p)
        for e in doc.modelspace():
            if e.dxftype() in ("TEXT", "MTEXT"):
                s = e.plain_text() if e.dxftype() == "MTEXT" else (e.dxf.get("text") or "")
                out += [float(x) for x in re.findall(RE_TOL_DXF, s or "")]
                out += [float(x) for x in re.findall(RE_TOL_PDF, s or "")]
    return out


def _tol_set_votes(pdf_tols, dxf_tols):
    """公差表是集合比较，不是单值比较——走专用票型而非 ev.tally。

    为什么不用 tally：tally 比的是"同一个字段的两个读数"，公差表比的是
    "两份集合的交集"。语义不同：交集非空=两版用同一套公差体系，
    交集空=公差带改了。硬塞进 tally 会把"PDF 18 个 vs DXF 12 个"误判成 CONFLICT。
    """
    import evidence as _ev
    ps, ds = set(pdf_tols), set(dxf_tols)
    n_sources = int(bool(ps)) + int(bool(ds))
    if n_sources == 0:
        return {"verdict": "NO_EVIDENCE", "conf": 0.0, "n": 0, "agree": 0,
                "avail": 2, "value": None,
                "why": "两侧都没有一般公差表"}
    if n_sources == 1:
        vals = sorted(ps or ds)
        return {"verdict": "SINGLE", "conf": 0.5, "n": 1, "agree": 1,
                "avail": 2, "value": vals,
                "why": "只有 %s 侧有公差表（%d 个值）"
                       % ("PDF" if ps else "DXF", len(vals))}
    inter = ps & ds
    if inter:
        conf = round(len(inter) / float(max(len(ps), len(ds))), 4)
        return {"verdict": "ACCEPT", "conf": conf, "n": 2, "agree": len(inter),
                "avail": 2, "value": sorted(inter),
                "why": "共同公差值 %d/%d（PDF %d ｜ DXF %d）"
                       % (len(inter), max(len(ps), len(ds)), len(ps), len(ds)),
                "detail": {"pdf_only": sorted(ps - ds),
                           "dxf_only": sorted(ds - ps)}}
    return {"verdict": "CONFLICT", "conf": 0.0, "n": 2, "agree": 0, "avail": 2,
            "value": None,
            "why": "公差表无共同值（PDF=%s ｜ DXF=%s）" % (sorted(ps), sorted(ds)),
            "detail": {"pdf_only": sorted(ps), "dxf_only": sorted(ds)}}


def agree_fields(pdf_path, dxf_paths):
    """→ {material: tally, general_tol: tally}（含 provenance 指回两侧文件）。"""
    pm = _pdf_mats(pdf_path) if pdf_path else []
    dm = _dxf_mats(dxf_paths)

    # 材料：集合交集语义与单值相同，直接用 ev.tally 的比较器不可行
    # （列表 vs 列表），所以走集合票型：
    fields = {}
    n_src = int(bool(pm)) + int(bool(dm))
    if n_src == 0:
        r = {"verdict": "NO_EVIDENCE", "conf": 0.0, "n": 0, "agree": 0,
             "avail": 2, "value": None, "why": "两侧都没读到材料牌号"}
    elif n_src == 1:
        vals = pm or dm
        r = {"verdict": "SINGLE", "conf": 0.5, "n": 1, "agree": 1, "avail": 2,
             "value": vals, "why": "只有 %s 侧（单源，最多 inferred）"
             % ("PDF" if pm else "DXF")}
    else:
        inter = set(pm) & set(dm)
        if inter:
            r = {"verdict": "ACCEPT", "conf": round(len(inter) / float(len(set(pm) | set(dm))), 4),
                 "n": 2, "agree": len(inter), "avail": 2,
                 "value": sorted(inter),
                 "why": "两版共同材料：%s" % "、".join(sorted(inter))}
        else:
            r = {"verdict": "CONFLICT", "conf": 0.0, "n": 2, "agree": 0,
                 "avail": 2, "value": None,
                 "why": "材料不一致：PDF=%s ｜ DXF=%s" % (pm, dm)}
    r["provenance"] = ([{"channel": "pdf", "ref": os.path.basename(pdf_path),
                         "activity": "read", "agent": "spec_evidence/1"}]
                       if pm else []) + \
                      ([{"channel": "dxf",
                         "ref": ";".join(os.path.basename(x) for x in dxf_paths),
                         "activity": "read", "agent": "spec_evidence/1"}]
                       if dm else [])
    fields["material"] = r

    pt = _pdf_tols(pdf_path) if pdf_path else []
    dt = _dxf_tols(dxf_paths)
    rt = _tol_set_votes(pt, dt)
    rt["provenance"] = ([{"channel": "pdf", "ref": os.path.basename(pdf_path),
                           "activity": "read", "agent": "spec_evidence/1"}]
                         if pt else []) + \
                        ([{"channel": "dxf",
                           "ref": ";".join(os.path.basename(x) for x in dxf_paths),
                           "activity": "read", "agent": "spec_evidence/1"}]
                         if dt else [])
    fields["general_tol"] = rt
    return fields


def to_contract_fields(fields):
    """票型 → 契约 field_status 语义（与 feature 的 _MAP 同一张表）。"""
    MAP = {"AUTO_PASS": "confirmed", "ACCEPT": "confirmed",
           "SINGLE": "inferred", "CONFLICT": "conflict",
           "NO_EVIDENCE": "unknown"}
    return {k: dict(v, status=MAP[v["verdict"]])
            for k, v in fields.items()}


def render(fields):
    L = ["规格互证 → L3 票型（进契约字段）", "=" * 70]
    for k, v in fields.items():
        L.append("%-12s [%s conf=%.2f] %s" % (k, v["verdict"], v["conf"], v["why"]))
        if v.get("provenance"):
            L.append("             证据：%s" % "、".join(
                "%s:%s" % (p["channel"], p["ref"]) for p in v["provenance"]))
    return "\n".join(L)
