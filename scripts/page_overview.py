# -*- coding: utf-8 -*-
"""page_overview.py — 整页总览：把一页上的解析细节全部标到整张图上。

为什么需要（2026-12-16 用户指出）
--------------------------------
资料包每条只有零散局部图（00_位置只框本条 / 01~04 局部特写），**没有一张整页图**
把一页解析出来的全部条目放在一起看：看不到“这一页到底解析了哪些、哪些挤在一起、
哪些在角落漏了”。本模块生成**每页一张整页总览**：

  - **绿色粗框 + ID**：本资料包 `01_已完成` 的逐条复核条目
  - **红色粗框 + ID**：本资料包 `02_有问题` 的逐条复核条目
  - **灰色细框（无 ID）**：同页契约里其余已解析条目（全量对照，防遮挡不加字）
  - 复核条目的框用展示框（显示层）口径：与 00~04 同一 bbox（含语义单元/整表/标注块回退）
  - 顶部留白条放图例/计数（不压图面，避免遮住左上角条目）

只做渲染：输入坐标（本包展示框 + 契约原 bbox）由调用方给，本模块不改任何读数/判定。
"""
import os

from PIL import Image, ImageDraw, ImageFont

DONE_COLOR = (27, 138, 58)       # 01_已完成
TODO_COLOR = (198, 40, 40)       # 02_有问题
OTHER_COLOR = (120, 128, 142)    # 同页其它已解析条目（灰细框）
LEGEND_FG = (24, 24, 24)
HINT_FG = (90, 96, 108)

_FONT_CACHE = {}


def _font(size, cjk=False, bold=True):
    key = (max(6, int(size)), bool(cjk), bool(bold))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    win = os.environ.get("WINDIR") or r"C:/Windows"
    if cjk:
        cands = [os.path.join(win, "Fonts", "msyhbd.ttc"),
                 os.path.join(win, "Fonts", "msyh.ttc")]
    else:
        cands = [os.path.join(win, "Fonts", "arialbd.ttf"),
                 os.path.join(win, "Fonts", "arial.ttf")]
    cands += [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    if not bold:
        cands = [c for c in cands if "bd" not in os.path.basename(c).lower()
                 and "bold" not in os.path.basename(c).lower()]
    f = None
    for p in cands:
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, max(6, int(size)))
                break
            except Exception:
                f = None
    if f is None:
        f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def _valid_bbox(b):
    """bbox 必须 4 个数且非退化/非 [0,0,0,0]。"""
    if not b or len(b) != 4:
        return False
    try:
        x0, y0, x1, y1 = [float(v) for v in b]
    except Exception:
        return False
    if x0 == 0 and y0 == 0 and x1 == 0 and y1 == 0:
        return False
    return x1 >= x0 and y1 >= y0 and (x1 - x0) + (y1 - y0) > 0


def _vis_box(b, sx, sy, W, H, min_px=4.0):
    """源图 bbox（300dpi px）→ 渲染图坐标；过小的框按中心外扩到可见。"""
    x0, y0, x1, y1 = [float(v) for v in b]
    x0, x1 = x0 * sx, x1 * sx
    y0, y1 = y0 * sy, y1 * sy
    if x1 - x0 < min_px:
        c = (x0 + x1) / 2.0
        x0, x1 = c - min_px / 2.0, c + min_px / 2.0
    if y1 - y0 < min_px:
        c = (y0 + y1) / 2.0
        y0, y1 = c - min_px / 2.0, c + min_px / 2.0
    x0 = min(max(0.0, x0), max(0.0, W - 1.0))
    y0 = min(max(0.0, y0), max(0.0, H - 1.0))
    x1 = min(max(0.0, x1), max(0.0, W - 1.0))
    y1 = min(max(0.0, y1), max(0.0, H - 1.0))
    return [x0, y0, x1, y1]


def _overlap(a, b):
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def _text_size(dr, text, font):
    try:
        bb = dr.textbbox((0, 0), text, font=font)
        return bb[2] - bb[0], bb[3] - bb[1], bb[0], bb[1]
    except Exception:
        try:
            w, h = dr.textsize(text, font=font)
        except Exception:
            w, h = len(text) * 6, 10
        return w, h, 0, 0


def _place_label(dr, box, text, font, color, placed, W, H, top=0, pad=2):
    """给框贴 ID 标签：框上方→框内左上→框下方→右侧，与已放标签避让。"""
    tw, th, ox, oy = _text_size(dr, text, font)
    w, h = tw + 2 * pad, th + 2 * pad
    x0, y0, x1, y1 = box

    def _clamp(cx, cy):
        cx = min(max(0.0, cx), max(0.0, W - w))
        cy = min(max(float(top), cy), max(float(top), H - h))
        return cx, cy

    cand = [(x0, y0 - h - 1), (x0 + 1, y0 + 1), (x0, y1 + 1), (x1 + 1, y0)]
    chosen = None
    for cx, cy in cand:
        cx, cy = _clamp(cx, cy)
        r = (cx, cy, cx + w, cy + h)
        if not any(_overlap(r, p) for p in placed):
            chosen = r
            break
    if chosen is None:
        cx, cy = _clamp(cand[0][0], cand[0][1])
        for k in range(1, 16):
            ny = min(max(float(top), cy - k * (h + 1)), max(float(top), H - h))
            r = (cx, ny, cx + w, ny + h)
            if not any(_overlap(r, p) for p in placed):
                chosen = r
                break
        if chosen is None:
            chosen = (cx, cy, cx + w, cy + h)
    placed.append(chosen)
    cx, cy = chosen[0], chosen[1]
    dr.rectangle(chosen, fill=(255, 255, 255), outline=color, width=1)
    dr.text((cx + pad - ox, cy + pad - oy), text, font=font, fill=(20, 20, 20))


