# -*- coding: utf-8 -*-
"""1182 的 19 个符号 → 可用的「符号卡片」（图 + 标注，不是裸截图）。

用户反馈：GT** 截图没法使用。裸截图有三个毛病：
  ① 只有符号，没有上下文 —— 图上没写它叫什么、属于哪组、条款多少，看的人要来回翻表
  ② 尺寸悬殊（338x88 到 405x237），排在一起忽大忽小
  ③ 上标 a 这类细节容易被裁掉

改成卡片：上方一行标注（中文名 / 英文名 / 组 / 条款 / 基准要求），下方符号放大到统一宽度。
符号本身仍从 PDF 600dpi 局部渲染再按墨迹收紧，不做插值糊化。

数据来源：symbols.json（已按用户提供的原表核对过 canonical）。
"""
import json
import os
import re

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

STD = r"D:/work/projects/国标"
PDF = os.path.join(STD, "GB_T 1182-2018 产品几何技术规范（GPS） 几何公差 形状、方向、位置和跳动公差标注.pdf")
LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"
DOSSIER = os.path.join(STD, "符号清点_待确认", "GB_T_1182-2018_产品几何技术规范（GPS）_几何公差")

PAGE = 11
PX2PT = 72.0 / 300.0
SYM_X0, SYM_X1 = 4146, 5611
PAD_Y = 6
DPI_OUT = 600
INK_PAD = 36

# 原表（用户给的图）里的 Datum needed 列
DATUM = {
    "form": "no（形状公差不需要基准）",
    "orientation": "yes（方向公差需要基准）",
    "location": "yes（位置度分两种情况：无基准时条款为 b）",
    "runout": "yes（跳动公差需要基准）",
}
GROUP_CN = {"form": "形状公差 Form", "orientation": "方向公差 Orientation",
            "location": "位置公差 Location", "runout": "跳动公差 Run-out"}

CARD_W, SYM_BOX_H, HEAD_H, PAD = 760, 330, 96, 22
FONT = r"C:/Windows/Fonts/msyh.ttc"          # 中文
# 符号必须用 Segoe UI Symbol：实测 msyh 缺 8 个（⏤⏥⌭⌓⌖⌯⌰▱，会渲染成空心方框），
# seguisym 16 个全覆盖。
FONT_SYM = r"C:/Windows/Fonts/seguisym.ttf"


def crop_symbol(page, y0, y1):
    clip = pymupdf.Rect(SYM_X0 * PX2PT, max(0, y0 - PAD_Y) * PX2PT,
                        SYM_X1 * PX2PT, (y1 + PAD_Y) * PX2PT)
    pix = page.get_pixmap(dpi=DPI_OUT, clip=clip)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    img = img[:, :, 0] if pix.n < 3 else (0.299 * img[:, :, 0] + 0.587 * img[:, :, 1]
                                          + 0.114 * img[:, :, 2]).astype(np.uint8)
    m = 24
    inner = img[m:-m, m:-m]
    bw = inner < 200
    # 剔「满宽行/满宽列」= 表格线（G01 曾因此变成 2930 宽细条）
    w, h = bw.shape[1], bw.shape[0]
    for r in np.where(bw.sum(1) > w * 0.9)[0]:
        bw[r, :] = False
    for c in np.where(bw.sum(0) > h * 0.9)[0]:
        bw[:, c] = False
    ys, xs = np.where(bw)
    if len(xs) == 0:
        return Image.fromarray(img)
    y0i = max(0, ys.min() + m - INK_PAD); y1i = min(img.shape[0], ys.max() + m + INK_PAD)
    x0i = max(0, xs.min() + m - INK_PAD); x1i = min(img.shape[1], xs.max() + m + INK_PAD)
    return Image.fromarray(img[y0i:y1i, x0i:x1i])


SUP = {"gt_profile_line_form", "gt_profile_surface_form", "gt_profile_line_orientation",
       "gt_profile_surface_orientation", "gt_profile_line_location", "gt_profile_surface_location"}


