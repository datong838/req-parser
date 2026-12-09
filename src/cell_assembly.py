"""按检测到的**格（框线围成的小矩形）**组装读数。

为什么需要：
  形位公差基准框（`⌖ Ø0.6 A B M C M`）、标题栏字段、BOM 单元格，
  在图上都是"一个格子一份内容"，但 OCR 会按字符/词切成多段：
    paddle 读 `A` + `BM` + `CM`，hunyuan 读 `A`+`B`+`M`+`C`+`M`。
  它们的**并簇**判据（同值/一字之差/长公共子串）对"同一格被切成不同段"无解，
  于是每段各成一条单源，白占人工。

做法（不合成、不猜）：
  1. 用形态学检测横竖框线，取边长受限的小矩形当"格"；
  2. 每个格内，**每个引擎**把自己的 token 按 x 排序拼起来，当作"这家对该格的读数"；
  3. 用这个读数替换原来那批碎片（坐标取本引擎碎片的并集，`assembled_from` 留全部原文）。
  仲裁仍交给互证层：同格两家拼出同一串 → 采信；拼得不同 → 冲突可见。

刻意不做的事：
  - 不跨格拼（格边界就是语义边界，实测跨格拼会得到 `ABMCMBMCM` 这种怪物）；
  - 不用"紧邻间隙"猜格（框间隙与字符间隙同量级，纯几何分不开，必须靠框线）；
  - 不合成任何引擎都没读出的字符串（每个 token 的文本都来自该引擎自己的碎片）。
"""
import os

import numpy as np

# 格的尺寸上限：再大就不是"一个字段"了（会是整张图框或大表区）
MAX_W = 520
MAX_H = 210
MIN_W = 14
MIN_H = 14
MIN_AREA = 600

# 一个 token 至少有多少比例落在格里才归它（防止跨界长文本被拽进格子）
INSIDE_RATIO = 0.6

# 只对"短符号串"格做拼装：形位公差框（`A`/`BM`/`0.6`）、单位格、序号格。
# 大格（含字段名、句子、多个字段）拼起来各家顺序不同 → 制造假冲突，
# 实测全批次：H66A三排 冲突 33→48、收录率跌破 100%。所以按内容白名单收紧。
_PIECE_RE = None
_MAX_PIECE = 4          # 单个碎片最多 4 字符（`BM`、`±0.1`、`0.6`）
_MAX_ASSEMBLED = 12     # 拼完最多 12 字符
_ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.+-±φΦ∅/×x "


def _piece_ok(t):
    """碎片是否可以参与拼装（短符号串）。"""
    tx = (t or "").strip()
    if not tx or len(tx) > _MAX_PIECE:
        return False
    return all(ch in _ALNUM for ch in tx)


def _cell_eligible(groups):
    """整格是否够格拼装：所有引擎的所有碎片都必须是短符号串，且拼完不超长。"""
    for group in groups.values():
        if len(group) < 2:
            continue
        for t in group:
            if not _piece_ok(t.get("text")):
                return False
    joined = 0
    for group in groups.values():
        joined = max(joined, sum(len((t.get("text") or "").strip()) for t in group))
    return joined <= _MAX_ASSEMBLED


