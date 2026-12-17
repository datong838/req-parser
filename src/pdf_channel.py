# -*- coding: utf-8 -*-
"""pdf_channel.py — M2 · PDF 矢量直读与渲染（P1）。

两条路，由 l0_router 的分流结果决定：
  L0_TEXT   → extract_text_tokens()：PDF 自带文本层时，直接读字符+坐标（零误读，毫秒级）
  L0_RENDER → render_pages()：文字转曲线/扫描件，渲染 300dpi PNG 交给 L1/L2/L3

设计要点：
- 渲染 dpi 默认 300：A3 图纸 ≈ 2480×3508，配合 VLM 整图推理与分块放大（Mac 侧口径）
- token 归一：所有输出统一为 {text, bbox[x0,y0,x1,y1], page, source}
- 坐标系：pymupdf 原生坐标（左上原点，y 向下）。下游三票互证按同一坐标系对齐即可。
- 不依赖任何模型 → 纯 CPU、秒级、可离线；这是 P1 的验收对象。

用法：
  python src/pdf_channel.py <pdf> [--dpi 300] [--outdir tests/artifacts]
"""
import json
import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT_TMP = os.path.join(ROOT_DIR, "tmp")


def open_pdf(path):
    """返回 (doc, meta)。doc 需调用方 close 或用 with。"""
    import pymupdf
    doc = pymupdf.open(path)
    meta = {"file": os.path.abspath(path), "pages": len(doc),
            "encrypted": bool(doc.needs_pass)}
    if doc.metadata:
        meta["title"] = doc.metadata.get("title") or ""
        meta["producer"] = doc.metadata.get("producer") or ""
    return doc, meta


def render_pages(path, dpi=300, outdir=None, pages=None, prefix=None):
    """渲染指定页为 PNG。返回 [{page, png, width, height, dpi}]。

    pages: **1-based 页码列表**（None=全部）。注意 pymupdf 是 0-based 索引，内部转换。
    outdir=None 用系统临时目录。
    """
    import pymupdf
    path = os.path.abspath(path)
    outdir = outdir or os.path.join(os.path.dirname(path), "_render")
    os.makedirs(outdir, exist_ok=True)
    stem = prefix or os.path.splitext(os.path.basename(path))[0]
    doc = pymupdf.open(path)
    n = len(doc)
    if pages is None:
        idxs = list(range(n))
    else:
        idxs = []
        for pno in pages:
            if not (1 <= pno <= n):
                raise ValueError("页码越界: %s（共 %d 页）" % (pno, n))
            idxs.append(pno - 1)          # 1-based → 0-based
    out = []
    for i in idxs:
        page = doc[i]
        pix = page.get_pixmap(dpi=dpi)
        png = os.path.join(outdir, "%s_p%02d_%ddpi.png" % (stem, i + 1, dpi))
        pix.save(png)
        out.append({"page": i + 1, "png": png, "width": pix.width,
                    "height": pix.height, "dpi": dpi})
    doc.close()
    return out


def render_clip(path, page_no, rect_px, src_dpi=300, dpi=900, outdir=None):
    """只渲染页面的一小块（**局部超采样**）。返回 {"png","width","height","dpi","scale"}。

    为什么需要它：图纸里的小字（焊接符号三角内的 `1`/`20`、圆章弧排字）
    在 300dpi 下**与符号边线像素级粘连**，无论怎么放大/剥线都必然伤字——
    放大是插值（信息量不变），只有**重新采样**才有新信息。
    实测同一处 `20`：300dpi 读成 `30`(0.81)，600dpi `F`(0.94)，**900dpi `20`(0.995)**。

    rect_px 用 `src_dpi` 渲染图的像素坐标（与各引擎 token 同一空间）。
    实测坑：**`get_pixmap(clip=)` 用的是"显示坐标"（/Rotate 之后）**，不是未旋转 page 坐标。
    L97 p2 是 /Rotate 90，若按"page 坐标"去乘 rotation_matrix 的逆，rect 会退化成空矩形
    （pymupdf 报 `Invalid bandwriter header dimensions`）。直接用 `px × 72/src_dpi`
    即可，与 `render_pages`（整页渲染也是显示坐标）严格对齐——实测同区域像素差 0。
    """
    import pymupdf
    import os as _os
    doc = pymupdf.open(_os.path.abspath(path))
    try:
        page = doc[page_no - 1]
        k = 72.0 / src_dpi
        rect = pymupdf.Rect(*[float(v) * k for v in rect_px])
        pix = page.get_pixmap(dpi=dpi, clip=rect)
        outdir = outdir or _os.path.join(ROOT_TMP, "_clip")
        _os.makedirs(outdir, exist_ok=True)
        png = _os.path.join(outdir, "clip_p%d_%ddpi_%dx%d.png"
                            % (page_no, dpi, int(pix.width), int(pix.height)))
        pix.save(png)
        return {"png": png, "width": pix.width, "height": pix.height,
                "dpi": dpi, "scale": dpi / float(src_dpi)}
    finally:
        doc.close()