def make_card(page, sym, fig_path, y0, y1):
    """卡片 = 标注 + 矢量字符 + 原件小图。

    为什么符号不再用放大截图：
      1182 的扫描图本身就是 2380x3364 像素、页面也是 2380x3364pt（1pt=1px，约 72dpi），
      符号在原件里只有 ~40px。600dpi 渲染 = 8.3 倍插值，只能得到马赛克 ——
      上限在扫描件本身，不在渲染参数。所以符号改用字体渲染（msyh 支持全部 16 个字符），
      原件截图缩到 120px 高放在下面，只作「原样长什么样」的凭证，不放大。
    """
    H_SYM = 250
    card = Image.new("RGB", (CARD_W, HEAD_H + H_SYM + 170), "white")
    d = ImageDraw.Draw(card)
    f1 = ImageFont.truetype(FONT, 26)
    f2 = ImageFont.truetype(FONT, 19)
    f3 = ImageFont.truetype(FONT, 17)
    fs = ImageFont.truetype(FONT_SYM, 200)
    fsup = ImageFont.truetype(FONT_SYM, 72)
    ftiny = ImageFont.truetype(FONT, 14)

    d.text((PAD, 12), sym["cn_name"], font=f1, fill="black")
    d.text((PAD, 46), sym.get("en_name", ""), font=f2, fill="#444444")
    d.text((PAD, 70), "%s ｜ 条款 %s ｜ %s" % (
        GROUP_CN.get(sym.get("group"), sym.get("group", "")),
        (sym.get("source", {}).get("clause") or "—").replace("（未对上）", "待核（见备注）"),
        DATUM.get(sym.get("group"), "")), font=f3, fill="#666666")
    d.line([(0, HEAD_H - 4), (CARD_W, HEAD_H - 4)], fill="#cccccc", width=2)

    # 矢量字符（居中）
    ch = sym.get("canonical") or "?"
    sup = sym["cn_name"].endswith("轮廓度")
    bbox = d.textbbox((0, 0), ch, font=fs)
    w = bbox[2] - bbox[0]
    x = (CARD_W - w) // 2 - (40 if sup else 0)
    y = HEAD_H + (H_SYM - (bbox[3] - bbox[1])) // 2 - bbox[1]
    d.text((x, y), ch, font=fs, fill="black")
    if sup:
        # 上标贴右上角：x 落在主字符右侧，y 抬到字符顶部附近
        d.text((x + w - 8, y + 12), "a", font=fsup, fill="black")

    # 原件小图（不放大）
    y_org = HEAD_H + H_SYM + 6
    d.line([(0, y_org - 4), (CARD_W, y_org - 4)], fill="#cccccc", width=1)
    raw = crop_symbol(page, y0, y1)
    rw, rh = raw.size
    scale = min(1.0, 110 / rh)          # 只缩不放
    raw_s = raw.resize((max(1, int(rw * scale)), max(1, int(rh * scale))), Image.LANCZOS)
    card.paste(raw_s, ((CARD_W - raw_s.size[0]) // 2, y_org + 22))
    d.text((PAD, y_org + 2),
           "原件（该页为 72dpi 扫描，符号本体约 40px，此图按原样不放大 —— 仅供对照形状）",
           font=ftiny, fill="#888888")

    d.rectangle([(0, 0), (CARD_W - 1, card.size[1] - 1)], outline="#bbbbbb", width=2)
    card.save(fig_path)
    pure = fig_path.replace(".png", "_pure.png")
    raw.save(pure)
    return rw, rh, (w, bbox[3] - bbox[1])


def main():
    sym = json.load(open(os.path.join(LIB, "symbols.json"), encoding="utf-8"))
    gts = {k: v for k, v in sym["symbols"].items() if v.get("domain") == "geometric_tolerance"}
    doc = pymupdf.open(PDF)
    page = doc[PAGE - 1]

    for fn in sorted(os.listdir(DOSSIER)):
        if not re.match(r"^G\d\d_.*\.md$", fn):
            continue
        code = fn[:3]
        t = open(os.path.join(DOSSIER, fn), encoding="utf-8").read()
        m = re.search(r"行区间（px@300）\s*\|\s*y\s*=\s*([\d.]+)\s*~\s*([\d.]+)", t)
        if not m:
            continue
        y0, y1 = float(m.group(1)), float(m.group(2))
        existing = [f for f in os.listdir(os.path.join(LIB, "figures"))
                    if f.startswith("GT" + code[1:] + "_") and not f.endswith("_pure.png")]
        if not existing:
            print("缺文件名", code); continue
        key = next((k for k, v in gts.items()
                    if os.path.basename(v["figure"]) == existing[0]), None)
        if key is None:
            print("symbols.json 里找不到", existing[0]); continue
        fig = os.path.join(LIB, "figures", existing[0])
        raw_w, raw_h, out_sz = make_card(page, gts[key], fig, y0, y1)
        print("  %s %-14s 原始 %dx%d → 卡片内 %dx%d  %s" % (
            code, gts[key]["cn_name"], raw_w, raw_h, out_sz[0], out_sz[1], existing[0]))


if __name__ == "__main__":
    main()
