# -*- coding: utf-8 -*-
"""ocr_l1.py — M3 · L1 打底 OCR（P2，PaddleOCR / PP-OCRv6）。

角色（三引擎矩阵第一票）：
- 唯一提供**逐 token 置信度**的引擎 → 三票互证里的分数证据来自这里
- 抓全散布标注（Mac 实测：L2 VLM 会漏散布标注，L1 不会）

关键坑（已实测，勿重蹈）：
  paddle 3.3.1 CPU 默认走 oneDNN，predict 报
  `ConvertPirAttribute2RuntimeAttribute not support [pir::ArrayAttribute...]`
  → 必须 enable_mkldnn=False。
  paddleocr 3.7.0 自动选 PP-OCRv6（非 v5），模型缓存 ~/.paddlex/official_models/。

输出契约（三引擎统一格式）：
  {"text","conf","bbox":[x0,y0,x1,y1],"page","engine":"paddle_l1"}
  坐标：渲染图的像素坐标（左上原点），与 pdf_channel.render_pages 一致。

用法：
  from ocr_l1 import run
  tokens = run("page.png", page=1)
"""
import os
import sys


def _norm_box(b):
    """PaddleOCR 的 rec_boxes 可能是 [x0,y0,x1,y1] 或 4 点列表 → 统一成 x0y0x1y1。"""
    try:
        vals = [float(v) for v in b]
    except Exception:
        return [0.0, 0.0, 0.0, 0.0]
    if len(vals) == 4:
        return [round(v, 2) for v in vals]
    if len(vals) >= 8:  # 4 个点 (x,y)*4
        xs = vals[0::2]
        ys = vals[1::2]
        return [round(min(xs), 2), round(min(ys), 2),
                round(max(xs), 2), round(max(ys), 2)]
    return [0.0, 0.0, 0.0, 0.0]


_OCR = None


def _engine(lang="en"):
    """惰性初始化（模型加载 ~2s，一次任务复用一次即可）。"""
    global _OCR
    if _OCR is None:
        from paddleocr import PaddleOCR
        # enable_mkldnn 默认关：绕 paddle 3.3.1 oneDNN bug。
        # 但关掉等于放弃 CPU 向量化（实测代价见 docs 各层验收 §5 F1）。
        # 用 OCR_MKLDNN=1 可现场复测该 bug 是否已修 —— 不改代码即可对照。
        _mkldnn = os.environ.get("OCR_MKLDNN", "0") == "1"
        # 多进程并行时**必须**限每进程线程数，否则 4 个 Paddle 各抢 32 核 =
        # 超订，单页延迟反而从 115s 涨到 185s（2026-12-02 实测）。
        _thr = os.environ.get("OCR_THREADS")
        if _thr:
            try:
                import paddle
                paddle.set_num_threads(int(_thr))
            except Exception:          # noqa: BLE001 —— 限线程失败不该拦识别
                pass
        _OCR = PaddleOCR(
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            lang=lang,
            enable_mkldnn=_mkldnn,
        )
    return _OCR


def run(image_path, page=1, lang="en", min_conf=0.0):
    """识别一张图，返回统一 token 列表。min_conf 过滤低置信（默认不过滤，交给三票制）。"""
    ocr = _engine(lang)
    results = ocr.predict(image_path)
    tokens = []
    for r in results:
        texts = r.get("rec_texts") or []
        scores = r.get("rec_scores") or []
        boxes = r.get("rec_boxes")
        if boxes is None:
            boxes = r.get("rec_polys") or []
        for i, text in enumerate(texts):
            conf = float(scores[i]) if i < len(scores) else 0.0
            if conf < min_conf:
                continue
            bbox = _norm_box(boxes[i]) if i < len(boxes) else [0.0, 0.0, 0.0, 0.0]
            tokens.append({
                "text": (text or "").strip(),
                "conf": round(conf, 4),
                "bbox": bbox,
                "page": page,
                "engine": "paddle_l1",
            })
    return tokens


def run_regions(items):
    """分区批量识别：模型只加载一次，坐标映射回全页。

    items: [{"image": 裁剪图路径, "page":1, "offset":[ox,oy], "scale":S}]
    返回全页坐标系下的 token（bbox 已反算）。**这是 M3b 分块放大的落地实现**：
    密集标注区单独放大后 OCR，召回显著回升（整图直接认会漏）。
    """
    ocr = _engine(items[0].get("lang", "en") if items else "en")
    out = []
    for it in items:
        results = ocr.predict(it["image"])
        ox, oy = it.get("offset", [0, 0])
        sc = it.get("scale", 1.0) or 1.0
        for r in results:
            texts = r.get("rec_texts") or []
            scores = r.get("rec_scores") or []
            boxes = r.get("rec_boxes")
            if boxes is None:
                boxes = r.get("rec_polys") or []
            for i, text in enumerate(texts):
                conf = float(scores[i]) if i < len(scores) else 0.0
                b = _norm_box(boxes[i]) if i < len(boxes) else [0.0, 0.0, 0.0, 0.0]
                # 裁剪图坐标 → 全页坐标
                mapped = [round(b[0] / sc + ox, 2), round(b[1] / sc + oy, 2),
                          round(b[2] / sc + ox, 2), round(b[3] / sc + oy, 2)]
                out.append({
                    "text": (text or "").strip(),
                    "conf": round(conf, 4),
                    "bbox": mapped,
                    "page": it.get("page", 1),
                    "engine": "paddle_l1",
                    "region": it.get("id"),
                })
    return out


def stats(tokens):
    """快速统计：条数、平均置信、低置信(<0.9)条数。三票互证的输入体检。"""
    n = len(tokens)
    if n == 0:
        return {"n": 0, "mean_conf": 0.0, "low_conf": 0}
    confs = [t["conf"] for t in tokens]
    return {"n": n,
            "mean_conf": round(sum(confs) / n, 4),
            "low_conf": sum(1 for c in confs if c < 0.9)}


def main():
    """CLI：默认人读；--json 供管线条子进程调用（G7：主进程不加载模型 runtime）。"""
    import json
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    page = 1
    if "--page" in sys.argv:
        page = int(sys.argv[sys.argv.index("--page") + 1])
    if "--regions" in sys.argv:
        import json as _json
        rp = sys.argv[sys.argv.index("--regions") + 1]
        items = _json.load(open(rp, encoding="utf-8"))
        tokens = run_regions(items)
        if "--json" in sys.argv:
            print(_json.dumps({"tokens": tokens, "stats": stats(tokens)}, ensure_ascii=False))
        return 0

    tokens = run(args[0], page=page)
    if "--json" in sys.argv:
        print(json.dumps({"tokens": tokens, "stats": stats(tokens)}, ensure_ascii=False))
        return 0
    s = stats(tokens)
    print("[L1] %d 条, 平均置信 %.3f, 低置信 %d" % (s["n"], s["mean_conf"], s["low_conf"]))
    for t in tokens[:10]:
        print("   %-18r conf=%.3f bbox=%s" % (t["text"][:16], t["conf"], t["bbox"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
