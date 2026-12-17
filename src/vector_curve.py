# -*- coding: utf-8 -*-
"""vector_curve.py — ② 矢量可解析但无文字层（PDF 字转曲线）的干活通道。

从 `p2_hardspots.py` 拆出的独立通道（2026-12-17 通道隔离优化）：
  - 之前 C2（矢量页聚类→逐框渲染→L3 重读）与 A6/A7/A8/A9/C3/C016/D1 等**共享规则**
    同住一个文件，改 C2 的聚类/裁剪参数会牵动所有通道都会走的规则文件；
  - 现在本文件只负责「矢量曲线补源」这一条通道；`p2_hardspots` 保留 5 个同名
    lazy 转发（兼容既有 import 与测试），不再包含 C2 实现。

纪律不变：读不出就留 unresolved，不猜数；探针/聚类失败 fail-open 回原路由。
开关仍沿用 p2_hardspots.CFG（P2_C2* 环境变量，导入时读取）。
"""
from p2_config import CFG
from p2_vertical import is_vertical_box, vertical_run


# ---------------------------------------------------------------- C2 矢量文字（PDF 字转线）
def probe_outlined_pages(path, min_drawings=None, max_text=None):
    """C2 探针：找出 PDF 里「文字层几乎空、矢量对象一大堆」的页（=G68 那种字转成线）。

    返回 {"outlined":[页码...], "pages":[{page,chars,drawings,cls}], "error":None}
    打不开/异常 → outlined=[] + error，**调用方保持原路由**（fail-open，跟 l0_vector 同纪律）。
    """
    out = {"outlined": [], "pages": [], "error": None}
    if not CFG["C2"]:
        return out
    min_drawings = CFG["C2_MIN_DRAWINGS"] if min_drawings is None else min_drawings
    max_text = CFG["C2_MAX_TEXT"] if max_text is None else max_text
    try:
        import pymupdf
    except Exception as e:                                     # noqa: BLE001
        out["error"] = "no_pymupdf:%s" % e
        return out
    try:
        doc = pymupdf.open(path)
        for i, page in enumerate(doc):
            try:
                chars = len("".join((page.get_text() or "").split()))
                dr = len(page.get_drawings())
            except Exception as e:                             # noqa: BLE001
                out["error"] = "page%d:%s" % (i + 1, type(e).__name__)
                continue
            cls = "outlined" if (chars <= max_text and dr >= min_drawings) else "ok"
            out["pages"].append({"page": i + 1, "chars": chars, "drawings": dr, "cls": cls})
            if cls == "outlined":
                out["outlined"].append(i + 1)
        doc.close()
    except Exception as e:                                     # noqa: BLE001
        out["error"] = "%s:%s" % (type(e).__name__, e)
        out["outlined"] = []
    return out


def cluster_paths_to_boxes(path, page_no, eps=None, min_samples=None, min_side=None,
                           max_boxes=None):
    """把一页里零散的矢量线聚成「标注框」候选（DBSCAN on 路径端点）。

    page_no 为 1-based。返回 [[x0,y0,x1,y1], ...]（显示坐标系，与 pdf_channel 同口径）。
     sklearn 不在 → 返回 [] + 不报错（调用方落到原 L0_RENDER，绝不因此中断）。
    """
    if not CFG["C2"]:
        return []
    eps = CFG["C2_EPS"] if eps is None else eps
    min_samples = CFG["C2_MIN_SAMPLES"] if min_samples is None else min_samples
    min_side = CFG["C2_MIN_SIDE"] if min_side is None else min_side
    max_boxes = CFG["C2_MAX_BOXES"] if max_boxes is None else max_boxes
    try:
        import pymupdf
        import numpy as np
        from sklearn.cluster import DBSCAN
    except Exception:                                          # noqa: BLE001
        return []
    try:
        doc = pymupdf.open(path)
        page = doc[page_no - 1]
        rot = page.rotation or 0
        mat = page.rotation_matrix if rot else None
        pts = []

        def _add(q):
            """类型安全取点：Point→xy；Quad→四角+rect；Rect→两角；其他跳过。"""
            if q is None:
                return
            if hasattr(q, "x") and hasattr(q, "y"):
                pts.append((q.x, q.y))
                return
            if hasattr(q, "tl") and hasattr(q, "br"):
                for _a in ("tl", "tr", "bl", "br"):
                    _p = getattr(q, _a, None)
                    if _p is not None and hasattr(_p, "x"):
                        pts.append((_p.x, _p.y))
                return
            if hasattr(q, "x0") and hasattr(q, "y1"):
                pts.append((q.x0, q.y0)); pts.append((q.x1, q.y1))

        for d in page.get_drawings():
            for it in d.get("items", ()):
                # 2026-12-09 修：G68 L-2 全是 ("qu", Quad)，旧代码不认 → AttributeError。
                for _el in it[1:]:
                    _add(_el)
        doc.close()
        if len(pts) < min_samples:
            return []
        arr = np.asarray(pts, dtype=float)
        if mat is not None:                                   # 换到显示坐标系（同 pdf_channel）
            m = pymupdf.Matrix(mat)
            arr = np.asarray([(pymupdf.Point(x, y) * m).x for x, y in
                              [(a, b) for a, b in arr]]) if False else arr
            # pymupdf Matrix 作用于 Point；逐点变换保持可读
            arr = np.asarray([[ (pymupdf.Point(x, y) * mat).x, (pymupdf.Point(x, y) * mat).y]
                              for x, y in arr], dtype=float)
        lab = DBSCAN(eps=eps, min_samples=min_samples).fit(arr).labels_
        boxes = []
        for l in set(lab):
            if l == -1:
                continue
            c = arr[lab == l]
            x0, y0, x1, y1 = (float(c[:, 0].min()), float(c[:, 1].min()),
                              float(c[:, 0].max()), float(c[:, 1].max()))
            if (x1 - x0) >= min_side and (y1 - y0) >= min_side:
                boxes.append([round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)])
        # 大框套小框时留小框（标注字多在里层），按面积升序截断
        boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        return boxes[:max_boxes]
    except Exception:                                          # noqa: BLE001
        return []


