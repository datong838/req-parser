# -*- coding: utf-8 -*-
"""l0_textlayer.py — 文本层质量探测 + 四类判定（L0 判据的**唯一实现**）。

为什么要有它
------------
旧判据 `text_chars / drawings < 0.72` 已被实测推翻：工程图矢量对象动辄 2000~28000
个，文本量永远追不上，21/21 真实样本全判 RENDER —— **有真实文本层的图也被送进 OCR**，
100 倍算力买更差结果。

新判据（v2 §十五 §5）四类：
  TEXT_RICH     标题栏区有足量文本 且 无图像块  → 文本直读，零 OCR
  TEXT_PARTIAL  有文本层但覆盖不全（图像块/标题栏不足）→ 文本直读 + 渲染补缺口
  PSEUDO        文本层存在但不可读（可读率/乱码）→ 文本层**不可信**，全靠渲染
  RENDER_ONLY   无文本层（扫描件/文字转曲线）→ 只能渲染

核心纪律：**判死只用直接证据**（可读率 / 乱码比例）。
间接信号（字体未嵌入 / 隐藏 / 白色 / 极小字号）**只标注、不降级** ——
未嵌入字体在真实 PDF 里极常见（引用系统字体），拿它判死会误杀好样本。

分层归属：本模块在 `src/`（生产链），`scripts/probe_l0_textlayer.py` 是调研工具，
反过来 import 这里，**不许各写一份**。
"""
import os

# 右下区（工程图标题栏惯例位置）判定窗；标题栏有文本 = 文本层没被整体转曲线
RB_X_MIN = 0.68
RB_Y_MIN = 0.60
RB_MIN = 50          # 标题栏区最少字符数（实测 16/18 贴着线，上调到 50）

# 判死阈值（直接证据）
READ_RATIO_MIN = 0.98
BAD_RATIO_MAX = 0.01

# 图像视为「图标」的页面积上限（%）。实测两簇：0.1/0.1/0.2/0.2 vs 4.3，
# 取几何中点 ~0.93 上取整到 1.0。n=6 小样本，留出集标定（DEBT D-011）。
IMG_ICON_PCT = 1.0


def _readable_ok(cp):
    """码点是否可读。PUA / 替换符 / 控制符判不可读。"""
    if cp == 0xFFFD:
        return False
    if 0xE000 <= cp <= 0xF8FF:      # BMP 私用区
        return False
    if 0xF0000 <= cp <= 0x10FFFF:   # 补充私用区
        return False
    if cp < 32 and cp not in (9, 10, 13):
        return False
    return True


def _is_white(color):
    """pymupdf color 为 None / int / tuple。白色或近白视为隐藏。"""
    if color is None:
        return False
    if isinstance(color, (int, float)):
        return float(color) >= 0.95
    try:
        vals = [float(c) for c in color]
    except Exception:
        return False
    return bool(vals) and all(v >= 0.95 for v in vals)


def _img_area_pct(page):
    """图像区占页面积百分比（0~100）。

    用**面积**而非**张数**：`36111A00939` 有 1 张图但只占 0.1%（logo），
    按 `imgs == 0` 一刀切会把它误判成 TEXT_PARTIAL，白跑一次全页 OCR。
    """
    try:
        import pymupdf
        W, H = page.rect.width, page.rect.height
        if W <= 0 or H <= 0:
            return 0.0
        tot = 0.0
        for it in page.get_image_info():
            bb = it.get("bbox")
            if not bb:
                continue
            r = pymupdf.Rect(bb) & page.rect
            if not r.is_empty:
                tot += r.width * r.height
        return round(100.0 * tot / (W * H), 3)
    except Exception:
        return 0.0


def _safe_drawings(page):
    try:
        return len(page.get_drawings())
    except Exception:
        return -1


