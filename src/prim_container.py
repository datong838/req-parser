# -*- coding: utf-8 -*-
"""prim_container.py — 图元/缺口容器通道（第 5 路读数，纯 CPU 视觉）

## 为什么需要这一层（全部有实测依据）

批次2 全批次召回 99.2%（235/237），两条真实漏读是 **焊接符号三角框内的 `1` / `20`**；
另有 3 条单源是 **圆章弧排公司名** 被切成三段（`昆山皇田汽车配件` / `配件工业有` /
`业有限公司`）。这两类不是"模型不行"，而是**几何形态超出既有通道的假设**：

| 现象 | 实测根因 | 证据 |
|---|---|---|
| 三角内 `1`/`20` 读不出 | det 把三角边线并进文本行 → 崩坏成 `V2`/`2` | tmp/_weld2：3/6/10× 放大全是 `V2`/`2` |
| 去掉 det 也不行 | 紧裁框仍含三角边 → rec 把"三角+字"当整体 → `今`/`公`/`育` | tmp/_weld3 |
| **先剥边线再 rec** | ✅ `1` conf≈0.99、`20` conf=1.00 | tmp/_weld4（21 组 18 组全对） |
| 弧排公司名碎成三段 | 每段单独看都合法 → 互证无法判"它们是一条" | 契约 I0026/I0027/I0028 |
| 极坐标展开后 | ✅ 一次读出 `昆山皇田汽车配件工业有限公司` | tmp/_seal2（36 相位全中） |
| 环带位置极敏感 | 带外缘含圆环粗线 → det 全崩；中心偏 0.04R → 切字 | 本轮实测：hi=1.0 空 / hi=0.92 读全 |

结论：缺的不是模型，是**图元级几何单元**。链路只有 token（词）和 cell（矩形格）两种单元，
三角形/圆/弧这些非矩形容器没有表示，里面的字就没人管。

## 两条通道

- **A. 缺口团块（gap_blob）**：找"有墨但无视觉引擎 token 覆盖"的团块 → 剥长直粗线
  （三角边/引线/箭头）→ 残留团按 minAreaRect 反向旋正 → 紧裁 → det-free rec。
  **不需要先认出"这是三角形"**：轮廓法会因引线粘连漏掉第二个三角
  （tmp/_prim_dbg：`20` 那个根本没被 contour 检到），而剥线天然把边线连字一起去掉。
- **B. 圆弧展开（arc）**：HoughCircles 定圆 + 最小二乘精修 → 扫带位置（带宽 0.22R）
  × 2 个相位，取"汉字最多/置信最高" → 首尾相接拼完整串。

## 边界（与用户硬约束一致）

1. **不合成**：每个字符都来自 rec 返回值，绝不拼"引擎都没读到的串"。
2. **缺口驱动**：A 路只碰未被覆盖的墨迹，已读到的一律不动。
3. **置信闸门**：rec < 0.90 不产出。实测正确读数 0.99+、错误读数 0.1~0.6，闸门分得干净。
4. **保坐标**：产出原生 bbox（page_px@DPI），`container` 字段留几何溯源。
5. **算力**：纯 CPU；rec 走批量（一次 predict 多张），不占 GPU、不进 VLM。
6. **通道隔离**（2026-12-17）：行级 OCR 引擎与局部超采样渲染不再直接 import
   `ocr_l1` / `pdf_channel`，统一走中立适配层 `prim_deps`（可外部注入替身），
   改那两条通道不再牵动本文件。
"""
import os
import sys
import math
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import cv2
import numpy as np

ENGINE = "prim_container"

CONF_MIN = 0.90          # rec 置信下限（实测正确 0.99+ / 错误 0.1~0.6）
BLOB_INK_MIN = 25        # 缺口团块墨迹下限（实测：焊脚三角里的 `1` 只有约 40px 墨迹，
                         # 阈值 60 会把它整条滤掉——目标区 cover=0 却没进 blob 列表）
GAP_MIN = 0.55           # 容器区域缺口比下限
MAX_BLOBS = 20           # 每页补读团块上限（成本闸门）
MAX_REC_PER_BLOB = 6
MIN_GLYPH_W, MIN_GLYPH_H = 3, 14     # 字形最小尺寸；宽度放到 3 是因为数字 `1` 二值化后只有 2~3px
MAX_GLYPH_ASPECT = 12.0
ARC_BAND = 0.22          # 弧带宽度（×R）；实测 0.22 能容忍 ±0.04R 的圆心误差
ARC_TOPS = (0.96, 0.92, 0.88)         # 带上沿候选：最外档含圆环粗线会崩，靠内几档
ARC_PHASES = (0.0, math.pi)          # 环形接缝处丢字 → 两相位取长
ARC_GOOD_HAN, ARC_GOOD_CONF = 8, 0.95  # 够好就停（每档一次 det+rec 约 1.5s，能省则省）

_TMP = os.path.join(ROOT, "tmp")
_REC = None
_OCR = None
_REC_CALLS = [0]


def _load_gray(png):
    from PIL import Image
    return np.array(Image.open(png).convert("L"))


def _binarize(gray):
    return cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]


def _save(img, name):
    from PIL import Image
    os.makedirs(_TMP, exist_ok=True)
    p = os.path.join(_TMP, name)
    Image.fromarray(img).save(p)
    return p


