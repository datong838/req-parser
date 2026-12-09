# -*- coding: utf-8 -*-
"""bench_l1.py — L1（PaddleOCR/CPU）成本与提速实测。

要回答三个问题（F1 / A26）：
  1. 88s 里有多少是**装载**、多少是**推理**？（决定常驻有没有意义）
  2. 开 mkldnn 能不能救？（`OCR_MKLDNN=1` 现场对照）
  3. 多进程并行能压到多少？（CPU 32 逻辑核，此引擎不占显存，可并行）

用法：
  python scripts/bench_l1.py --images "out/layers_batch2/pages/*/*.png" --limit 3
  python scripts/bench_l1.py --modes serial,pool --workers 3
  OCR_MKLDNN=1 python scripts/bench_l1.py --modes serial

产物：out/bench_l1/<mode>.json
"""
import argparse
import glob
import json
import multiprocessing as mp
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

OUT = os.path.join(ROOT, "out", "bench_l1")


def _sha(tokens):
    """token 指纹：用来证明"提速没改结果"（能力不减弱的第一证据）。"""
    import hashlib
    blob = "\n".join("%s|%s" % (t.get("text", ""),
                                ",".join("%.1f" % v for v in (t.get("bbox") or [])))
                      for t in tokens)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _proc_stat():
    import psutil
    p = psutil.Process()
    return {"rss_mb": round(p.memory_info().rss / 1024 ** 2, 1),
            "cpu_pct": round(p.cpu_percent(interval=0.2), 1)}


def run_serial(images, mkldnn):
    """一个进程跑完：装载一次 + 逐页推理。"""
    import ocr_l1
    t_load0 = time.time()
    ocr_l1._engine("en")              # 显式装载，把装载时间单独量出来
    load_s = round(time.time() - t_load0, 1)
    idle = _proc_stat()               # 装载完、没推理时的常驻开销

    rows = []
    for p in images:
        t0 = time.time()
        toks = ocr_l1.run(p)
        rows.append({"image": os.path.basename(p), "tokens": len(toks),
                     "tokens_sha": _sha(toks), "sec": round(time.time() - t0, 1)})
    return {"mode": "serial", "mkldnn": mkldnn, "load_s": load_s,
            "idle": idle, "pages": rows,
            "total_wall": round(sum(r["sec"] for r in rows), 1),
            "per_page_mean": round(sum(r["sec"] for r in rows) / max(1, len(rows)), 1)}


_W = None


def _init_worker(mkldnn):
    import ocr_l1
    global _W
    _W = ocr_l1._engine("en")
    return _W


def _do_one(path):
    import ocr_l1
    t0 = time.time()
    toks = ocr_l1.run(path)
    return {"image": os.path.basename(path), "tokens": len(toks),
            "tokens_sha": _sha(toks), "sec": round(time.time() - t0, 1)}


def run_pool(images, workers, mkldnn):
    """多进程并行：每进程各自装载一次模型，然后分页跑。

    为什么可以并行：此引擎纯 CPU、占显存 0，不参与 GPU 串行租约。
    """
    ctx = mp.get_context("spawn")
    t0 = time.time()
    with ctx.Pool(processes=workers, initializer=_init_worker, initargs=(mkldnn,)) as pool:
        rows = pool.map(_do_one, images)
    return {"mode": "pool", "workers": workers, "mkldnn": mkldnn,
            "pages": rows, "total_wall": round(time.time() - t0, 1),
            "per_page_mean": round(sum(r["sec"] for r in rows) / max(1, len(rows)), 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", default=os.path.join(ROOT, "out", "layers_batch2", "pages", "*", "*.png"))
    ap.add_argument("--limit", type=int, default=3)
    ap.add_argument("--modes", default="serial")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()

    images = sorted(glob.glob(a.images))
    if not images:
        print("没有样本：%s" % a.images, file=sys.stderr)
        return 2
    images = images[:a.limit]
    mkldnn = os.environ.get("OCR_MKLDNN", "0") == "1"
    os.makedirs(OUT, exist_ok=True)

    print("样本 %d 页 | mkldnn=%s | 逻辑核 %d" % (len(images), mkldnn, os.cpu_count()))
    for mode in [m.strip() for m in a.modes.split(",") if m.strip()]:
        if mode == "serial":
            r = run_serial(images, mkldnn)
        elif mode == "pool":
            r = run_pool(images, a.workers, mkldnn)
        else:
            continue
        tag = "%s%s%s" % (mode, ("_w%d" % a.workers) if mode == "pool" else "",
                          "_mkldnn" if mkldnn else "")
        with open(os.path.join(OUT, tag + ".json"), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
        pages = " ".join("%ss" % p["sec"] for p in r["pages"])
        print("[%s] 装载 %ss | 单页均值 %ss | 总墙钟 %ss | 每页 %s"
              % (tag, r.get("load_s", "-"), r["per_page_mean"], r["total_wall"], pages))
    return 0


if __name__ == "__main__":
    sys.exit(main())
