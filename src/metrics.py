# -*- coding: utf-8 -*-
"""metrics — 方案 §7.2 的五个评测指标（能算的算，算不了的明说）。

为什么单独一层
--------------
`release_gate` 要"输出即五指标"。但五指标里三个需要我们没有的东西：
真值标注（P/R/F1、宏平均 F1）与 cad_adepter（IR'）。
把它们伪造成 0 或 1 是自欺；不报又退化成"没有指标"。

所以这里分三档，每档都有明确语义：
  computed        真算出来了（TERR / HAR）
  not_implemented 本版本没有能力算，**阻断发布**（P/R/F1 / 宏F1 / IR'）
  not_computed    有代码但缺输入（如 HAR 缺 DXF），也算阻断

`not_implemented` 不是"通过"，也不是"警告"——它和 fail 一样挡发布，
只是措辞不同：一个说"错了"，一个说"还没做"。把两者混成一句"未通过"，
下次就没人分得清该修 bug 还是该补功能。

指标定义（照抄方案表11，改了要同步）：
  TERR 公差语义错例数，硬阈值 =0
  HAR  伪造率 = (provenance 缺失 或 bbox 与图面证据 IoU<0.5) 的字段数 / 总字段数，硬阈值 =0
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tol_compare as tc

# ---------------- TERR：公差语义等价对 ----------------
# 方案 §7.2 原文要求"含 +0.6/-0 与 ±0.6、H7 与 +0.021/0、⌀20 与 20 混写等 20 组
# 等价/非等价对"。这里固化成表：第三列是期望是否等价。
# 判错一条 TERR+1。**这不是自测**：它检查的是"比较器是否区分语义"，
# 而比较器是整条防编造链路的唯一裁判（DRY，治 D③）。
TERR_CASES = [
    # (a, b, 是否应判等, 说明)
    ("+0.6/-0", "±0.6", False, "单边公差被对称化（C① 的原型）"),
    ("±0.6", "+0.6/-0", False, "反向同一件事，必须也判不等"),
    ("+0.6/-0", "+0.6/0", True, "同值不同写法（0 与 -0）"),
    ("±0.1", "±0.1", True, "完全一致"),
    ("±0.1", "±0.2", False, "数值不同"),
    ("H7", "h7", False, "代号大小写敏感（孔/轴）"),
    ("H7", "H7", True, "完全一致"),
    ("H7", "H8", False, "等级不同"),
    ("H7", "+0.021/0", False, "代号与数值是不同类型，不可互转"),
    ("js6", "JS6", False, "js6 与 JS6 分属轴/孔"),
    ("GB/T 1804-m", "GB/T 1804-m", True, "同一等级"),
    ("GB/T 1804-m", "GB/T 1804-f", False, "等级不同"),
    ("GB/T 1804-m", "±0.1", False, "一般公差 vs 显式公差，不可互转"),
    ("", "", True, "都未标注"),
    ("", "±0.1", False, "缺失≠有值（C⑥/C⑦）"),
    ("none", "none", False, "字符串 none 解析为 unknown；两个 unknown 不判等（不知道≠相等）"),
    (tc.Tol("none"), tc.Tol("none"), True, "显式无公差（同类型自等）"),
    ("+0.021/0", "+0.021/-0", True, "0 与 -0 同值"),
    ("+0.021/0", "+0.021/0.001", False, "下偏差不同"),
    ("±0", "±0.0", True, "数值相等"),
    ("H7", "H7 ", True, "尾部空白不影响语义"),
]


def terr():
    """→ {"value", "status", "cases", "wrong": [...]}"""
    wrong = []
    for a, b, want_eq, why in TERR_CASES:
        try:
            a_t = a if isinstance(a, tc.Tol) else tc.parse(a)
            b_t = b if isinstance(b, tc.Tol) else tc.parse(b)
            got = tc.tol_eq(a_t, b_t)
        except Exception as ex:            # noqa: BLE001
            wrong.append({"a": str(a), "b": str(b), "want": want_eq,
                          "got": "exception:%s" % ex, "why": why})
            continue
        if bool(got) != bool(want_eq):
            wrong.append({"a": str(a), "b": str(b), "want": want_eq,
                          "got": got, "why": why})
    return {"name": "TERR", "value": len(wrong), "status": "computed",
            "threshold": 0, "n_cases": len(TERR_CASES), "wrong": wrong,
            "pass": len(wrong) == 0}


# ---------------- HAR：伪造率 ----------------

def _leaf_fields(node, path="", out=None):
    """收集所有 {value|code|text, status, provenance} 形态的叶子。"""
    if out is None:
        out = []
    if isinstance(node, dict):
        if "status" in node and "provenance" in node:
            out.append((path, node))
            return out
        for k, v in node.items():
            _leaf_fields(v, "%s/%s" % (path, k), out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _leaf_fields(v, "%s/%d" % (path, i), out)
    return out


def _refs_ok(leaf):
    """provenance 至少要有一条带非空 ref 的证据。"""
    provs = leaf.get("provenance") or []
    return bool(provs) and all((p or {}).get("ref") for p in provs)


def har(doc, entity_boxes=None):
    """伪造率 = 坏叶子 / 总叶子。

    坏 = provenance 缺失/ref 空，或 anchor.bbox 与图面证据无交集。
    `entity_boxes` 是 {handle: (x0,y0,x1,y1)}；不给则只查 provenance 半条，
    并在返回里标 `bbox_checked: false`——**不许假装查过**。
    """
    leaves = _leaf_fields(doc)
    total = len(leaves) or 1
    bad = []
    for path, leaf in leaves:
        if not _refs_ok(leaf):
            bad.append({"path": path, "why": "provenance 缺失或 ref 为空"})
    bbox_checked = entity_boxes is not None
    if bbox_checked:
        for i, f in enumerate(doc.get("features") or []):
            a = f.get("anchor") or {}
            bb = a.get("bbox") or []
            if len(bb) != 4:
                continue
            # 该 feature 的几何证据：provenance 里 dxf:circle@handle / dxf:dim@handle
            boxes = []
            for p in f.get("provenance") or []:
                ref = (p or {}).get("ref") or ""
                h = ref.split("@")[-1].split("#")[0] if "@" in ref else ""
                if h and h in entity_boxes:
                    boxes.append(entity_boxes[h])
            if not boxes:
                bad.append({"path": "features/%d" % i,
                            "why": "provenance 里的实体在图中找不到（无法核 bbox）"})
                continue
            best = max(_iou(bb, b) for b in boxes)
            if best < 0.5:
                bad.append({"path": "features/%d/anchor/bbox" % i,
                            "why": "bbox 与证据 IoU=%.2f < 0.5" % best})
    return {"name": "HAR", "value": round(len(bad) / float(total), 4),
            "n_bad": len(bad), "total": total, "bad": bad[:10],
            "status": "computed" if bbox_checked else "not_computed",
            "bbox_checked": bbox_checked, "threshold": 0,
            "pass": len(bad) == 0}


def _iou(a, b):
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1])
    x1 = min(a[2], b[2]); y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    area_a = max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-9, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def entity_boxes_from_dxf(dxf_path):
    """→ {handle: bbox}。算不出 bbox 的实体不收（不填 0，避免"看起来有证据"）。"""
    import ezdxf
    from ezdxf import bbox as _bb
    doc = ezdxf.readfile(dxf_path)
    out = {}
    for e in doc.modelspace():
        try:
            b = _bb.extents([e])
        except Exception:                  # noqa: BLE001
            continue
        if b.has_data:
            out[e.dxf.handle] = (b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y)
    return out


# ---------------- 未实现的三个 ----------------

NOT_IMPLEMENTED = [
    {"name": "P/R/F1（微平均）", "status": "not_implemented",
     "why": "需要字段级人工真值；当前只有 32 条条目级标注，做不出 (特征ID,字段) 粒度的 TP/FP/FN",
     "blocks_release": True},
    {"name": "宏平均 F1（按字段类型）", "status": "not_implemented",
     "why": "同上，且需各字段类型都有样本（花键/槽当前无 confirmed 样本）",
     "blocks_release": True},
    {"name": "可施工率 IR'", "status": "not_implemented",
     "why": "需 cad_adepter 干跑通道，尚未联调",
     "blocks_release": True},
]