def _cover_mask(shape, tokens, pad=4):
    """既有 token 的覆盖掩码（外扩 pad：字距误差不该算缺口）。

    **区域级 bbox 不算覆盖**：L2-a 的裁块返回的是"块坐标"（L97 p2 的
    `2-φ2.4±0.08` bbox=[980,1379,1238,1677]，258×298，把焊脚符号整块罩住），
    它只说明"这块交给了引擎"，不说明块里每个字都读到了。
    不排除它，缺口判定永远为空——实测 `1`/`20` 就是这样被"覆盖"掉的。
    判据：面积 > 页面积 0.4%（≈ 常规文字框的 20~50 倍）。
    """
    m = np.zeros(shape, np.uint8)
    page_area = float(shape[0] * shape[1])
    for t in tokens or []:
        b = t.get("bbox") or (t.get("coord") or {}).get("bbox")
        if not b or len(b) < 4:
            continue
        try:
            x0, y0, x1, y1 = [int(round(float(v))) for v in b[:4]]
        except (TypeError, ValueError):
            continue
        if x1 <= x0 or y1 <= y0:
            continue
        if (x1 - x0) * (y1 - y0) > 0.004 * page_area:
            continue                       # 区域级/块级坐标：不构成"字被看见"
        cv2.rectangle(m, (x0 - pad, y0 - pad), (x1 + pad, y1 + pad), 255, -1)
    return m


# ---------------------------------------------------------------- 批量识别