def probe_page(page, tiny_pt=2.0, with_drawings=True):
    """单页指标。坐标系用 `get_texttrace() + page.rotation_matrix`
    （`get_text('dict')` / `search_for()` 对 rotation=90 返回未旋转坐标，是错的）。

    `with_drawings=False` 时 `drawings` 为 -1（未测）：**判据不需要它**，
    而 `get_drawings()` 实测 68.9ms/页（21 件 27 页共 1861ms），比渲染
    31.5ms/页还贵 2.2 倍。只在 L3 两级指纹里才值得算。
    """
    import pymupdf
    spans = page.get_texttrace()
    rm = page.rotation_matrix
    W, H = page.rect.width, page.rect.height
    n_chars = n_read = n_fffd = n_pua = n_white = n_tiny = n_rb = 0
    modes = {}
    sizes = []
    for sp in spans:
        m = int(sp.get("type", 0))
        chars = sp.get("chars") or []
        modes[m] = modes.get(m, 0) + len(chars)
        size = float(sp.get("size", 0) or 0)
        sizes.append(size)
        white = _is_white(sp.get("color"))
        for ch in chars:
            cp = ch[0]
            if cp in (9, 10, 13, 32):
                continue
            n_chars += 1
            if _readable_ok(cp):
                n_read += 1
            elif cp == 0xFFFD:
                n_fffd += 1
            else:
                n_pua += 1
            if white:
                n_white += 1
            if size and size < tiny_pt:
                n_tiny += 1
            bb = ch[3]
            if bb:
                r = pymupdf.Rect(bb) * rm
                if r.x0 > W * RB_X_MIN and r.y0 > H * RB_Y_MIN:
                    n_rb += 1

    fonts = page.get_fonts(full=True) or []
    # get_fonts 元组: (xref, ext, type, basefont, ...)  ext=="n/a" 表示未嵌入
    n_emb = sum(1 for f in fonts if len(f) > 1 and str(f[1]).lower() != "n/a")
    plain = (page.get_text() or "").strip()   # 兜底交叉核对 + 旧字段 text_chars 口径

    return {
        "page": page.number + 1,
        "chars": n_chars,
        "rb": n_rb,
        "rotation": page.rotation,
        "plain_len": len(plain),
        "read_ratio": round(n_read / n_chars, 4) if n_chars else 0.0,
        "fffd": n_fffd,
        "pua": n_pua,
        "mode": {str(k): v for k, v in sorted(modes.items())},
        "invisible": modes.get(3, 0),
        "white": n_white,
        "tiny": n_tiny,
        "size_min": round(min(sizes), 2) if sizes else 0,
        "size_med": round(sorted(sizes)[len(sizes) // 2], 2) if sizes else 0,
        "fonts": len(fonts),
        "fonts_emb": n_emb,
        "imgs": len(page.get_images(full=True) or []),
        "img_area_pct": _img_area_pct(page),
        "drawings": _safe_drawings(page) if with_drawings else -1,
        "rect": [round(page.rect.width, 1), round(page.rect.height, 1)],
    }


def classify(agg):
    """四类判定。返回 (类别, 原因)。agg 为单页或多页汇总。

    **判死只用直接证据**（可读率 / 乱码比例）。间接信号只标注、不降级：
    - `font_unembedded`：字体未嵌入。真实 PDF 极常见（系统字体），文本照样可读——
      合成样本实测 `hidden_tr3` / `white` 两个好样本因 `fonts_emb=0` 被判 PSEUDO，
      这是**误杀**。已从判死条件降为标注。
    - `hidden_invisible/white/tiny`：隐藏形态，§〇C #3 明令不得当损坏。
    """
    chars = agg["chars"]
    if not chars:
        return "RENDER_ONLY", "无文本层"

    flags = []
    if agg["fonts"] and agg["fonts_emb"] < agg["fonts"] * 0.8:
        flags.append("font_unembedded")
    if agg["invisible"] / chars > 0.5:
        flags.append("hidden_invisible")
    if agg["white"] / chars > 0.5:
        flags.append("hidden_white")
    if agg["tiny"] / chars > 0.5:
        flags.append("hidden_tiny")
    tag = (" [" + ",".join(flags) + "]") if flags else ""

    # —— 判死：只有直接证据 ——
    rr = agg["read_ratio"]
    bad = agg["pua"] + agg["fffd"]
    if rr < READ_RATIO_MIN:
        return "PSEUDO", "可读率 %.3f < %.2f%s" % (rr, READ_RATIO_MIN, tag)
    if bad / chars > BAD_RATIO_MAX:
        return "PSEUDO", "乱码比例 %.3f > %.2f%s" % (bad / chars, BAD_RATIO_MAX, tag)

    # 结构自证：标题栏区有足量文本 → 标题栏**未**转曲线。
    # 口径（两个否定结论换来的）：
    # ① 只证明「标题栏是文本」，**不证明文本层完整**。反例 36111A00939：
    #    rb=62 达标、NOTE/公差表都在文本层，但尺寸标注值一个都不在。
    # ② `imgs == 0` 保留硬条件：曾想改「图像面积 < 1% 视为图标」以救回 36111A00939，
    #    实测证伪 —— 它判 TEXT_RICH 就是错的（尺寸全在曲线里）。
    img_pct = agg.get("img_area_pct", 0.0)
    if agg["rb"] >= RB_MIN and agg["imgs"] == 0:
        return "TEXT_RICH", "标题栏区 %d 字符%s" % (agg["rb"], tag)
    why = "标题栏区 %d，图像 %d 张/占 %.2f%%" % (agg["rb"], agg["imgs"], img_pct)
    return "TEXT_PARTIAL", why + tag


# 落到哪个 route：只有 TEXT_RICH 能纯文本直读；其余三类都要渲染。
# TEXT_PARTIAL 也是渲染（文本层覆盖不全），但它**可以复用文本层**补缺口。
ROUTE_OF = {
    "TEXT_RICH": "L0_TEXT",
    "TEXT_PARTIAL": "L0_RENDER",
    "PSEUDO": "L0_RENDER",
    "RENDER_ONLY": "L0_RENDER",
}


# 结论 → 原因码。**只对异常/降级结论给码**：TEXT_RICH / TEXT_PARTIAL / RENDER_ONLY
# 是正常分流路径，不该背原因码（原因码是审计凭据，不是"我做了什么"的日志）。
# 码必须已登记进 `schema/reason_codes.json`，未登记会让 reason_codes.get() 抛 KeyError
# —— fail-closed，不许在这里自造词。
REASON_OF = {
    "PSEUDO": "A008_TEXT_LAYER_PSEUDO",
}


def probe_doc(path, with_drawings=False):
    """整份 PDF 的 per-page 指标（含**页级四类**）+ 件级汇总 + 原因码。

    返回：
      pages    [{...指标, "cls", "cls_why"}, ...]   ← 页级结论（D1 改造点 #3）
      agg      件级汇总指标
      cls/why  件级四类结论
      route    旧枚举映射（下游兼容，见 ROUTE_OF）
      reasons  原因码列表；primary 唯一主码
      error    打不开/加密/零页时给出，**由调用方决定**是否 fail-closed 到 L0_UNKNOWN
               —— 本函数不吞掉"文件根本打不开"这个事实，否则损坏文件会被静默
               当成"无文本层"去渲染，掩盖问题。

    `with_drawings=False`（默认）：不算 `get_drawings()`，省 68.9ms/页。
    判据不需要它；`drawings` 返回 -1 表示未测。
    """
    out = {"pages": [], "agg": {}, "cls": "RENDER_ONLY", "why": "",
           "route": "L0_RENDER", "reasons": [], "primary": None}

    def _bad(err, code, why):
        out.update({"error": err, "reasons": [code], "primary": code, "why": why})
        return out

    try:
        import pymupdf
        doc = pymupdf.open(path)
    except Exception as e:                      # noqa: BLE001
        return _bad("%s: %s" % (type(e).__name__, e),
                    "A001_FILE_UNREADABLE", "文件无法打开")

    try:
        if doc.needs_pass:
            return _bad("encrypted", "A002_FILE_ENCRYPTED", "文件加密需口令")
        n = len(doc)
        if n == 0:
            return _bad("zero page", "A003_FILE_ZERO_PAGE", "零页文件")
        out["pages"] = [probe_page(p, with_drawings=with_drawings) for p in doc]
        out["n_pages"] = n
    except Exception as e:                      # noqa: BLE001
        return _bad("%s: %s" % (type(e).__name__, e),
                    "A001_FILE_UNREADABLE", "读取失败")
    finally:
        doc.close()

    pages = out["pages"]
    if not pages:
        return _bad("no page", "A003_FILE_ZERO_PAGE", "无法取到页")

    # 页级结论（件级是它的汇总，不是唯一结论）
    for p in pages:
        pc, pw = classify(p)
        p["cls"] = pc
        p["cls_why"] = pw

    tot = sum(x["chars"] for x in pages)
    agg = {
        "pages": len(pages),
        "chars": tot,
        "rb": sum(x["rb"] for x in pages),
        # 加权可读率：按字符数加权，避免小页权重过大
        "read_ratio": round(sum(x["chars"] * x["read_ratio"] for x in pages) / max(tot, 1), 4),
        "fffd": sum(x["fffd"] for x in pages),
        "pua": sum(x["pua"] for x in pages),
        "invisible": sum(x["invisible"] for x in pages),
        "white": sum(x["white"] for x in pages),
        "tiny": sum(x["tiny"] for x in pages),
        "fonts": sum(x["fonts"] for x in pages),
        "fonts_emb": sum(x["fonts_emb"] for x in pages),
        "imgs": sum(x["imgs"] for x in pages),
        "img_area_pct": round(sum(x.get("img_area_pct", 0.0) for x in pages), 3),
        # 旧字段口径（与 l0_router 历史 meta 一致，测试与下游都在用）
        "text_chars": sum(x["plain_len"] for x in pages),
        "size_min": min([x["size_min"] for x in pages] or [0]),
        # 未测时 -1，**不要**把 -1 当 0 参与任何比值
        "drawings": (-1 if not with_drawings
                     else sum(max(x["drawings"], 0) for x in pages)),
    }
    cls, why = classify(agg)
    code = REASON_OF.get(cls)
    out.update({
        "agg": agg, "cls": cls, "why": why, "route": ROUTE_OF[cls],
        "reasons": [code] if code else [],
        "primary": code,
        # 页级分布：件级结论掩盖不了"某些页无文本"这个事实
        "page_cls": {c: sum(1 for p in pages if p["cls"] == c)
                     for c in ("TEXT_RICH", "TEXT_PARTIAL", "PSEUDO", "RENDER_ONLY")},
    })
    return out
