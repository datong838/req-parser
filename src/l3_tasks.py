# -*- coding: utf-8 -*-
"""l3_tasks.py — L3 TeleOCR 任务分流（A19 / A24 根治）。

为什么需要
----------
TeleOCR 的任务分支由 **prompt 字面量**决定，一张图一次只能跑一个任务；
整页 table prompt 遇到「多表格 + 正文 + 坐标盒」混合页会把整页塞进一张 OTSL，
2026-12-02 实测 `cov_13201_p2` 在 max_tokens=2048 和 4096 都被砍断，
末尾测试表反复重复——**这不是容量问题，是任务/版面混跑问题**。

本模块只做确定性版面规划，不加载模型：
  1. 按工程图惯例切 5 个语义区（带重叠，避免切掉边框字）；
  2. 每区独立跑 table 任务，一次会话批量发（A19：一图一任务，不混跑）；
  3. 全图连一个「横竖交叉」格子都没有时才退化成整页 text 任务；
  4. 每个任务的 max_tokens 从 config/decode.json 读（按任务，不全局调大）。

注意：不能用像素交叉点数**丢弃**某个区——工程图的轮廓线/尺寸线也会形成大量
交叉（实测 5 个区全中），误丢会漏表格。它只用于"这页是否完全没表格"的兜底。

产物是 `plan()` 返回的请求列表，交给 `gpu_lease.run_batch()` 在**一次会话**里跑完，
仍遵守 G8（结束即 terminate + 断言显存回落）。
"""
import os

import decode_lock
import engines

# 语义区比例（GB/T 图纸惯例 + 实测 21 件布局）；带 overlap 防止表格跨边界被切。
_ZONE_SPECS = (
    ("top",    (0.00, 0.00, 1.00, 0.27)),
    ("main",   (0.00, 0.22, 0.74, 0.80)),
    ("notes",  (0.70, 0.22, 1.00, 0.58)),
    ("title",  (0.70, 0.54, 1.00, 1.00)),
    ("bottom", (0.00, 0.76, 0.74, 1.00)),
)

# 图形区不发 L3：见 plan() 的说明（实测两种 prompt 都退化，且不属于 L3 契约）
SKIP_ZONES = ("main",)


def semantic_zones(width, height):
    """返回 5 个带名称的语义区 bbox（像素，已夹到图幅内）。"""
    w, h = int(width), int(height)
    out = []
    for name, (x0, y0, x1, y1) in _ZONE_SPECS:
        box = [max(0, int(w * x0)), max(0, int(h * y0)),
               min(w, int(w * x1)), min(h, int(h * y1))]
        if box[2] - box[0] >= 80 and box[3] - box[1] >= 80:
            out.append({"name": name, "bbox": box})
    return out


def _longest_run(mask):
    """一维 bool 数组里最长连续 True 的长度。"""
    import numpy as np
    a = np.concatenate(([0], mask.astype("int8"), [0]))
    d = np.diff(a)
    starts = np.flatnonzero(d == 1)
    ends = np.flatnonzero(d == -1)
    if not starts.size:
        return 0
    return int((ends - starts).max())