def render_box(path, page_no, bbox, dpi=None, pad=2):
    """C2：把候选框按 dpi 渲染成 PIL 图，交给 OCR/VLM。失败返回 (None, reason)。"""
    dpi = CFG["C2_DPI"] if dpi is None else dpi
    try:
        import pymupdf
        from PIL import Image
    except Exception as e:                                    # noqa: BLE001
        return None, "C2_NO_DEP:%s" % e
    try:
        doc = pymupdf.open(path)
        page = doc[page_no - 1]
        x0, y0, x1, y1 = bbox
        clip = pymupdf.Rect(max(0, x0 - pad), max(0, y0 - pad), x1 + pad, y1 + pad)
        pix = page.get_pixmap(dpi=dpi, clip=clip)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        doc.close()
        return img, "C2_OK"
    except Exception as e:                                    # noqa: BLE001
        return None, "C2_ERR:%s" % type(e).__name__


def bbox_pt_to_px(bbox, dpi=None):
    """PDF pt 框 → page_px@dpi（与 pdf_channel 同口径）。

    2026-12-11 轮次 16 修：C2 的聚类框来自 `page.get_drawings()`，坐标是 **pt**；
    而 OCR 引擎（paddle_l1 / hunyuan_l2）的 bbox 是 **page_px@300**。
    两者相差 dpi/72 = 4.17 倍，但 `crosscheck._cluster` 把它们放在同一空间比 IoU ——
    pt 框永远碰不到 px 框，于是 **p2_vector 的每条都独立成簇、全部判 SINGLE（C001）**。
    它本来可以是第二/第三票。

    G68 L-2 p1 离线模拟（转 ×300/72 后重新聚类）：
        cluster 数 160 → 124（-36）；单家簇 112 → 70（-42）；多家簇 48 → 54
        `583±0.3` / `482.4±0.3` / `385±0.3` / `289±0.3` / `15.7±0.3` 全部变成三家一致

    零框（无位置锚）原样返回：下游靠 `has_pos=False` 识别，不许被乘法改成非零。
    """
    if not bbox or len(bbox) != 4:
        return list(bbox or [])
    try:
        vals = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return list(bbox)
    if all(abs(v) < 1e-9 for v in vals):
        return [0.0, 0.0, 0.0, 0.0]
    z = (CFG["C2_DPI"] if dpi is None else dpi) / 72.0
    return [round(v * z, 2) for v in vals]


def recover_vector_text(path, page_no, engine, boxes=None, log=None):
    """C2 主入口：字转线的页 → 聚类 → 逐框渲染 → engine 读 → 标准 token 列表。

    返回的 token 形如 {"text","bbox","page","source":"vector_cluster"}，可直接并进
    pdf_channel.extract_text_tokens 的结果。读不出的框不计入，只在 log 里留 unresolved 数。
    """
    toks, unresolved = [], 0
    if not CFG["C2"] or engine is None:
        return toks, {"why": "C2_OFF_OR_NO_ENGINE", "unresolved": 0}
    boxes = cluster_paths_to_boxes(path, page_no) if boxes is None else boxes
    for b in boxes:
        img, why = render_box(path, page_no, b)
        if img is None:
            unresolved += 1
            continue
        # A9 与 C2 叠加：竖排框先转正在读
        if is_vertical_box(b):
            img = img.rotate(-90, expand=True, fillcolor=(255, 255, 255))
        try:
            txt = vertical_run(engine.recognize(img))
        except Exception:                                      # noqa: BLE001
            txt = ""
        if txt:
            toks.append({"text": txt,
                         # bbox 统一换成 page_px@C2_DPI，与 OCR 引擎同空间（否则永远聚不到一起）
                         "bbox": bbox_pt_to_px(b),
                         # 原始 pt 框留一份：溯源用，也供"确实是竖排"的复核
                         "bbox_pt": [float(v) for v in b],
                         "page": page_no,
                         "source": "vector_cluster",
                         # 竖排判定用**原始 pt**：宽高比与单位无关，但先转换再判容易把
                         # 阈值（w<=90 之类）套错空间
                         "p2_vertical": is_vertical_box(b)})
        else:
            unresolved += 1
    info = {"why": "C2_OK", "boxes": len(boxes), "unresolved": unresolved}
    if log:
        log("C2 p%d boxes=%d got=%d unresolved=%d" % (page_no, len(boxes), len(toks), unresolved))
    return toks, info