def detect_cells(png, cache_dir=None):
    """检测"格"（框线围成的小矩形）。返回 [(x, y, w, h), ...]。

    页图是渲染图（已按 /Rotate 旋转），所以框线是横平竖直的，直接做形态学即可。
    """
    import cv2

    path = png
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return []
    bw = cv2.adaptiveThreshold(img, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                               cv2.THRESH_BINARY_INV, 25, 10)
    v = cv2.morphologyEx(bw, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_RECT, (1, 30)))
    h = cv2.morphologyEx(bw, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_RECT, (30, 1)))
    grid = cv2.dilate(cv2.add(v, h), cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    cnts, _ = cv2.findContours(grid, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    cells = []
    for c in cnts:
        x, y, w, hh = cv2.boundingRect(c)
        if w < MIN_W or hh < MIN_H or w > MAX_W or hh > MAX_H:
            continue
        if w * hh < MIN_AREA:
            continue
        cells.append((int(x), int(y), int(w), int(hh)))
    # 去重（同一格可能被内外轮廓各算一次）
    out, seen = [], set()
    for c in sorted(cells, key=lambda c: -c[2] * c[3]):
        key = (c[0] // 4, c[1] // 4, c[2] // 4, c[3] // 4)
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def _inside_ratio(bbox, cell):
    x, y, w, h = cell
    x0, y0, x1, y1 = [float(v) for v in bbox]
    ix = max(0.0, min(x1, x + w) - max(x0, x))
    iy = max(0.0, min(y1, y + h) - max(y0, y))
    area = max(1e-6, (x1 - x0) * (y1 - y0))
    return (ix * iy) / area


def _has_pos(b):
    return b and [float(v) for v in b] != [0.0, 0.0, 0.0, 0.0]


def assemble(reads, cells, page):
    """把每个格内、每个引擎的碎片拼成一个读数。返回 (reads2, stats)。

    reads: {engine: [token, ...]}；token 需含 text/bbox
    """
    stat = {"cells": len(cells), "assembled": 0, "engines": 0, "multi_src_cells": 0}
    if not cells:
        return reads, stat

    # 给每个 token 找归属的格（取"包含比例最高且达阈值"的那个；并列取面积最小的格）
    out = {e: [] for e in reads}
    assigned = {e: {} for e in reads}      # engine -> cell_idx -> [tok]
    for e, toks in reads.items():
        if e == "teleocr_l3":
            # L3 的 token 是**分区级**坐标（或零框），按格拼会把不同段的字粘一起，
            # 而且结构证据走独立路径（不下发 assembled_from）→ 收录率会跌破 100%。
            out[e] = list(toks)
            continue
        for t in toks:
            b = t.get("bbox")
            if not _has_pos(b):
                out[e].append(t)
                continue
            best, best_ratio, best_area = None, 0.0, 1e18
            for ci, c in enumerate(cells):
                r = _inside_ratio(b, c)
                if r < INSIDE_RATIO:
                    continue
                area = c[2] * c[3]
                if r > best_ratio + 1e-9 or (abs(r - best_ratio) < 1e-9 and area < best_area):
                    best, best_ratio, best_area = ci, r, area
            if best is None:
                out[e].append(t)           # 不属于任何格：原样保留
            else:
                assigned[e].setdefault(best, []).append(t)

    # 白名单：整格不够格就不拼（碎片原样保留）
    for ci in list(assigned.keys()):
        pass
    eligible = {}
    all_cells = {}
    for e, per_cell in assigned.items():
        for ci, group in per_cell.items():
            all_cells.setdefault(ci, {})[e] = group
    for ci, groups in all_cells.items():
        eligible[ci] = _cell_eligible(groups)

    cell_engines = {}
    for e, per_cell in assigned.items():
        for ci, group in per_cell.items():
            cell_engines.setdefault(ci, set()).add(e)
            if not eligible.get(ci, False):
                for t in group:            # 不够格：原样放回（保留 cell 标记便于归组）
                    t2 = dict(t)
                    t2["cell"] = list(cells[ci])
                    out[e].append(t2)
                continue
            if len(group) == 1:
                one = dict(group[0])       # 单条：无需拼，但保留 cell 标记
                one["cell"] = list(cells[ci])
                one["assembled_by"] = e
                out[e].append(one)
                continue
            group.sort(key=lambda t: (float(t["bbox"][0]), float(t["bbox"][1])))
            xs0 = min(float(t["bbox"][0]) for t in group)
            ys0 = min(float(t["bbox"][1]) for t in group)
            xs1 = max(float(t["bbox"][2]) for t in group)
            ys1 = max(float(t["bbox"][3]) for t in group)
            merged = dict(group[0])
            merged["text"] = "".join((t.get("text") or "").strip() for t in group)
            merged["bbox"] = [round(xs0, 2), round(ys0, 2), round(xs1, 2), round(ys1, 2)]
            merged["cell"] = list(cells[ci])
            merged["assembled_by"] = e
            merged["assembled_from"] = [
                {"engine": e, "text": t.get("text"), "bbox": t.get("bbox")}
                for t in group]
            if any(t.get("spot") for t in group):
                merged["spot"] = True
            out[e].append(merged)
            stat["assembled"] += 1

    stat["engines"] = sum(len(v) for v in assigned.values())
    stat["multi_src_cells"] = sum(1 for v in cell_engines.values() if len(v) >= 2)
    return out, stat


def fmt_stat(stat):
    return "格 %d ｜ 拼装 %d 次 ｜ 多引擎同格 %d" % (
        stat.get("cells", 0), stat.get("assembled", 0), stat.get("multi_src_cells", 0))
