# -*- coding: utf-8 -*-
"""m1b.py — 入口拦截（M1b）的**单一出口**。

为什么要有这个模块
------------------
判据（`l0_textlayer` 四类）与去重（`dedup` 四层指纹）早就有了，但没有一个
统一出口：每个下游都各自调一遍，就会各自解释一遍"这页算不算脏"。
本模块只做两件事，且**只分类、不解析**（对齐 v2 §4.1 与方案 §十五）：

  1. **四类脏数据打标**（带原因码，拦了要留痕，不静默丢）：
     - `DEGRADED`      假文本层（PSEUDO：可读率低/乱码）→ 等同 OCR 单通道
     - `SUPPLEMENTARY` 第三方源 / "深度解析"类 → 永不进依据链（只打标，不裁决）
     - `DUPLICATE`     真重复（双证：图像字节 + 内容指纹强一致）→ 不进队列
     - `REJECT`        打不开 / 加密 / 零页 → fail-closed，由调用方决定报错
  2. **去重打簇**：`admit_batch` 里用 `dedup.group(deep=True)` 成簇，
     真重复判 `DUPLICATE`，疑似只标 `SUSPECT` **不删件**（历史事故：疑似当重复删过好样本）。

纪律（写死在代码里）
--------------------
- **判死只用直接证据**：假文本层看可读率/乱码，不看"字体没嵌入""字号太小"。
- **隐藏文字层不是脏数据**：它是最准文本源，四类判据里没有"隐藏=坏"这条。
- **疑似重复 ≠ 重复**：`dedup.compare` 的 `duplicate` 才算，`suspect` 只标。
- **不解析**：本模块不产任何业务字段（尺寸、材料、公差都不碰）。
- **不分路由**（2026-12-16 收敛）：route 唯一来源是 `l0_router.route()`，本模块只消费
  其结论（含 DXF 文字转曲线的 A013 降级），不再自带扩展名→route 映射或直调文本层探针。
"""
import os

import l0_router

# 入口处置（对外只认这几个值，别在下游再造同义词）
ADMIT_QUEUE = "QUEUE"                  # 正常进解析队列
ADMIT_QUEUE_DEGRADED = "QUEUE_DEGRADED"  # 进队列但按 OCR 单通道走（文本层不可信）
ADMIT_SUPPLEMENTARY = "SUPPLEMENTARY"  # 打标后进队列，但永不进依据链
ADMIT_DUPLICATE = "DUPLICATE"          # 真重复，不进队列
ADMIT_REJECT = "REJECT"                # fail-closed

# 来源判定：不看内容看**来路**，因为"权威度"不是从文本里读出来的
_SUPPLEMENTARY_HINTS = ("论坛", "下载", "免费", "网友", "转载", "深度解析", "bbs", "forum")

_EXT_KIND = {
    ".pdf": "pdf", ".dxf": "dxf", ".dwg": "dwg",
    ".stp": "step", ".step": "step",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".tif": "image", ".tiff": "image",
}


def classify_dirty(probe, path=""):
    """四类脏数据打标（不含去重，去重要跨件才有意义）。

    probe：`l0_textlayer.probe_doc` 的返回；非 PDF 传 None。
    返回 {"markers": [...], "primary": 码, "why": 说明}
    """
    markers = []
    if path and any(h in os.path.basename(path).lower() for h in _SUPPLEMENTARY_HINTS):
        markers.append(("SUPPLEMENTARY", "来源标记：文件名含第三方/论坛/深度解析特征"))

    if probe is None:
        return {"markers": [m[0] for m in markers],
                "primary": markers[0][0] if markers else None,
                "why": markers[0][1] if markers else ""}

    if probe.get("error"):
        return {"markers": ["REJECT"] + [m[0] for m in markers],
                "primary": "REJECT",
                "why": "打不开/加密/零页：%s" % probe["error"]}

    agg = probe.get("agg") or {}
    cls = probe.get("cls")
    # 假文本层：PSEUDO 是唯一"文本层存在但不可信"的类别（可读率/乱码直接证据）
    if cls == "PSEUDO":
        markers.append(("DEGRADED", "文本层不可读（read_ratio=%s / fffd=%s / pua=%s）"
                        % (agg.get("read_ratio"), agg.get("fffd"), agg.get("pua"))))
    return {"markers": [m[0] for m in markers],
            "primary": markers[0][0] if markers else None,
            "why": markers[0][1] if markers else ""}