def extract_text_tokens(path, pages=None, min_chars=1):
    """从 PDF 文本层提取 token（逐字符块，带 bbox，**已换算到渲染图坐标系**）。

    返回 [{"text","bbox":[x0,y0,x1,y1],"page","source":"pdf_text"}]
    空白 token 丢弃；bbox 取 pymupdf 的 spans 粒度（比 word 稳，含旋转框）。

    2026-12-07 修（批次2 实测）：pymupdf 返回的是**未旋转**页坐标系，而渲染图
    是按 /Rotate 旋转后的显示坐标系。这批图纸页旋转 90/270，两者能差出整页——
    实测 `判定基准` 文本层给 [565,406,574,441]，同一处 L1/L2 读到 [1669,2355,1814,2390]，
    完全对不上（于是文本层既不能与 OCR 并簇、也无法当锚点）。
    这里统一乘 `page.rotation_matrix` 换到显示坐标系（与 render_pages 一致）。
    """
    import pymupdf
    doc = pymupdf.open(path)
    tokens = []
    idxs = range(len(doc)) if pages is None else pages
    for i in idxs:
        page = doc[i]
        rot = page.rotation or 0
        mat = page.rotation_matrix if rot else None
        d = page.get_text("dict")
        for block in d.get("blocks", []):
            if block.get("type") != 0:   # 0=文字块, 1=图片块
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = (span.get("text") or "").strip()
                    if len(text) < min_chars:
                        continue
                    raw = span.get("bbox", [0, 0, 0, 0])
                    if mat is not None:
                        r = pymupdf.Rect(raw) * mat      # 未旋转 → 显示坐标系
                        bb = [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)]
                    else:
                        bb = [round(float(v), 2) for v in raw]
                    tokens.append({
                        "text": text,
                        "bbox": bb,
                        "page": i + 1,
                        "source": "pdf_text",
                    })
    doc.close()
    return tokens


def read_text_layer(path, page, dpi=300):
    """① L0_TEXT 直读通道：PDF 文本层 → token（bbox 从 pt 换算到 page_px@dpi）。

    从 `scripts/chain.py` 收进通道自己的文件（2026-12-17 通道隔离优化）：
    以前这段 ① 直读逻辑住在 1818 行的编排脚本里，改编排容易误伤它；
    现在 ① 的干活代码归 `pdf_channel`，编排层只调本函数。
    行为不变：span 粒度合并成行（`310.2` 与 `±0.2` 不切开），坐标系用
    `coord.from_points`（唯一换算入口），引擎名 `pdf_text`。
    """
    import coord
    import text_blocks
    toks = extract_text_tokens(path, pages=[page - 1])
    out = []
    for t in toks:
        out.append({"text": t["text"], "bbox": coord.from_points(t["bbox"], dpi),
                    "page": page, "engine": "pdf_text"})
    return text_blocks.merge_text_lines(out)


def read_text_direct(path, page, dpi=300, t0=None):
    """① L0_TEXT 直读通道的读数出口：返回 {"reads","infos","tables","layouts"}（零 OCR）。

    编排层（`chain.run_text_direct`）在 route == L0_TEXT 时只调这里；
    与 `render_channel.read_page` 同形，编排层拿到的是同一口径的读数结果。
    文本层是确定性事实，不进三票（互证走 `crosscheck.direct`，由编排层决定）。
    `t0` 供编排层传入总起始时刻，infos.sec 口径与拆分前一致。
    """
    import time
    _t0 = time.time() if t0 is None else t0
    toks = read_text_layer(path, page, dpi)
    return {
        "reads": {"pdf_text": toks},
        "infos": {"pdf_text": {"n": len(toks), "src": "PDF 文本层",
                               "sec": round(time.time() - _t0, 1)}},
        "tables": [],
        "layouts": [],
    }


def pdf_info(path):
    """快速探测：页数、是否可读、每页文本字符量（供 l0_router 复用）。"""
    import pymupdf
    doc = pymupdf.open(path)
    info = {"pages": len(doc), "per_page": []}
    for i, page in enumerate(doc):
        text = (page.get_text() or "").strip()
        info["per_page"].append({
            "page": i + 1,
            "chars": len(text),
            "images": len(page.get_images(full=True)),
        })
    doc.close()
    return info


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    pdf = args[0]
    dpi = 300
    if "--dpi" in sys.argv:
        dpi = int(sys.argv[sys.argv.index("--dpi") + 1])
    outdir = None
    if "--outdir" in sys.argv:
        outdir = sys.argv[sys.argv.index("--outdir") + 1]

    info = pdf_info(pdf)
    print("[info] 页数=%d 每页字符=%s" % (info["pages"], [p["chars"] for p in info["per_page"]]))

    total_chars = sum(p["chars"] for p in info["per_page"])
    if total_chars > 0:
        tokens = extract_text_tokens(pdf)
        print("[text] 文本层 token 数=%d" % len(tokens))
        for t in tokens[:5]:
            print("   ", t["text"][:40], t["bbox"])
    else:
        print("[text] 无文本层 → 只渲染")

    rendered = render_pages(pdf, dpi=dpi, outdir=outdir)
    print("[render] %d 页 @%ddpi" % (len(rendered), dpi))
    for r in rendered[:3]:
        print("   p%d %dx%d → %s" % (r["page"], r["width"], r["height"], r["png"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