def _group_mid(indices, gap=2):
    """把相邻的行/列索引并成一条线（线宽 1~3px），取中点。"""
    if not indices:
        return []
    out = []
    start = prev = int(indices[0])
    for raw in indices[1:]:
        v = int(raw)
        if v - prev <= gap:
            prev = v
        else:
            out.append((start + prev) // 2)
            start = prev = v
    out.append((start + prev) // 2)
    return out


def grid_score(image_path):
    """像素投影判定表格：长横线 × 长竖线的**交叉点数**。

    只看「有横线/有竖线」会把工程图的轮廓线和尺寸线也算成表格（实测 5 个区全中）。
    真正区分表格的是**成组交叉**：横竖线在格点处相交。这个信号零模型、
    对坐标盒/正视图不敏感，实测能把 cov_13201_p2 的 bottom/title/top 挑出来，
    同时排掉 main（坐标盒）和 notes（右上有细碎框线）。
    """
    import numpy as np
    from PIL import Image
    with Image.open(image_path) as im:
        gray = np.asarray(im.convert("L"), dtype=np.uint8)
    ink = gray < 200
    h, w = ink.shape
    min_h_run = max(20, int(w * 0.12))
    min_v_run = max(20, int(h * 0.12))
    h_rows = _group_mid([y for y, row in enumerate(ink)
                         if _longest_run(row) >= min_h_run])
    v_cols = _group_mid([x for x, col in enumerate(ink.T)
                         if _longest_run(col) >= min_v_run])
    inter = sum(1 for y in h_rows for x in v_cols if ink[y, x])
    return {"h_lines": len(h_rows), "v_lines": len(v_cols),
            "intersections": inter,
            "min_h_run": min_h_run, "min_v_run": min_v_run,
            "size": [w, h]}


def is_table(grid):
    """表格判据：成组交叉点 ≥ 6，且横竖线各 ≥ 3 条。

    阈值来源：2026-12-02 两张真实图（cov_13201_p2 / v_36111_p1）上的
    分区投影实测；不是拍脑袋。低于阈值走 text 任务，避免把正文硬套 OTSL。
    """
    h, v, x = grid["h_lines"], grid["v_lines"], grid["intersections"]
    return h >= 3 and v >= 3 and x >= 6


def _crop_box(im_width, im_height, bbox, pad=8):
    """裁剪框（含 pad，夹到图幅内）。单独成函数：`plan()` 要把同一个框交给
    版面证据换算（归一化坐标 → 页面像素），不能只让 `_crop` 自己知道。"""
    return [max(0, bbox[0] - pad), max(0, bbox[1] - pad),
            min(im_width, bbox[2] + pad), min(im_height, bbox[3] + pad)]


def _crop(image_path, bbox, out_path, pad=8):
    from PIL import Image
    with Image.open(image_path) as im:
        box = _crop_box(im.width, im.height, bbox, pad)
        im.crop(tuple(box)).save(out_path)
    return out_path


def _col_extent(ink, x):
    """某列最长的连续墨迹段 → (y0, y1, len)。表格竖线的"高度"就是它的跨度。"""
    col = ink[:, x]
    best, i, n = (0, 0, 0), 0, len(col)
    while i < n:
        if col[i]:
            j = i
            while j < n and col[j]:
                j += 1
            if j - i > best[2]:
                best = (i, j, j - i)
            i = j
        else:
            i += 1
    return best


def detect_table_blocks(image_path, min_run_ratio=0.05, min_lines=3, max_blocks=4):
    """按**表格线**找表格块，返回 [{bbox, v_lines, h_lines, y0, y1}]。

    为什么不能靠固定比例分区（A31，2026-12-03 实测）：761 p4 的技术要求表
    y 跨度 0.43~0.97，横跨 `main`(0.22~0.80) 与 `bottom`(0.76~1.00)，
    而 `main` 在 `SKIP_ZONES` 里不发 L3 → **表上半（19/18 两行）三票里 L3 完全缺席**，
    下半被切一半还混进隔壁温度表（4×15 行错位）。这是切区方式的问题，不是模型能力。

    做法：竖线按**跨度重叠**聚簇（同一张表的竖线 y 范围重合），
    簇内 ≥3 条竖线且簇的 y 区间内 ≥3 条横线 → 一个表格块。
    阈值取 0.05（=175px @3508 宽），因为 `grid_score` 的 0.12 只够抓"大表"，
    标题栏/公差表这类小表的竖线会漏。
    """
    import numpy as np
    from PIL import Image
    with Image.open(image_path) as im:
        gray = np.asarray(im.convert("L"), dtype=np.uint8)
    ink = gray < 200
    h, w = ink.shape
    min_h_run = max(20, int(w * min_run_ratio))
    min_v_run = max(20, int(h * min_run_ratio))
    h_rows = _group_mid([y for y, row in enumerate(ink)
                         if _longest_run(row) >= min_h_run])
    v_cols = _group_mid([x for x, col in enumerate(ink.T)
                         if _longest_run(col) >= min_v_run])
    if len(v_cols) < min_lines or len(h_rows) < min_lines:
        return []

    ext = []
    for x in v_cols:
        y0, y1, ln = _col_extent(ink, x)
        # 图框（页边框/图幅边界）要剔掉：它贯穿全高，会把所有表格串成一簇，
        # 实测首版就是这样把整页判成 93% 的"一张大表"。
        if ln >= min_v_run and (y1 - y0) < 0.85 * h:
            ext.append((x, y0, y1))
    if len(ext) < min_lines:
        return []

    # 贪心聚簇：以**簇首的跨度**为锚，重叠 ≥60% 才并入。
    # 不用并查集——链式传递会把"边框→表A→表B"串成一片（首版踩过）。
    groups, cur = [], None
    for e in sorted(ext, key=lambda t: (t[1], t[0])):
        if cur is None:
            cur = [e]
            continue
        base = min(cur[0][2] - cur[0][1], e[2] - e[1])
        ov = min(cur[0][2], e[2]) - max(cur[0][1], e[1])
        if base > 0 and ov / base >= 0.6:
            cur.append(e)
        else:
            groups.append(cur)
            cur = [e]
    if cur:
        groups.append(cur)

    blocks = []
    for members in groups:
        if len(members) < min_lines:
            continue
        x0, x1 = min(m[0] for m in members), max(m[0] for m in members)
        y0, y1 = min(m[1] for m in members), max(m[2] for m in members)
        if x1 - x0 < w * 0.05 or y1 - y0 < h * 0.05:
            continue
        xm = (x0 + x1) // 2
        n_h = sum(1 for y in h_rows if y0 - 5 <= y <= y1 + 5 and ink[y, xm])
        if n_h < min_lines:
            continue
        blocks.append({"bbox": [int(x0), int(y0), int(x1), int(y1)],
                       "v_lines": len(members), "h_lines": int(n_h),
                       "h_rows": [int(y) for y in h_rows if y0 - 5 <= y <= y1 + 5],
                       "area": (x1 - x0) * (y1 - y0)})
    blocks.sort(key=lambda b: -b["area"])
    return blocks[:max_blocks]


def _overlap_ratio(box, other):
    """box 被 other 覆盖的面积比例（用于判断"这个固定区里大部分是同一张表"）。"""
    x0, y0 = max(box[0], other[0]), max(box[1], other[1])
    x1, y1 = min(box[2], other[2]), min(box[3], other[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    a = max(1, (box[2] - box[0]) * (box[3] - box[1]))
    return (x1 - x0) * (y1 - y0) / a


def plan(image_path, out_dir):
    """生成 L3 请求计划。

    返回 [{task, zone, image, prompt, max_tokens, grid}, ...]
    `task` 只会是 table / text；layout 是版面证据，由 A21 单独消费，不进三票。

    **main（图形区）不发 L3**（2026-12-02 批次2 实测）：
    该区是视图/标注区，table 与 text 两种 prompt 都退化复读
    （`<fcel>6<nl>` / `209.5+0.3 □ 0.1` 反复），抬 max_tokens 只是把复读拉长。
    L3 的契约本来就只有"技术要求/表格/标题栏"，图形区归 L2 整图对照。
    因此这里是**显式跳过并留原因**，不是悄悄少发一个区。
    """
    if not os.path.exists(image_path):
        raise FileNotFoundError(image_path)
    os.makedirs(out_dir, exist_ok=True)
    from PIL import Image
    with Image.open(image_path) as im:
        w, h = im.size

    # A31：固定比例分区会把跨区大表切开 → 用检测到的表格块**扩张**分区，
    # 而不是新增分区（新增会重复读同一张表，也改变 L3 调用数）。扩张后 zone 数不变。
    blocks = detect_table_blocks(image_path)
    zones = [dict(z) for z in semantic_zones(w, h)]
    # 每张表只让**覆盖它面积最大的那个非跳过区**吞下整块。
    # 不做"每个区各自扩张"——实测会让 notes/title 互相吞成三张一样大的巨图，
    # 同一张表被读三遍且更容易截断（2026-12-03 首版踩过）。
    for b in blocks:
        best, best_r = None, 0.0
        for z in zones:
            if z["name"] in SKIP_ZONES:
                continue
            r = _overlap_ratio(b["bbox"], z["bbox"])
            if r > best_r:
                best, best_r = z, r
        if best is not None and best_r >= 0.15:      # 至少 15% 落在该区，才让它吞
            bb = best["bbox"]
            best["bbox"] = [max(0, min(bb[0], b["bbox"][0])),
                            max(0, min(bb[1], b["bbox"][1])),
                            min(w, max(bb[2], b["bbox"][2])),
                            min(h, max(bb[3], b["bbox"][3]))]
            best["expanded"] = True                  # 留痕：这个区被表格块撑大了
            best.setdefault("swallowed", []).append(b["bbox"])
            best.setdefault("h_rows", []).extend(b.get("h_rows") or [])

    # 吞并后 zone 可能变太大（p4 吞完 1330px / 地基页 top 撑到 32% 页面积），
    # 整块发一次会 `finish=length` 被砍。按**表内横线**（行边界）切成 k 块：
    #   k = max(⌈面积/0.20 页⌉, ⌈高度/0.38 页⌉)，切点取最接近等分位置的横线；
    #   找不到合适横线就不切（宁可让闸门报截断，也不切断一行）。
    split_zones = []
    for z in zones:
        b = z["bbox"]
        hh, ww = b[3] - b[1], b[2] - b[0]
        if z.get("expanded") and z.get("h_rows") and ww * hh > 0.20 * w * h:
            import math
            k = max(int(math.ceil(ww * hh / (0.20 * w * h))),
                    int(math.ceil(hh / (0.38 * h))))
            cuts, ok = [], True
            for i in range(1, max(2, k)):
                target = b[1] + hh * i / max(2, k)
                cand = [y for y in sorted(set(z["h_rows"]))
                        if b[1] + 0.06 * hh < y < b[3] - 0.06 * hh
                        and all(abs(y - c) > 0.04 * h for c in cuts)]
                if not cand:
                    ok = False
                    break
                cuts.append(min(cand, key=lambda y: abs(y - target)))
            if ok and cuts:
                cuts.sort()
                edges = [b[1]] + cuts + [b[3]]
                parts = [[b[0], edges[i], b[2], edges[i + 1]] for i in range(len(edges) - 1)]
                parts = [pt for pt in parts if pt[3] - pt[1] > 0.05 * h]
                if len(parts) > 1:
                    for i, pb in enumerate(parts):
                        split_zones.append(dict(z, bbox=pb, name="%s#%d" % (z["name"], i + 1)))
                    continue
        split_zones.append(z)
    zones = split_zones

    reqs = []
    any_grid = False
    for z in zones:
        if z["name"] in SKIP_ZONES:
            continue
        fp = os.path.join(out_dir, "zone_%s.png" % z["name"])
        _crop(image_path, z["bbox"], fp)
        g = grid_score(fp)
        any_grid = any_grid or is_table(g)
        task = "table"
        reqs.append({
            "task": task,
            "zone": z["name"],
            "image": fp,
            "bbox": z["bbox"],
            # 实际裁剪框（含 pad）：版面输出是相对这张裁剪图的 0~1000 坐标，
            # 少了这个就只能拿语义区 bbox 近似，边缘会差 pad 个像素。
            "crop_bbox": _crop_box(w, h, z["bbox"]),
            "prompt": engines.TELEOCR_PROMPTS[task],
            "max_tokens": decode_lock.max_tokens_for("teleocr_l3", task),
            "grid": g,
            "expanded": bool(z.get("expanded")),
            "table_blocks": blocks,
            "swallowed": z.get("swallowed") or [],
        })

    if not any_grid:
        reqs = []
        # 没有表格区：整页按 text 任务读，避免 table prompt 把正文硬套成 OTSL。
        task = "text"
        reqs.append({
            "task": task,
            "zone": "full",
            "image": image_path,
            "bbox": [0, 0, w, h],
            "crop_bbox": [0, 0, w, h],
            "prompt": engines.TELEOCR_PROMPTS[task],
            "max_tokens": decode_lock.max_tokens_for("teleocr_l3", task),
            "grid": grid_score(image_path),
        })
    return reqs


def run(plans):
    """把分区规划跑成结果（一次会话批量 + 退化弃权标注）。

    为什么收在这里而不是散在调用方：`e2e_pipeline` / `foundation_check` / 基准脚本
    都要"规划→执行→标注"这一套，三处各写一遍必然漂移（历史教训：两个 lease 脚本）。

    **不做长度升级**（2026-12-02 实测推翻）：`finish=length` 在这些页上不是
    "容量差一点"，而是**退化复读**——2048 吐 `<fcel>6<nl>` 反复，抬到 4096
    只是把复读拉长到 6431 字符（23.9s），仍 length。所以这里做的是
    **检测复读并标 `abstain`**，让下游按"弃权"处理，而不是拿垃圾当证据。
    """
    import gpu_lease
    import vlm_parse

    reqs = [{"image": p["image"], "prompt": p["prompt"], "max_tokens": p["max_tokens"]}
            for p in plans]
    # 升级带闸：只有"真内容被截断"才值得抬上限重发；
    # 复读退化抬了只是把垃圾拉长（实测 4096 仍 length，耗时翻倍）。
    outs = gpu_lease.run_batch(
        "teleocr_l3", reqs,
        escalate_to=decode_lock.escalate_to("teleocr_l3"),
        escalate_guard=lambda t: not vlm_parse.is_degenerate(t))
    for o in outs:
        ratio = vlm_parse.repetition_ratio(o.get("text", ""))
        o["repetition_ratio"] = round(ratio, 3)
        o["abstain"] = bool(vlm_parse.is_degenerate(o.get("text", "")))
    return outs
