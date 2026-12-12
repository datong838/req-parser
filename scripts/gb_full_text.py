# -*- coding: utf-8 -*-
"""23 份国标 → 全文可读文本（有文本层直解，无文本层 OCR）。

判定口径（实测，不靠档案里的旧结论）：
  sum(len(page.get_text())) == 0  → 无文本层，必须 OCR
  否则                            → 文本层直解，**不要 OCR**（OCR 只会引入错字）

踩过的坑：
  - 1800.1 有 31744 字文本层，但数字被拆成「0.」+「3」多个 token（提取时单独处理）
  - 1182 是 132 页整页扫描图，300dpi 整页 OCR 即可（要的是文字，不是符号形状）
  - 4458.4 曾被判「假文本层」→ 实际有 6220 字，是早期判断错；本文本以实测为准

输出：D:/work/projects/国标/解析文本/<标准名>.txt，每页以 ===== PAGE n ===== 分隔。
"""
import glob
import json
import os
import sys

import numpy as np
import pymupdf

STD_DIR = r"D:/work/projects/国标"
OUT_DIR = os.path.join(STD_DIR, "解析文本")
INDEX = os.path.join(OUT_DIR, "_index.json")


def has_text(doc):
    return sum(len(doc[i].get_text()) for i in range(doc.page_count))


def ocr_pages(pdf_path, pages_idx, dpi=200, lang="ch"):
    """对指定页做 OCR，返回 {page_no: text}。

    模型选择（实测）：
      PP-OCRv6_medium @300dpi  63 秒/页 → 240 页要 4 小时，不可用
      PP-OCRv5_mobile @200dpi  11.7 秒/页 → 240 页约 47 分钟，质量够（文字全对）
    """
    from paddleocr import PaddleOCR
    import cv2
    ocr = PaddleOCR(use_doc_orientation_classify=False, use_doc_unwarping=False,
                    use_textline_orientation=False, lang=lang, enable_mkldnn=False,
                    text_detection_model_name="PP-OCRv5_mobile_det",
                    text_recognition_model_name="PP-OCRv5_mobile_rec")
    doc = pymupdf.open(pdf_path)
    out = {}
    for pi in pages_idx:
        pix = doc[pi].get_pixmap(dpi=dpi)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        if pix.n >= 3:
            img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        # 直接传 ndarray：cv2.imwrite 在 Windows 上不支持中文路径（实测 FileNotFoundError）
        # 空白页跳过：墨迹占比 <0.5%（4459.7 曾因空白页白跑）
        ink = float((img < 200).mean())
        if ink < 0.005:
            out[pi + 1] = ""
            print("    p%d  空白页跳过" % (pi + 1), flush=True)
            continue
        res = ocr.predict(img)
        lines = []
        for r in res:
            lines.extend(r["rec_texts"])
        out[pi + 1] = "\n".join(lines)
        print("    p%d  %d 行" % (pi + 1, len(lines)), flush=True)
    return out


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else None
    os.makedirs(OUT_DIR, exist_ok=True)
    pdfs = sorted(glob.glob(os.path.join(STD_DIR, "*.pdf")))
    index = {}
    if os.path.exists(INDEX):
        index = json.load(open(INDEX, encoding="utf-8"))

    for p in pdfs:
        base = os.path.basename(p)[:-4]
        if only and only not in base:
            continue
        doc = pymupdf.open(p)
        n = doc.page_count
        tlen = has_text(doc)
        rec = {"pdf": os.path.basename(p), "pages": n, "text_layer_chars": tlen,
               "method": "text_layer" if tlen else "ocr", "file": base + ".txt"}
        out_path = os.path.join(OUT_DIR, base + ".txt")

        if tlen:
            parts = []
            for i in range(n):
                parts.append("===== PAGE %d =====" % (i + 1))
                parts.append(doc[i].get_text().strip())
            open(out_path, "w", encoding="utf-8").write("\n".join(parts))
            print("[text] %-58s %3d页 %6d字" % (base[:58], n, tlen))
        else:
            if os.path.exists(out_path) and not only:
                print("[skip] %-58s 已有 OCR 文本" % base[:58])
                rec["from_cache"] = True
            else:
                print("[ocr ] %-58s %3d页 开始" % (base[:58], n), flush=True)
                texts = ocr_pages(p, range(n))
                parts = []
                for i in range(n):
                    parts.append("===== PAGE %d =====" % (i + 1))
                    parts.append(texts.get(i + 1, ""))
                open(out_path, "w", encoding="utf-8").write("\n".join(parts))
                print("[ocr ] %-58s 完成" % base[:58])
        index[base] = rec
        json.dump(index, open(INDEX, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    n_ok = sum(1 for v in index.values() if os.path.exists(os.path.join(OUT_DIR, v["file"])))
    print("\n合计 %d / %d 份有全文" % (n_ok, len(pdfs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
