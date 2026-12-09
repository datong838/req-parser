# -*- coding: utf-8 -*-
"""layout_split.py — M3b · 版面分区（P2，取自 eDOCr2 思想）。

为什么需要：整图直喂引擎，密集标注区必漏（本测试 PDF 每页 6269 矢量对象）。
eDOCr2（Machines 2025）实测：分区后分管道处理，文本召回 93.75%、CER<1%。

v1 策略（无训练模型，纯投影+规则；够用就先跑通，P3 若召回不足再上 YOLO）：
  1. 水平投影找"文字带"（行方向的墨迹密度峰谷）→ 切成若干水平带
  2. 每条带若过宽（> max_band_h），再按垂直投影二次切
  3. 每区带 bbox 返回，下游按区调引擎（密集区可单独放大）

输出契约：
  [{"id","bbox":[x0,y0,x1,y1],"kind","ink_ratio","area"}]
  kind: "band"（水平带）/ "tile"（二次切块）

用法：
  python src/layout_split.py <png> [--min-ink 0.005]
"""
import sys


def _load_gray(image_path):
    """灰度 numpy 数组（PIL 读取，避免引入 opencv 重依赖）。"""
    import numpy as np
    from PIL import Image
    im = Image.open(image_path).convert("L")
    return np.asarray(im, dtype=np.uint8)


def ink_profile(gray, axis):
    """墨迹投影：返回每个行列的非白像素比例（<200 视为墨迹）。"""
    import numpy as np
    ink = (gray < 200)
    if axis == 0:      # 行方向（每行的墨迹比例）
        return ink.mean(axis=1)
    else:              # 列方向
        return ink.mean(axis=0)


def _segments(profile, min_ink):
    """把投影曲线切成连续有墨的段 [(start,end)]，忽略总墨量过低的段。"""
    segs = []
    start = None
    for i, v in enumerate(profile):
        if v >= min_ink:
            if start is None:
                start = i
        else:
            if start is not None:
                if i - start >= 8:          # 太薄的段丢弃（噪声）
                    segs.append((start, i))
                start = None
    if start is not None and len(profile) - start >= 8:
        segs.append((start, len(profile)))
    return segs


def split(image_path, min_ink=0.005, max_band_h=None, merge_gap=12):
    """主入口：返回分区列表（按 y 排序）。"""
    import numpy as np
    gray = _load_gray(image_path)
    H, W = gray.shape
    max_band_h = max_band_h or max(int(H * 0.45), 200)

    rows = ink_profile(gray, 0)
    row_segs = _segments(rows, min_ink)

    # 合并间距很小的相邻带（避免把一行字切成碎片）
    merged = []
    for s, e in row_segs:
        if merged and s - merged[-1][1] <= merge_gap:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))

    regions = []
    rid = 0
    for y0, y1 in merged:
        band = gray[y0:y1, :]
        if band.size == 0:
            continue
        band_h = y1 - y0
        if band_h <= max_band_h:
            rid += 1
            regions.append({
                "id": "r%02d" % rid,
                "bbox": [0, int(y0), int(W), int(y1)],
                "kind": "band",
                "ink_ratio": round(float((band < 200).mean()), 4),
                "area": int(W * band_h),
            })
        else:
            # 过高的带 → 垂直投影二次切
            cols = ink_profile(band, 1)
            col_segs = _segments(cols, min_ink)
            if not col_segs:
                rid += 1
                regions.append({
                    "id": "r%02d" % rid,
                    "bbox": [0, int(y0), int(W), int(y1)],
                    "kind": "band",
                    "ink_ratio": round(float((band < 200).mean()), 4),
                    "area": int(W * band_h),
                })
                continue
            for x0, x1 in col_segs:
                if (x1 - x0) < 80:      # 细条（图框线/边框）丢弃，不喂引擎
                    continue
                rid += 1
                sub = band[:, x0:x1]
                regions.append({
                    "id": "r%02d" % rid,
                    "bbox": [int(x0), int(y0), int(x1), int(y1)],
                    "kind": "tile",
                    "ink_ratio": round(float((sub < 200).mean()), 4),
                    "area": int((x1 - x0) * band_h),
                })
    return regions


def named_zones(width, height):
    """工程图标准分区的**语义先验**（GB/T 图纸惯例，非像素分析）。

    用途：给下游"这条 token 属于哪个功能区"的先验，辅助技术要求/BOM 归位；
    与 split() 的像素分区互补（一个给坐标，一个给语义）。
    可在 P3 用实测数据校准这些比例。
    """
    W, H = width, height
    return [
        {"name": "bom", "bbox": [0, 0, W, int(H * 0.25)], "note": "明细栏/BOM（常在顶部）"},
        {"name": "main", "bbox": [0, int(H * 0.25), int(W * 0.72), int(H * 0.78)],
         "note": "主视图区（尺寸标注密集）"},
        {"name": "title_block", "bbox": [int(W * 0.72), int(H * 0.55), W, H],
         "note": "标题栏（右下角）"},
        {"name": "tech_req", "bbox": [0, int(H * 0.78), int(W * 0.72), H],
         "note": "技术要求（底部左侧，成段文字）"},
        {"name": "notes_right", "bbox": [int(W * 0.72), int(H * 0.25), W, int(H * 0.55)],
         "note": "右上说明/变更栏"},
    ]


def zone_of(bbox, zones):
    """返回 bbox 中心点落在哪个语义区（找不到返回 None）。"""
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    for z in zones:
        x0, y0, x1, y1 = z["bbox"]
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            return z["name"]
    return None


def crop(image_path, bbox, out_path, pad=8):
    """按 bbox 裁图（pad 留白，避免切掉字边）。返回裁剪后尺寸。"""
    from PIL import Image
    im = Image.open(image_path)
    x0, y0, x1, y1 = bbox
    box = (max(0, int(x0) - pad), max(0, int(y0) - pad),
           min(im.width, int(x1) + pad), min(im.height, int(y1) + pad))
    im.crop(box).save(out_path)
    return out_path, (box[2] - box[0], box[3] - box[1])


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    min_ink = 0.005
    if "--min-ink" in sys.argv:
        min_ink = float(sys.argv[sys.argv.index("--min-ink") + 1])
    regions = split(args[0], min_ink=min_ink)
    print("[layout] %d 个分区" % len(regions))
    for r in regions[:12]:
        print("   %s %-5s bbox=%s ink=%.3f" % (r["id"], r["kind"], r["bbox"], r["ink_ratio"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