def _rec_batch(imgs, k=8.0, dilate=1):
    """批量 det-free 识别。imgs: [(gray, tag)] → [(text, conf)]。

    单张 predict 每次约 0.25s（含写盘），一页几十个候选时串行要 15s+；
    paddle 的 pipeline 支持 list 输入，一次调用即可（实测 12 张 ≈ 0.6s）。
    """
    global _REC
    if not imgs:
        return []
    if _REC is None:
        from paddleocr import TextRecognition
        _REC = TextRecognition(model_name="PP-OCRv6_medium_rec")
    paths, metas = [], []
    for i, (img, _tag) in enumerate(imgs):
        m = img
        if dilate:
            m = cv2.dilate(m, np.ones((dilate, dilate), np.uint8))
        big = cv2.resize(m, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        paths.append(_save(big, "_prim_b%02d.png" % i))
        metas.append(i)
    _REC_CALLS[0] += 1
    try:
        outs = _REC.predict(paths)
    except Exception:
        return [("", 0.0)] * len(imgs)
    res = [("", 0.0)] * len(imgs)
    for j, r in enumerate(outs):
        d = r.json.get("res", r.json) if hasattr(r, "json") and isinstance(r.json, dict) else r
        t = d.get("rec_text") or ""
        s = float(d.get("rec_score") or 0)
        if j < len(metas):
            res[metas[j]] = (t.strip(), s)
    return res


def _ocr_line(img):
    """行级 det+rec（paddle 整块）。返回 [{text,conf,bbox}]（图内坐标）。"""
    global _OCR
    if _OCR is None:
        import prim_deps
        _OCR = prim_deps.ocr_engine()
    p = _save(img, "_prim_line.png")
    _REC_CALLS[0] += 1
    try:
        rs = _OCR.predict(p)
    except Exception:
        return []
    out = []
    for r in rs:
        boxes = r.get("rec_boxes")
        if boxes is None:
            boxes = r.get("rec_polys") or []
        for t, s, b in zip(r.get("rec_texts") or [], r.get("rec_scores") or [], boxes):
            if not t or float(s) < CONF_MIN:
                continue
            vals = [float(v) for v in np.array(b).reshape(-1)[:8]]
            if len(vals) >= 8:
                xs, ys = vals[0::2], vals[1::2]
                bb = [min(xs), min(ys), max(xs), max(ys)]
            else:
                bb = list(vals[:4])
            out.append({"text": t.strip(), "conf": float(s), "bbox": bb})
    return out


# ---------------------------------------------------------------- A0. 空心容器

def _find_hollow_shapes(bw, min_box=18, max_box=180, max_n=90):
    """整页找**空心**多边形容器（三角/菱形/圆角小框），返回 [(poly, inner_ink)]。

    必须在整页做：窗口内找轮廓会被窗口边界切断，`approxPolyDP` 就得不到闭合形状
    （实测把窗开成 160×150 时，三角轮廓变成 4~5 点或不闭合，描边描不到边上）。
    空心判据仍是填充率（内部空白多），实心字形/斑点会被排除。
    """
    try:
        cnts, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    except Exception:
        return []
    out = []
    for c in cnts:
        area = cv2.contourArea(c)
        if area < 120 or area > 26000:
            continue
        peri = cv2.arcLength(c, True)
        if peri <= 1:
            continue
        ap = cv2.approxPolyDP(c, 0.05 * peri, True)
        if not (3 <= len(ap) <= 8):
            continue
        x, y, w, h = cv2.boundingRect(ap)
        if min(w, h) < min_box or max(w, h) > max_box:
            continue
        diag = (w * w + h * h) ** 0.5
        if peri > 4.5 * diag:
            continue
        inner = np.zeros_like(bw)
        cv2.drawContours(inner, [ap], -1, 255, -1)
        inner_e = cv2.erode(inner, np.ones((5, 5), np.uint8))
        ao = int((inner_e > 0).sum())
        if ao < 60:
            continue
        ink_mask = cv2.bitwise_and(bw, inner_e)
        ink = int(ink_mask.sum() / 255)
        if ink < 20:
            continue                      # 空的框：里面没东西可读
        if ink / float(ao) > 0.55:        # 实心 → 笔画/斑点
            continue
        out.append((ap.reshape(-1, 2), ink))
    # 按 bbox 面积**升序**：容器里的字不多，墨量小 → 排前面。
    # 之前按 ink 降序取前 16，焊脚三角（ink=41，全页最小）直接被截掉，
    # 前面全是标题栏大框（ink 300~750）——目标被"排序"吃掉了。
    out.sort(key=lambda t: t[1])   # 按内部墨量升序：字少的容器优先，字多的多半是大框/表格格
    return out[:max_n]


def _read_shapes(gray, bw, shapes, cover):
    """对每个空心容器：描边 → 取内部墨迹 → 紧裁 + 25% 白边 → 多角度 rec。

    与 A 路（缺口团块）的差别：这里**不做开运算剥长线**，只沿容器轮廓描边。
    容器内部本来就没有长线，多一道开运算只会把细笔画一起削掉
    （实测：`1` 被削成 11×18，bbox 偏 20px，识别出来也对不上原位置）。
    这条路径与 tmp/_weld4 的成功流程一致（描边 + 紧裁 + 旋正 + 8× rec）。
    """
    picked = []
    H, W = gray.shape
    for poly, ink in shapes:
        x, y, w, h = cv2.boundingRect(poly.reshape(-1, 1, 2))
        # 容器内已经有 token 覆盖 → 不是缺口，跳过
        sub_cover = cover[y:y + h, x:x + w]
        if sub_cover.size and int((sub_cover > 0).sum()) / float(sub_cover.size) > 0.35:
            continue
        picked.append((poly, ink))
        if len(picked) >= 60:
            break
    if not picked:
        return []

    # 收集每个容器"内部墨迹"的候选字形
    cands = []
    for poly, _ink in picked:
        x, y, w, h = cv2.boundingRect(poly.reshape(-1, 1, 2))
        pad = 8
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
        win = bw[y0:y1, x0:x1].copy()
        local = poly - np.array([x0, y0])
        mask = np.zeros_like(win)
        cv2.drawContours(mask, [local.reshape(-1, 1, 2)], -1, 255, 3)
        clean = cv2.subtract(win, mask)
        # 只保留容器内部（内缩 2px，避免残余边线）
        inner = np.zeros_like(win)
        cv2.drawContours(inner, [local.reshape(-1, 1, 2)], -1, 255, -1)
        inner = cv2.erode(inner, np.ones((3, 3), np.uint8))
        clean = cv2.bitwise_and(clean, inner)
        if int((clean > 0).sum()) < 15:
            continue
        # 整块（多字符如 `20` 一起读）作为首选，另附每个连通域
        blocks = [clean]
        n, labels, stats, _ = cv2.connectedComponentsWithStats(clean, connectivity=8)
        for i in range(1, n):
            gx, gy, gw, gh, area = stats[i]
            if area < 15:
                continue
            blocks.append((labels[gy:gy + gh, gx:gx + gw] == i).astype(np.uint8) * 255)
        full_bbox = [x0, y0, x1, y1]
        for bi, blk in enumerate(blocks):
            ys, xs = np.where(blk > 0)
            if len(xs) < 8:
                continue
            bx0, by0 = int(xs.min()), int(ys.min())
            bx1, by1 = int(xs.max()) + 1, int(ys.max()) + 1
            pts = np.column_stack([xs, ys]).astype(np.float32)
            _c, (rw, rh), ang = cv2.minAreaRect(pts)
            if ang > 45:
                ang -= 90
            sub = 255 - blk[by0:by1, bx0:bx1]
            ph = max(4, int(max(bx1 - bx0, by1 - by0) * 0.25))
            sub = cv2.copyMakeBorder(sub, ph, ph, ph, ph, cv2.BORDER_CONSTANT, value=255)
            # 备选方向只留 3 个：+50° 是 tmp/_weld4 里对倾斜小字最稳的一档，
            # ang+90 覆盖"整串是竖排/侧排"的情形。再多只是线性加算力（实测 6 个变体
            # 让单页涨到 22s，而第 2 个变体之后几乎没有增益）。
            variants = [_rot_img(sub, 0.0)]
            for a in (ang + 90, 50):
                if abs(a) > 4:
                    variants.append(_rot_img(sub, a))
            bb = ([x0 + bx0, y0 + by0, x0 + bx1, y0 + by1] if bi else list(full_bbox))
            cands.append({"variants": variants, "bbox": bb, "whole": bi == 0})

    return _score_cands(cands)


def _score_cands(cands, take_whole_first=True):
    """批量识别候选（第 1 轮主方向，第 2 轮旋转变体），返回 token 列表。

    `whole` 候选（整容器一起读）优先：它天然对上"一个容器 = 一份内容"；
    但若整块识别失败，就退到单连通域，避免"整块读不出 → 整条丢掉"。
    """
    if not cands:
        return []
    r1 = _rec_batch([(c["variants"][0], "r1") for c in cands])
    good = [None] * len(cands)
    retry = []
    for i, (txt, conf) in enumerate(r1):
        if _ok(txt, conf):
            good[i] = (txt, conf)
        else:
            retry.append(i)
    if retry:
        imgs, owner = [], []
        for i in retry:
            for v in cands[i]["variants"][1:]:
                imgs.append((v, "r2"))
                owner.append(i)
        if imgs:
            r2 = _rec_batch(imgs)
            best = {}
            for k, (txt, conf) in enumerate(r2):
                if not _ok(txt, conf):
                    continue
                i = owner[k]
                if i not in best or conf > best[i][1]:
                    best[i] = (txt, conf)
            for i, v in best.items():
                good[i] = v

    # 整块成功 → 丢掉同容器内的单字候选（避免"20"和"2"/"0"各成一条）
    out = []
    whole_boxes = [c["bbox"] for i, c in enumerate(cands) if c.get("whole") and good[i]]
    for i, c in enumerate(cands):
        if not good[i]:
            continue
        if not c.get("whole"):
            bx = c["bbox"]
            if any(_inside(bx, wb) for wb in whole_boxes):
                continue
        txt, conf = good[i]
        out.append({"text": txt, "conf": round(conf, 4), "bbox": c["bbox"]})
    return out


def _inside(b, outer):
    return (b[0] >= outer[0] - 2 and b[1] >= outer[1] - 2
            and b[2] <= outer[2] + 2 and b[3] <= outer[3] + 2)


def _ok(txt, conf):
    if not txt or conf < CONF_MIN:
        return False
    if len(txt) > 6:
        return False
    return any(ch.isalnum() for ch in txt)


def _gap_blobs(bw, cover, max_n=MAX_BLOBS):
    """未被视觉引擎覆盖的墨迹团块，按 bbox 面积升序（小字优先）。"""
    unc = cv2.subtract(bw, cover)
    unc = cv2.morphologyEx(unc, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, _labels, stats, _ = cv2.connectedComponentsWithStats(unc, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < BLOB_INK_MIN:
            continue
        if w < 3 or h < 6 or w > 900 or h > 700:
            continue
        if max(w, h) > 520:
            continue                       # 大图形块（图框/剖面线区）不做字级补读
        dens = area / float(w * h)
        # 密度下限只能给到 0.03：空心三角 + 内嵌小字，整团密度天然就低
        # （实测目标团 250/2750≈0.09，阈值 0.10 会把它整条滤掉）
        if dens < 0.03:
            continue
        out.append((x, y, x + w, y + h, int(area)))
    out.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    return out[:max_n]


def _strip_hollow(win_bw, thick=4, max_box=140):
    """描掉**空心多边形**的边（三角/菱形/圆角框），保留其内部的字。

    判据是"填充率"：空心容器内部大部分是空白（fill≈0.1~0.4），实心字形/斑点是
    满的（fill≈1.0）。这条比"按长度剥线"可靠——实测焊脚三角边只有 40px，
    而字高估计一旦偏大（L=47）开运算就完全剥不动；轮廓描边不受尺度影响。
    返回 (mask, 描边个数)。
    """
    mask = np.zeros_like(win_bw)
    n = 0
    try:
        cnts, _ = cv2.findContours(win_bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    except Exception:
        return mask, 0
    for c in cnts:
        area = cv2.contourArea(c)
        if area < 100 or area > 20000:
            continue
        peri = cv2.arcLength(c, True)
        if peri <= 1:
            continue
        ap = cv2.approxPolyDP(c, 0.05 * peri, True)
        k = len(ap)
        if k < 3 or k > 6:
            continue
        x, y, w, h = cv2.boundingRect(ap)
        if min(w, h) < 10 or max(w, h) > max_box:
            continue
        diag = (w * w + h * h) ** 0.5
        if peri > 4.5 * diag:              # 细长条（引线/剖面线）
            continue
        inner = np.zeros_like(win_bw)
        cv2.drawContours(inner, [ap], -1, 255, -1)
        inner = cv2.erode(inner, np.ones((3, 3), np.uint8))
        ao = int((inner > 0).sum())
        if ao < 40:
            continue
        ink = int(cv2.bitwise_and(win_bw, inner).sum() / 255)
        if ink / float(ao) > 0.55:          # 实心 → 是笔画/斑点，不是容器
            continue
        cv2.drawContours(mask, [ap], -1, 255, thick)
        n += 1
    return mask, n


def _strip_lines(win_bw, glyph_h=22, thick=4):
    """剥长直粗线（引线/箭头/长边）**加**空心容器描边。返回 (clean_bw, 剥离像素数)。

    两道剥法是互补的：开运算管"长"（引线、图框），描边管"闭合形状"（三角/框）。
    实测只靠开运算时，40px 的三角边剥不掉（字高估计偏大 → L=47>40），
    识别结果依旧是"三角+字"整体 → rec 崩（`今`/`公`/`A` conf 0.26）。
    """
    h, w = win_bw.shape
    L = int(max(20, min(60, glyph_h * 1.4)))
    lines = np.zeros_like(win_bw)
    for ang in (0, 90, 45, -45):
        ker = np.zeros((L, L), np.uint8)
        if ang == 0:
            ker[L // 2, :] = 1
        elif ang == 90:
            ker[:, L // 2] = 1
        elif ang == 45:
            np.fill_diagonal(ker, 1)
        else:
            np.fill_diagonal(np.fliplr(ker), 1)
        lines = cv2.bitwise_or(lines, cv2.morphologyEx(win_bw, cv2.MORPH_OPEN, ker))
    lines = cv2.dilate(lines, np.ones((thick, thick), np.uint8))
    hollow, _nh = _strip_hollow(win_bw, thick=thick)
    mask = cv2.bitwise_or(lines, hollow)
    return cv2.subtract(win_bw, mask), int((mask > 0).sum())


def _glyph_candidates(clean, x0, y0, win_w, win_h):
    """剥线后的小连通域 → 候选字形框（含旋正后的待识别图）与 bbox。"""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(clean, connectivity=8)
    out = []
    for i in range(1, n):
        gx, gy, gw, gh, area = stats[i]
        if area < 15:
            continue
        if gw < MIN_GLYPH_W or gh < MIN_GLYPH_H:
            continue
        if gw > 0.95 * win_w or gh > 0.95 * win_h:
            continue
        if max(gw, gh) / max(1.0, min(gw, gh)) > MAX_GLYPH_ASPECT:
            continue
        comp = (labels == i).astype(np.uint8) * 255
        ys, xs = np.where(comp[gy:gy + gh, gx:gx + gw] > 0)
        if len(xs) < 10:
            continue
        pts = np.column_stack([xs, ys]).astype(np.float32)
        (_cx, _cy), (rw, rh), ang = cv2.minAreaRect(pts)
        if rw < 1 or rh < 1:
            continue
        if ang > 45:
            ang -= 90
        sub = 255 - comp[gy:gy + gh, gx:gx + gw]
        ph = max(4, int(max(gw, gh) * 0.25))
        sub = cv2.copyMakeBorder(sub, ph, ph, ph, ph, cv2.BORDER_CONSTANT, value=255)
        variants = [_rot_img(sub, 0.0)]
        if abs(ang) > 4:
            variants.append(_rot_img(sub, ang))
        variants.append(_rot_img(sub, ang + 90))
        out.append({"variants": variants, "bbox": [x0 + gx, y0 + gy, x0 + gx + gw, y0 + gy + gh]})
    return out


def _rot_img(img, deg):
    if abs(deg) < 0.5:
        return img
    hh, ww = img.shape
    M = cv2.getRotationMatrix2D((ww / 2, hh / 2), deg, 1.0)
    cos, sin = abs(M[0, 0]), abs(M[0, 1])
    nw, nh = int(hh * sin + ww * cos) + 2, int(hh * cos + ww * sin) + 2
    M[0, 2] += nw / 2 - ww / 2
    M[1, 2] += nh / 2 - hh / 2
    return cv2.warpAffine(img, M, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=255)


def _read_blobs(gray, bw, blobs, glyph_h=22):
    """缺口团块的兜底通道：剥线取字形候选 → 批量识别。"""
    cands = []
    stripped = 0
    seen = set()
    for b in blobs:
        bx0, by0, bx1, by1, _ink = b
        pad = 14
        H, W = gray.shape
        x0, y0 = max(0, bx0 - pad), max(0, by0 - pad)
        x1, y1 = min(W, bx1 + pad), min(H, by1 + pad)
        win = bw[y0:y1, x0:x1]
        clean, nl = _strip_lines(win, glyph_h=glyph_h)
        stripped += nl
        if int((clean > 0).sum()) < 15:
            continue
        for c in _glyph_candidates(clean, x0, y0, x1 - x0, y1 - y0):
            k = tuple(int(v) for v in c["bbox"])
            if k in seen:
                continue
            seen.add(k)
            cands.append({"variants": c["variants"], "bbox": c["bbox"]})
    return _score_cands(cands), stripped


# ---------------------------------------------------------------- A1. 局部超采样

# 实测（L97 p2 同一处 `20`）：300dpi → `30`(0.81)，450 → `10`(0.90)，600 → `F`(0.94)，
# **900dpi → `20`(0.995)**。放大插值没用，重新采样才有新信息——这是本通道的关键一招。
HI_TOKEN_PX = 64          # 目标字高像素：低于 60 时 `0` 与三角边线的粘连区不可分
HI_DPI_STEPS = (300, 450, 600, 750, 900, 1050, 1200)
# Hough 剥线参数：只剥"长直"段，曲线字符（`0`）不会被当线
# （minlen 用字高倍数表示：三角边 ≈ 1.8×字高，字笔画 ≈ 1.0×）
# 注意：这组参数是**经验值，不是自适应值**。实测同一容器、同一张 900dpi 图，
# thick 差 1px 或 minlen 差 5px，`20`(0.995) 就会变成 `2-`(0.982) 或空。
# 正确解法是让参数由容器几何推出（边长→minlen、线宽→thick、边向→角度），
# 见 docs/01-方案/图元容器通道_2026-12-08.md §7.1；在此之前不要默认开启。
HOUGH_PARAMS = ((1.2, 32, 4, 6), (1.5, 38, 4, 6))
HOUGH_ANGLES = (45, 50, 55, 0)


def need_dpi(glyph_h, base=300):
    """按"目标字高 ≥ HI_TOKEN_PX"反推渲染 DPI（取最近的档位）。"""
    want = base * HI_TOKEN_PX / max(1.0, float(glyph_h))
    for d in HI_DPI_STEPS:
        if d >= want:
            return d
    return HI_DPI_STEPS[-1]


def _hough_variants(bw, unit):
    """多参数剥离，返回 [(clean_bw, 剥线段数)]。unit = 1 个"字高"对应的像素数。"""
    out = []
    for minlen, thr, thick, topn in HOUGH_PARAMS:
        try:
            lines = cv2.HoughLinesP(bw, 1, np.pi / 360, threshold=thr,
                                    minLineLength=max(12, int(minlen * unit)),
                                    maxLineGap=3)
        except Exception:
            continue
        if lines is None:
            continue
        segs = sorted(((float(np.hypot(l[0][2] - l[0][0], l[0][3] - l[0][1])),
                        tuple(int(v) for v in l[0])) for l in lines), reverse=True)[:topn]
        m = np.zeros_like(bw)
        for _L, l in segs:
            cv2.line(m, (l[0], l[1]), (l[2], l[3]), 255, max(1, int(thick * unit)))
        out.append((cv2.subtract(bw, m), len(segs)))
    return out


def _tight(img_bw, pad=8):
    ys, xs = np.where(img_bw > 0)
    if len(xs) < 12:
        return None
    sub = 255 - img_bw[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    if sub.shape[0] < 8 or sub.shape[1] < 4:
        return None
    return cv2.copyMakeBorder(sub, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)


def _read_window_hi(pdf_path, page, rect_px, glyph_h, dpi, k_rec=None):
    """对一个 300dpi 矩形窗口做"超采样重渲染 → 剥直线 → 多角度 rec → 取最高置信"。

    返回 (text, conf, n_lines, dpi)。
    """
    import prim_deps
    try:
        r = prim_deps.render_clip(pdf_path, page, rect_px, src_dpi=300, dpi=dpi)
    except Exception:
        return None, 0.0, 0, dpi
    gray = _load_gray(r["png"])
    bw = _binarize(gray)
    sc = float(r["scale"])
    unit = sc                                  # 1 字高 →
    imgs, meta = [], []
    for clean, n_seg in _hough_variants(bw, unit):
        sub = _tight(clean)
        if sub is None:
            continue
        for ang in HOUGH_ANGLES:
            imgs.append((_rot_img(sub, float(ang)), "hi"))
            meta.append((n_seg, ang))
    if not imgs:
        return None, 0.0, 0, dpi
    res = _rec_batch(imgs, k=(k_rec if k_rec is not None else max(1.5, 3.0 / sc)))
    best = None
    for i, (txt, conf) in enumerate(res):
        if not _ok(txt, conf):
            continue
        # 同档 conf 时取更短的串：剥线不彻底会多读一个 `1`（实测 `120` 27 次 vs `20` 6 次，
        # 但 `20` 的置信更高 0.995>0.921）——两者都要，先比 conf 再比长度
        key = (round(conf, 3), -len(txt))
        if best is None or key > best[0]:
            best = (key, txt, conf, meta[i][0])
    if not best:
        return None, 0.0, 0, dpi
    return best[1], best[2], best[3], dpi


def _read_shapes_hi(gray, bw, shapes, cover, pdf_path, page, glyph_h):
    """容器通道（高 DPI 版）：容器 → 超采样窗口 → 剥线 → rec；再按"成对"外推第二个。"""
    H, W = gray.shape
    dpi = need_dpi(glyph_h)
    # 只做"小容器"：容器内的字高通常是边长的 0.4~0.6，尺寸上限压到 3×字高，
    # 标题栏大框（155×104）这类天然被筛掉——它们里面本来就有 token。
    cap = max(48, int(glyph_h * 3.0))
    cand = []
    for poly, ink in shapes:
        x, y, w, h = cv2.boundingRect(poly.reshape(-1, 1, 2))
        if max(w, h) > cap:
            continue
        sub_cover = cover[y:y + h, x:x + w]
        if sub_cover.size and int((sub_cover > 0).sum()) / float(sub_cover.size) > 0.30:
            continue
        cand.append((poly, ink))
    cand.sort(key=lambda t: t[1])          # 墨少的小容器优先（字少的框）
    picked = cand[:8]
    if not picked:
        return [], {"windows": 0, "dpi": dpi}

    out = []
    used = []
    n_win = 0

    def _do(rect_px, tag):
        nonlocal n_win
        rect_px = [int(max(0, rect_px[0])), int(max(0, rect_px[1])),
                   int(min(W - 1, rect_px[2])), int(min(H - 1, rect_px[3]))]
        if rect_px[2] - rect_px[0] < 10 or rect_px[3] - rect_px[1] < 10:
            return None
        n_win += 1
        txt, conf, n_seg, used_dpi = _read_window_hi(pdf_path, page, rect_px, glyph_h, dpi)
        if not txt:
            return None
        rec = {"text": txt, "conf": round(conf, 4), "bbox": rect_px,
               "page": page, "engine": ENGINE,
               "container": {"kind": "hi_shape", "method": "supersample+hough+rec",
                             "dpi": used_dpi, "stripped_segments": n_seg, "via": tag}}
        return rec

    for poly, _ink in picked:
        x, y, w, h = cv2.boundingRect(poly.reshape(-1, 1, 2))
        pad = max(4, int(glyph_h * 0.35))
        r0 = _do([x - pad, y - pad, x + w + pad, y + h + pad], "container")
        if r0:
            out.append(r0)
            used.append(r0["bbox"])
        # 成对：焊接符号的角焊缝三角沿边法向并排，间距 ≈ 0.7~1.3 个边长
        # （实测 L97 p2：第一三角边长 41，第二三角中心距 29.3 = 0.71×边长）
        # 只看本体读出的是"纯数字/短串"时才外推：字母/符号被读错时外推没有意义
        if not r0 or not all(ch.isdigit() or ch in ".-±φ∅" for ch in r0["text"]):
            continue
        P = poly.astype(np.float32)
        # 只沿**最长边**的法向：角焊缝三角的对边（斜边）就是与相邻三角的分界
        edges = []
        for ei in range(len(P)):
            p1, p2 = P[ei], P[(ei + 1) % len(P)]
            e = p2 - p1
            edges.append((float(np.hypot(*e)), ei, e))
        edges.sort(reverse=True)
        for L, ei, e in edges[:1]:
            p1 = P[ei]
            if L < 10:
                continue
            nrm = np.array([-e[1], e[0]], dtype=np.float32) / L
            for sign in (1, -1):
                for mul in (0.70, 0.85):
                    B = P + nrm * L * mul * sign
                    bx, by, bw_, bh_ = cv2.boundingRect(B.reshape(-1, 1, 2).astype(np.int32))
                    cand = [bx - pad, by - pad, bx + bw_ + pad, by + bh_ + pad]
                    if any(_iou(cand, u) > 0.30 for u in used):
                        continue
                    r = _do(cand, "pair")
                    if not r or r["conf"] < 0.93:   # 成对外推的闸门更严：猜错就是造数
                        continue
                    if any(_iou(r["bbox"], u) > 0.30 for u in used):
                        continue
                    r["container"]["pair_of"] = [int(v) for v in (x, y, w, h)]
                    out.append(r)
                    used.append(r["bbox"])
                    break
                else:
                    continue
                break
    return out, {"windows": n_win, "dpi": dpi}


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / float(max(1, ua))


# ---------------------------------------------------------------- B. 圆弧展开

def _find_circles(gray, max_n=3):
    scale = 0.5
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    blur = cv2.GaussianBlur(small, (7, 7), 2)
    cs = cv2.HoughCircles(blur, cv2.HOUGH_GRADIENT, dp=2.0,
                          minDist=min(small.shape) // 3, param1=140, param2=110,
                          minRadius=int(60 * scale), maxRadius=int(420 * scale))
    if cs is None:
        return []
    return [(float(c[0] / scale), float(c[1] / scale), float(c[2] / scale))
            for c in np.round(cs[0]).astype(np.float64)][:max_n]


def _refine_circle(bw, cx, cy, r, band=6.0, iters=6):
    """在初值附近用环上墨迹点做最小二乘圆拟合（双线圈时锁定最外一圈）。

    只在圆周围 1.5R 的窗口内取点：全页 np.where(bw>0) 在 3508×2481 上是
    八百多万次 hypot，每迭代一次重算 → 单页几十秒（实测过）。
    """
    H, W = bw.shape
    wx0, wy0 = max(0, int(cx - 1.6 * r)), max(0, int(cy - 1.6 * r))
    wx1, wy1 = min(W, int(cx + 1.6 * r)), min(H, int(cy + 1.6 * r))
    sub = bw[wy0:wy1, wx0:wx1]
    ys, xs = np.where(sub > 0)
    if len(xs) < 200:
        return cx, cy, r
    xs = xs + wx0
    ys = ys + wy0
    d = np.hypot(xs - cx, ys - cy)
    for _ in range(iters):
        m = (d > r - band) & (d < r + band)
        if m.sum() < 80:
            break
        X, Y = xs[m].astype(float), ys[m].astype(float)
        A = np.c_[X, Y, np.ones(len(X))]
        b = -(X ** 2 + Y ** 2)
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
        nx, ny = -sol[0] / 2, -sol[1] / 2
        nr = math.sqrt(max(1e-6, nx ** 2 + ny ** 2 - sol[2]))
        if abs(nr - r) > 40 or math.hypot(nx - cx, ny - cy) > 40:
            break
        cx, cy, r = nx, ny, nr
        d = np.hypot(xs - cx, ys - cy)
    return cx, cy, r


def _unwrap(gray, cx, cy, r_top, r_bot, h, phase=0.0):
    w = max(64, int(2 * math.pi * ((r_top + r_bot) / 2)))
    thetas = np.linspace(0, 2 * math.pi, w, endpoint=False) + phase
    rs = np.linspace(r_top, r_bot, h)
    T, R = np.meshgrid(thetas, rs)
    X = (cx + R * np.cos(T)).astype(np.float32)
    Y = (cy + R * np.sin(T)).astype(np.float32)
    return cv2.remap(gray, X, Y, interpolation=cv2.INTER_CUBIC, borderValue=255)


def _read_arc(gray, cx, cy, r):
    """扫带位置 × 相位，取最优。返回 dict 或 None。

    为什么必须扫：带上沿一旦压到圆环粗线，det 整条崩（实测 hi=1.00/0.96 全空）；
    文字带落在 0.86~0.94R 附近才读得出。圆心经最小二乘精修后仍有 ±0.02R 误差，
    单档靠不住。
    """
    best = None
    for top in ARC_TOPS:
        r_top, r_bot = int(r * top), int(r * (top - ARC_BAND))
        if r_top - r_bot < 14:
            continue
        for phase in ARC_PHASES:
            band = _unwrap(gray, cx, cy, r_top, r_bot, max(32, (r_top - r_bot) * 2), phase)
            band = cv2.resize(band, None, fx=1.0, fy=2.5, interpolation=cv2.INTER_CUBIC)
            toks = _ocr_line(band)
            if not toks:
                continue
            toks.sort(key=lambda t: t["bbox"][0])
            txt = "".join(t["text"] for t in toks)
            txt = "".join(ch for ch in txt if ch.isalnum())
            if len(txt) < 4:
                continue
            conf = float(np.mean([t["conf"] for t in toks]))
            han = sum(1 for ch in txt if "\u4e00" <= ch <= "\u9fff")
            score = (han, len(txt), conf)
            if best is None or score > best[0]:
                best = (score, {"text": txt, "conf": round(conf, 4),
                                "n_seg": len(toks),
                                "bbox": [cx - r, cy - r, cx + r, cy + r],
                                "band": [r_top, r_bot, top, round(phase, 3)]})
            if han >= ARC_GOOD_HAN and conf >= ARC_GOOD_CONF:
                return best[1]
    return best[1] if best else None


# ---------------------------------------------------------------- 入口

def read(png, page, W=None, H=None, occupied=None,
         cover_engines=("paddle_l1", "hunyuan_l2", "teleocr_l3"),
         max_blobs=MAX_BLOBS, enable_blob=False, enable_shape=True,
         pdf_path=None):
    """返回 (tokens, stat)。

    occupied: {engine: tokens}；`cover_engines` 决定"什么算已看见"。
      默认只认视觉引擎（paddle/hunyuan/teleocr）——pdf_text 是文本层（精确码点），
      它不算"视觉通道读到了"。`text_recall` 度量的正是"视觉通道能否独立复现文本层"，
      把 pdf_text 算进覆盖，这条通道就永远不触发（实测如此）。
      生产环境（无文本层扫描件）显式传 cover_engines=None 表示"全部引擎都算覆盖"。
    """
    t0 = time.time()
    stat = {"n": 0, "blob": 0, "arc": 0, "lines": 0, "rec_calls": 0, "sec": 0.0,
            "skip": None, "blobs": 0, "shapes": 0, "shape_hits": 0}
    try:
        gray = _load_gray(png)
    except Exception as e:
        stat["skip"] = "读图失败：%s" % e
        return [], stat
    H = H or gray.shape[0]
    W = W or gray.shape[1]
    bw = _binarize(gray)

    occ = occupied or {}
    cover_tokens = []
    for k, toks in occ.items():
        if cover_engines is None or k in cover_engines:
            cover_tokens.extend(toks or [])
    cover = _cover_mask(gray.shape, cover_tokens)

    tokens = []
    arc_mask = np.zeros(gray.shape, np.uint8)

    # 页内字高：剥线长度的基准（用既有 token 的 bbox 高中位数；无 token 时给 300dpi 经验值）
    # 用 1/3 分位而不是中位数：VLM 的块级 token 高 200~300px，中位数会被它拉高，
    # 剥线长度随之变大，40px 的三角边就剥不掉了（实测 glyph_h 被算成 36.9 → L=51.6）。
    _hs = sorted((t.get("bbox") or [0, 0, 0, 0])[3] - (t.get("bbox") or [0, 0, 0, 0])[1]
                 for t in cover_tokens
                 if 8 <= (t.get("bbox") or [0, 0, 0, 0])[3] - (t.get("bbox") or [0, 0, 0, 0])[1] <= 80)
    glyph_h = _hs[len(_hs) // 3] if _hs else 22
    glyph_h = max(14, min(40, glyph_h))

    # ---- B. 圆弧展开（先跑：它覆盖的环带不再做字级补读）----
    # 顺序有实测原因：先跑 A 会把印章弧上的字当"孤立缺口团"逐字读成
    # `人`/`山`/`白`/`王`/`田`（M50 p2 实测 19 条噪声），而弧上同样的内容
    # 由展开通道一次读全——同一区域两套读法是纯冗余，且碎片会把待人工顶上去。
    circles = []
    for cx, cy, r in _find_circles(gray):
        cx, cy, r = _refine_circle(bw, cx, cy, r)
        ring = np.zeros(gray.shape, np.uint8)
        cv2.circle(ring, (int(cx), int(cy)), int(r * 0.99), 255, -1)
        cv2.circle(ring, (int(cx), int(cy)), int(r * 0.60), 0, -1)
        ink = int(cv2.bitwise_and(bw, ring).sum() / 255)
        circles.append((ink, cx, cy, r, ring))
    circles.sort(key=lambda c: -c[0])
    for ink, cx, cy, r, ring in circles[:2]:
        if ink < BLOB_INK_MIN * 4:
            continue
        covered = int(cv2.bitwise_and(cv2.bitwise_and(bw, ring), cover).sum() / 255)
        gap = 1.0 - covered / float(ink) if ink else 0.0
        n_inside = 0
        for t in cover_tokens:
            b = t.get("bbox") or [0, 0, 0, 0]
            mx, my = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if math.hypot(mx - cx, my - cy) <= r:
                n_inside += 1
        if gap < GAP_MIN and n_inside < 2:
            continue
        got = _read_arc(gray, cx, cy, r)
        if not got:
            continue
        stat["arc"] += 1
        got.update({"page": page, "engine": ENGINE,
                    "container": {"kind": "arc", "method": "arc_unwrap",
                                  "center": [round(cx, 1), round(cy, 1)], "r": round(r, 1),
                                  "band": got.pop("band", None),
                                  "gap": round(gap, 2), "member_tokens": n_inside}})
        tokens.append(got)
        arc_mask = cv2.bitwise_or(arc_mask, ring)

    # ---- A0. 空心容器（三角/菱形/小框）：先做，因为它定位精确 ----
    shapes = _find_hollow_shapes(bw) if enable_shape else []
    stat["shapes"] = len(shapes)
    done_cover = cover.copy()
    if shapes and pdf_path:
        # 有 PDF 就走**局部超采样**：300dpi 下字与符号边线像素级粘连，
        # 放多大都必然伤字；重渲染到 ~900dpi 才有新信息（实测 `20` 0.81→0.995）。
        shop, _hst = _read_shapes_hi(gray, bw, shapes, cv2.bitwise_or(cover, arc_mask),
                                     pdf_path, page, glyph_h)
        stat["hi"] = _hst
        for g in shop:
            g["container"]["kind"] = "hi_shape"
            tokens.append(g)
        stat["shape_hits"] = len(shop)
        for g in shop:
            b = g["bbox"]
            cv2.rectangle(done_cover, (int(b[0]) - 6, int(b[1]) - 6),
                          (int(b[2]) + 6, int(b[3]) + 6), 255, -1)
    elif shapes:
        shop = _read_shapes(gray, bw, shapes, cv2.bitwise_or(cover, arc_mask))
        for g in shop:
            if arc_mask[int(min(g["bbox"][3], H - 1)), int(min(g["bbox"][2], W - 1))]:
                continue
            g.update({"page": page, "engine": ENGINE,
                      "container": {"kind": "hollow_shape", "method": "outline_strip+derot"}})
            tokens.append(g)
        stat["shape_hits"] = len(shop)
        # 容器已读出的位置不再走团块兜底（同一区域两套读法是纯冗余）
        for g in shop:
            b = g["bbox"]
            cv2.rectangle(done_cover, (int(b[0]) - 6, int(b[1]) - 6),
                          (int(b[2]) + 6, int(b[3]) + 6), 255, -1)

    # ---- A. 缺口团块（默认关）----
    # 为什么默认关：缺口里混着大量"文本层有、OCR 无"的独立文字（红章、细字），
    # 逐字 rec 只能得到孤立单字，bbox 落在残余笔画上（偏离真实字框 10~20px），
    # 既互证不上也定位不准——M50 p2 实测 21 条里 19 条是这类碎片。
    # 容器通道能定位准确，所以默认只走容器 + 弧；团块留作无容器场景的开关。
    if enable_blob:
        blobs = _gap_blobs(bw, cv2.bitwise_or(done_cover, arc_mask), max_n=max_blobs)
        stat["blobs"] = len(blobs)
        got, stripped = _read_blobs(gray, bw, blobs, glyph_h=glyph_h)
        stat["lines"] = stripped
        for g in got:
            if arc_mask[int(min(g["bbox"][3], H - 1)), int(min(g["bbox"][2], W - 1))]:
                continue                      # 落在弧带里 → 已由展开通道读过
            g.update({"page": page, "engine": ENGINE,
                      "container": {"kind": "gap_blob", "method": "strip_lines+derot"}})
            tokens.append(g)
        stat["blob"] = len(tokens) - stat["arc"] - stat["shape_hits"]

    stat["n"] = len(tokens)
    stat["rec_calls"] = _REC_CALLS[0]
    stat["sec"] = round(time.time() - t0, 2)
    return tokens, stat


def fmt_stat(st):
    if st.get("skip"):
        return "跳过（%s）" % st["skip"]
    return ("%d 条 | 容器 %d（命中 %d）/ 缺口团 %d（候选 %d）/ 弧 %d | rec %d 批 | %.2fs"
            % (st["n"], st.get("shapes") or 0, st.get("shape_hits") or 0,
               st["blob"], st.get("blobs") or 0, st["arc"],
               st.get("rec_calls") or 0, st["sec"]))


def main():
    import json
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    toks, st = read(args[0], 1)
    if "--json" in sys.argv:
        print(json.dumps({"tokens": toks, "stat": st}, ensure_ascii=False, indent=1))
    else:
        print("[prim]", fmt_stat(st))
        for t in toks:
            print("  %-24r conf=%.3f bbox=%s" % (t["text"][:22], t["conf"],
                                                 [round(v) for v in t["bbox"]]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