def render_overview(src, page_no, items, reviewed, out_path,
                    page_size=(3507, 2480), dpi=170, title=None):
    """渲染一页整页总览。

    src       源 PDF 路径
    page_no   页码（1 起）
    items     该契约的全量条目 [{"id","page","bbox"}, ...]（按 page 过滤；无效 bbox 跳过）
    reviewed  本包复核条目 [{"id","grp","bbox","final"}, ...]；bbox 为展示框（显示层口径）
    out_path  输出 JPG 路径
    page_size 坐标空间页尺寸（300dpi px，与契约 bbox 同口径）
    dpi       渲染分辨率（默认 170，整页 A3 约 2338px 宽，ID 可读）
    title     可选标题（默认取页）
    返回 True/False（渲染失败不抛给调用方）。
    """
    try:
        import pymupdf
        doc = pymupdf.open(src)
        if page_no < 1 or page_no > doc.page_count:
            doc.close()
            return False
        page = doc[page_no - 1]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        doc.close()
    except Exception:
        return False

    W, H = img.size
    try:
        pw, ph = float(page_size[0]), float(page_size[1])
    except Exception:
        pw, ph = float(W), float(H)
    sx, sy = W / max(pw, 1.0), H / max(ph, 1.0)

    reviewed = [x for x in (reviewed or []) if _valid_bbox(x.get("bbox"))]
    seen_ids = {x.get("id") for x in reviewed}
    page_items = [it for it in (items or []) if (it.get("page") or 1) == page_no]
    other_items = [it for it in page_items
                   if it.get("id") not in seen_ids and _valid_bbox(it.get("bbox"))]
    done_n = sum(1 for x in reviewed if x.get("grp") == "01_已完成")
    todo_n = len(reviewed) - done_n
    titles = [s for s in (title, "整页总览 · 第 %d 页" % page_no) if s]
    line1 = ("%s　|　绿色粗框+ID = 已完成 %d 条　红色粗框+ID = 有问题 %d 条　"
             "灰色细框 = 同页其余已解析条目 %d 条（全量对照）"
             % (titles[0], done_n, todo_n, len(other_items)))
    line2 = ("框口径同本包 00~04 展示框（含语义单元/整表/标注块回退）；"
             "灰框为契约全量条目，仅作位置对照，不标 ID。")

    # ---- 顶部留白条（图例）----
    top_dr = ImageDraw.Draw(img)
    f_lg = _font(max(10, int(W / 105.0)), cjk=True, bold=True)
    f_hint = _font(max(9, int(W / 135.0)), cjk=True, bold=False)
    _, lh1, _, _ = _text_size(top_dr, line1, f_lg)
    _, lh2, _, _ = _text_size(top_dr, line2, f_hint)
    pad_t = max(8, int(W / 180.0))
    hdr = pad_t + lh1 + 4 + lh2 + pad_t
    canvas = Image.new("RGB", (W, H + hdr), (255, 255, 255))
    canvas.paste(img, (0, hdr))
    dr = ImageDraw.Draw(canvas)
    dr.text((pad_t, pad_t), line1, font=f_lg, fill=LEGEND_FG)
    dr.text((pad_t, pad_t + lh1 + 4), line2, font=f_hint, fill=HINT_FG)
    dr.line((0, hdr - 1, W, hdr - 1), fill=(200, 204, 210), width=1)

    def _sh(box):
        return [box[0], box[1] + hdr, box[2], box[3] + hdr]

    # ---- 1) 同页其它已解析条目（灰细框，无字防遮挡）----
    for it in other_items:
        box = _vis_box(it.get("bbox"), sx, sy, W, H, min_px=3.0)
        dr.rectangle(_sh(box), outline=OTHER_COLOR, width=1)

    # ---- 2) 本包复核条目（绿/红粗框）----
    placed = []
    drawn = []
    w_line = max(3, int(round(W / 520.0)))
    for rv in reviewed:
        color = DONE_COLOR if rv.get("grp") == "01_已完成" else TODO_COLOR
        box = _vis_box(rv.get("bbox"), sx, sy, W, H, min_px=12.0)
        dr.rectangle(_sh(box), outline=color, width=w_line)
        drawn.append((_sh(box), rv.get("id") or "", color))

    # ---- 3) ID 标签（避让）----
    font_id = _font(max(13, int(W / 74.0)), cjk=False, bold=True)
    for box, iid, color in drawn:
        if iid:
            _place_label(dr, box, iid, font_id, color, placed, W, H + hdr, top=hdr)

    try:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        canvas.save(out_path, quality=88)
    except Exception:
        return False
    return True
