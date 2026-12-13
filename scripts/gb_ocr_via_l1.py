# -*- coding: utf-8 -*-
"""用 ocr_l1（PP-OCRv6）重跑 3 份必须 OCR 的标准 —— **已就位，按需启动**。

为什么现在不跑：
  现有 3 份的**文本本身是准的**（1182 的 14 个几何公差中文名 OCR 全对），
  不准的是**条款切分** —— 当年裸调 paddleocr 没有 bbox，只能靠行首正则猜条款边界。
  而切分问题已有 `符号清点_待确认/low条款核对/`（146 条带 S0~S4 标记）兜底。
  全量重跑 240 页 = 3.7 小时，只换"噪声少一点"，不值。

什么时候该跑：
  ① 要交付客户 / 出正式引用 → 需要 conf 作为可信度硬证据
  ② 要把 3 份 low 提升到 high（自动判定，不靠人工核）
  ③ 条款切分要自动化（bbox 能按栏位切，替代行首正则）

跑法：
  python scripts/gb_ocr_via_l1.py            # 全部 3 份
  python scripts/gb_ocr_via_l1.py 1182       # 只跑一份
  python scripts/gb_ocr_via_l1.py --dry      # 只估算耗时

与裸调的区别（这就是为什么值得等）：
  裸调 PaddleOCR → 只有 rec_texts（纯文本）
  ocr_l1.run()   → {text, conf, bbox, page, engine}，可进 crosscheck 三票制

断点续跑：每页落盘一个 json，重跑自动跳过已存在的页。
"""
import json
import os
import sys
import time

import pymupdf

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

STD_DIR = r"D:/work/projects/国标"
OUT = os.path.join(STD_DIR, "解析token")          # 带 bbox/conf 的 token 落盘目录
DPI = 200
TARGETS = {
    "1182": "GB_T 1182-2018 产品几何技术规范（GPS） 几何公差 形状、方向、位置和跳动公差标注.pdf",
    "131": "GB_T 131-2006 产品几何技术规范(GPS) 技术产品文件中表面结构的表示法.pdf",
    "15754": "GBT 15754-2025 产品几何技术规范 尺寸和公差标注 圆锥.pdf",
}


def page_path(key, page):
    return os.path.join(OUT, key, "p%03d.json" % page)


def main():
    args = [a for a in sys.argv[1:]]
    dry = "--dry" in args
    pick = [a for a in args if not a.startswith("--")]
    keys = pick or list(TARGETS)

    total_pages = 0
    for k in keys:
        pdf = os.path.join(STD_DIR, TARGETS[k])
        if not os.path.exists(pdf):
            print("[缺文件]", pdf)
            continue
        d = pymupdf.open(pdf)
        total_pages += d.page_count
        print("%-8s %3d 页  %s" % (k, d.page_count, os.path.basename(pdf)))

    print("\n合计 %d 页，PP-OCRv6 实测 ~56 秒/页 → 约 %.1f 小时" % (total_pages, total_pages * 56 / 3600))
    if dry:
        return 0

    from ocr_l1 import run
    os.makedirs(OUT, exist_ok=True)
    t_all = time.time()
    for k in keys:
        pdf = os.path.join(STD_DIR, TARGETS[k])
        d = pymupdf.open(pdf)
        os.makedirs(os.path.join(OUT, k), exist_ok=True)
        for i in range(d.page_count):
            p = page_path(k, i + 1)
            if os.path.exists(p):
                continue
            pix = d[i].get_pixmap(dpi=DPI)
            tmp = os.path.join(ROOT, "tmp", "_l1.png")
            os.makedirs(os.path.dirname(tmp), exist_ok=True)
            pix.save(tmp)
            t0 = time.time()
            toks = run(tmp, page=i + 1, lang="ch")
            # 墨迹太少的页大概率是空白页，记空但留痕
            json.dump({"page": i + 1, "tokens": toks, "sec": round(time.time() - t0, 1)},
                      open(p, "w", encoding="utf-8"), ensure_ascii=False)
            lo = sum(1 for t in toks if t["conf"] < 0.6)
            print("  %-6s p%03d  %3d tok  %4.1fs  低置信 %d" % (k, i + 1, len(toks), time.time() - t0, lo),
                  flush=True)
    print("\n完成，用时 %.1f 分钟 → %s" % ((time.time() - t_all) / 60, OUT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