def admit(path, deep=False, source=None):
    """单件入口判定。返回 dict，**永不抛异常**（打不开也是结论，不是崩）。

    source：显式来源（如 "forum" / "vendor"）；给了就以此为准，不再猜文件名。
    """
    path = os.path.abspath(path)
    out = {
        "file": path,
        "exists": os.path.exists(path),
        "ext": os.path.splitext(path)[1].lower(),
        "size": os.path.getsize(path) if os.path.exists(path) else 0,
        "kind": None, "cls": None, "route": None, "pages": 0,
        "dirty": [], "dirty_primary": None, "dirty_why": "", "why": "",
        "admission": ADMIT_REJECT, "dedup": None,
    }
    if not out["exists"]:
        out["why"] = "文件不存在"
        return out
    out["kind"] = _EXT_KIND.get(out["ext"], "unknown")

    # 路由只认唯一源 `l0_router.route()`（2026-12-16 收敛）：本模块不再自己判
    # 扩展名→route，也不直接调文本层探针；否则 DXF 文字转曲线的 A013 降级在
    # 入口路径上会被绕过，两套判据必然漂移。
    rr = l0_router.route(path)
    meta = rr.get("meta") or {}
    out["route"] = rr.get("route")
    out["cls"] = meta.get("cls")
    out["why"] = meta.get("cls_why") or ""
    probe = None
    if out["kind"] == "pdf":
        out["pages"] = meta.get("pages") or 0
        out["page_cls"] = meta.get("page_cls")
        probe = {
            "error": meta.get("probe_error"),
            "cls": meta.get("cls"),
            "agg": {"read_ratio": meta.get("read_ratio"),
                    "fffd": meta.get("fffd"), "pua": meta.get("pua")},
        }
        if meta.get("cls_why"):
            probe["why"] = meta["cls_why"]
    # 非 PDF：probe 保持 None（不进文本层判据）；route 已由 l0_router 给出。

    if source:
        dirty = {"markers": (["SUPPLEMENTARY"] if source in ("forum", "web", "thirdparty")
                             else []),
                 "primary": "SUPPLEMENTARY" if source in ("forum", "web", "thirdparty") else None,
                 "why": "来源标记：%s" % source}
    else:
        dirty = classify_dirty(probe, path)
    out["dirty"] = dirty["markers"]
    out["dirty_primary"] = dirty["primary"]
    out["dirty_why"] = dirty["why"]      # 与 why（判据说明）分开：拦它的理由要单独可查
    if dirty["why"] and not out["why"]:
        out["why"] = dirty["why"]

    # 处置优先级：REJECT > 重复（由 batch 填）> DEGRADED > SUPPLEMENTARY > 正常
    if "REJECT" in out["dirty"]:
        out["admission"] = ADMIT_REJECT
    elif "DEGRADED" in out["dirty"]:
        out["admission"] = ADMIT_QUEUE_DEGRADED
    elif "SUPPLEMENTARY" in out["dirty"]:
        out["admission"] = ADMIT_SUPPLEMENTARY
    else:
        out["admission"] = ADMIT_QUEUE
    return out


def admit_batch(paths, deep=True, sources=None):
    """批量入口：先判脏，再打簇去重（**先去重后解析**，省的是整页成本）。

    返回 {"items": [...], "clusters": [[i, j, why], ...], "stats": {...}}
    真重复（图像字节 / 内容指纹强一致）→ `DUPLICATE`，不进队列；
    疑似 → 只写 `suspect`，**队列照进**（不许据此删件）。
    """
    items = [admit(p, deep=deep, source=(sources or {}).get(p)) for p in paths]

    # 只有能读指纹的件才参与打簇（PDF）；其他类型按字节重复单算
    idx = [i for i, it in enumerate(items) if it["kind"] == "pdf"]
    dups = []
    if len(idx) >= 2:
        import dedup
        fps = []
        for i in idx:
            fp = dedup.fingerprint(items[i]["file"], deep=deep)
            items[i]["dedup"] = {
                "sha256": fp.get("sha256"),
                "images": [x[0] for x in (fp.get("images") or [])],
                "contents": [c.get("sha8") for c in (fp.get("contents") or [])],
                "structs": [s.get("fp") for s in (fp.get("structs") or [])],
                "chars": fp.get("chars"),
                "error": fp.get("error"),
            }
            fps.append(fp)
        d, suspects = dedup.group(fps, deep=deep)
        for a, b, why in d:
            dups.append([idx[a], idx[b], why])
        for a, b, why in suspects:
            for i in (idx[a], idx[b]):
                items[i].setdefault("suspect", []).append(why)

    # 同簇里保留第一件，其余判 DUPLICATE（同簇只留一件，符合"重复不进队列"）
    seen = {}
    for a, b, why in dups:
        root = seen.get(a, a)
        seen[b] = root
        items[b]["admission"] = ADMIT_DUPLICATE
        items[b].setdefault("duplicate_of", items[root]["file"])
        items[b]["why"] = "真重复：%s" % why

    stats = {}
    for it in items:
        stats[it["admission"]] = stats.get(it["admission"], 0) + 1
    return {"items": items, "clusters": dups,
            "stats": {"total": len(items), "by_admission": stats,
                      "dedup_saved": stats.get(ADMIT_DUPLICATE, 0)}}


def printable(result):
    """人读一行（CLI/日志用，不参与判定）。"""
    it = result
    return "%-12s %-10s %-18s %s" % (
        it.get("admission"), it.get("cls") or "-", it.get("route") or "-",
        os.path.basename(it.get("file") or "")[:46])
