# -*- coding: utf-8 -*-
"""smoke_paddleocr.py — PaddleOCR 环境冒烟（Windows 本机，2026-11-25 首跑通过）。

用途：验证 paddlepaddle+paddleocr 安装健康，并顺带输出一张真实图纸的识别预览。

已踩坑（勿重蹈）：
  1. paddle 3.3.1 CPU 默认走 oneDNN，predict 报
     `ConvertPirAttribute2RuntimeAttribute not support [pir::ArrayAttribute...]`
     → 必须 enable_mkldnn=False（走原生 CPU kernel）。
  2. paddleocr 3.7.0 自动选 PP-OCRv6（不是 v5），模型缓存在 ~/.paddlex/official_models/。
  3. 首次运行自动下载模型（~百 MB 级），离线环境需先在有网机器预热。

用法：
  python scripts/smoke_paddleocr.py <图片路径> [--limit 15]
默认图：测试需求 PDF 第 1 页 300dpi 渲染件（不存在则现场渲染）。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_PDF = r"D:\work\projects\工程实例\测试例子\需求\36111A00937-0101A.PDF"
DEFAULT_PNG = os.path.join(ROOT, "tests", "artifacts", "t4_p1_300dpi.png")


def ensure_image(path=None):
    p = path or DEFAULT_PNG
    if path and os.path.exists(path):
        return path
    if not os.path.exists(DEFAULT_PNG):
        import pymupdf
        doc = pymupdf.open(DEFAULT_PDF)
        pix = doc[0].get_pixmap(dpi=300)
        os.makedirs(os.path.dirname(DEFAULT_PNG), exist_ok=True)
        pix.save(DEFAULT_PNG)
        print("[render] %s -> %s (%dx%d)" % (DEFAULT_PDF, DEFAULT_PNG, pix.width, pix.height))
    return DEFAULT_PNG


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    limit = 15
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    img = ensure_image(args[0] if args else None)

    from paddleocr import PaddleOCR
    ocr = PaddleOCR(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        lang="en",
        enable_mkldnn=False,  # 关键：绕过 paddle 3.3.1 oneDNN bug
    )
    res = ocr.predict(img)
    texts = []
    for r in res:
        for t, s in zip(r["rec_texts"], r["rec_scores"]):
            texts.append((t, round(float(s), 3)))
    print("[ok] 识别条数:", len(texts))
    for t in texts[:limit]:
        print("   ", t)
    if not texts:
        print("[FAIL] 零识别——检查图片是否有效")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
