# -*- coding: utf-8 -*-
"""review_list — 把 review_queue 整理成「按难度排序 + 每条给建议」的人工核查清单。

## 为什么需要它（D-21）

链路**无人工环节**，所以 `review_queue` 的条目是「悬空的待办」——既不会被自动处理，
也没有人拿着清单去核。而现有 `report_md` 输出**全量 2598 条**（混着已放行的），
人打开不知道该从哪下手。

本脚本只列待人工的，并且：

1. **按难度排序**（先列容易判的），让人快速清掉大头
2. **每条给一句「建议动作」**（两家读数对比 / 唯一来源 / 疑为碎片）
3. 位置换算成 mm，与 `report_md` 同口径，方便拿原图对照

## 难度分级（1 最容易）

| 级 | 原因码 | 为什么 |
|---|---|---|
| 1 | C004 两家冲突 | 两家都给了值，看图二选一 |
| 2 | C009 单侧公差 | `±` 还是 `+`，看图一个符号 |
| 3 | C014 几何权威 | 与 3D 模型不一致 |
| 3 | 无原因码 | 保守放中间 |
| 4 | C001 但 token 带符号/小数 | 至少知道是尺寸，核对符号 |
| 5 | C001 纯 1~2 位数字 / C023 碎片 | 连「是不是尺寸」都要判断 |

## 用法

    python scripts/review_list.py --run <run目录> [--run ...] [--out x.md]

    # 或给需求目录，自动扫 <需求>/解析/*/
    python scripts/review_list.py --req-dir "D:/.../测试例子批次2/需求客户图纸"
"""
import argparse
import collections
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

_RE_PLAIN_NUM = re.compile(r"^\d{1,2}$")
_RE_HAS_SYM = re.compile(r"[±∅ØøφΦR⊕◎∥⊥⌖]|\d\.\d")

# 原因码 → 难度
_DIFF = {
    "C004_CONTRADICT": 1,
    "C009_OFFSET_AMBIGUOUS": 2,
    "C014_GEOM_AUTHORITY_CONFLICT": 3,
    "C015_GRANULARITY_DIFF": 3,
    "C017_NUM_TRUNCATED": 3,
}
_DIFF_DEFAULT = 3
_DIFF_HARD = 5


def difficulty(item):
    """1~5，1 最容易判。见模块文档的分级表。"""
    rc = ((item.get("l4") or {}).get("reason_code")) or ""
    if rc in _DIFF:
        return _DIFF[rc]
    if rc == "C023_OCR_NOISE_FRAGMENT":
        return _DIFF_HARD
    if rc == "C001_SINGLE_SOURCE":
        tok = (item.get("token") or "").strip()
        if _RE_PLAIN_NUM.match(tok):
            return _DIFF_HARD
        return 4
    return _DIFF_DEFAULT


# ---------------------------------------------------------------- 裁剪图
IMG_DIR = "待人工图"
IMG_PAD = 30        # bbox 外扩（px@300），约一个字宽，带上一点上下文
IMG_ZOOM = 3        # 放大倍数（人看图，越大越清楚）


def safe_name(tok, idx):
    """生成**纯 ASCII** 的文件名：`001_78.5_0.1`。

    `token` 里有 `±` `Ø` `⊕` 和中文，直接当文件名在 Windows 上会出问题
    （r15 踩过：文件名含 `±` 导致排查困难）。这里非 ASCII 一律换 `_`。
    """
    base = "".join(c if (c.isalnum() and ord(c) < 128) else "_" for c in str(tok or ""))
    base = re.sub(r"_+", "_", base).strip("_")[:24] or "item"
    return "%03d_%s" % (idx, base)


def render_item_png(pdf_path, item, out_png, pad=IMG_PAD, zoom=IMG_ZOOM):
    """把一条 item 的 bbox 渲染成小图。返回 `(png路径|None, 宽, 高, 黑占比)`。

    ## 三个要点（都是踩过的坑）

    1. **按 `item["page"]` 打开页**（r27）：多页 PDF 用错页会裁到别的内容。
    2. **竖排先转正**（r15）：`h >= 2.2*w` 时 `rotate(-90)`，否则人看到的是竖条。
    3. **page 越界返回 `(None,0,0,-1)`**，不抛异常（清单要能生成完）。
    """
    import pymupdf
    from PIL import Image
    import numpy as np

    b = item.get("bbox") or []
    if len(b) != 4:
        return None, 0, 0, -1
    try:
        doc = pymupdf.open(pdf_path)
    except Exception:                                   # noqa: BLE001
        return None, 0, 0, -1
    try:
        pg = int(item.get("page") or 1)
        if not (1 <= pg <= len(doc)):
            return None, 0, 0, -1
        page = doc[pg - 1]
        z = 300.0 / 72.0
        x0, y0, x1, y1 = [float(v) for v in b]
        clip = pymupdf.Rect(max(0.0, (x0 - pad) / z), max(0.0, (y0 - pad) / z),
                            min(page.rect.x1, (x1 + pad) / z),
                            min(page.rect.y1, (y1 + pad) / z))
        if clip.width <= 1 or clip.height <= 1:
            return None, 0, 0, -1
        pm = page.get_pixmap(clip=clip, dpi=300 * zoom)
        os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
        pm.save(out_png)
    except Exception:                                   # noqa: BLE001
        return None, 0, 0, -1
    finally:
        doc.close()

    try:
        img = Image.open(out_png).convert("L")
        if img.height >= img.width * 2.2:               # 竖排 → 转正
            img = img.rotate(-90, expand=True)
            img.save(out_png)
        arr = np.array(img)
        dark = float((arr < 128).mean())
        return out_png, img.width, img.height, round(dark, 4)
    except Exception:                                   # noqa: BLE001
        return out_png, 0, 0, -1


def _votes_text(item, limit=3):
    """把 votes 拍成 `engine: 值` 的短串（去掉 # 变体票）。"""
    v = {k: z for k, z in (item.get("votes") or {}).items() if "#" not in k}
    parts = []
    for eng, val in list(v.items())[:limit]:
        parts.append("%s: %s" % (eng, str(val).strip()))
    return " / ".join(parts) or "—"


def advice(item):
    """一句「建议动作」。**不给结论**，只告诉人该看什么。"""
    rc = ((item.get("l4") or {}).get("reason_code")) or ""
    tok = (item.get("token") or "").strip()
    v = {k: z for k, z in (item.get("votes") or {}).items() if "#" not in k}

    if rc == "C004_CONTRADICT":
        vals = [str(z).strip() for z in list(v.values())[:3]]
        if len(vals) >= 2:
            return "两家读数不同：%s，看图上是哪个" % " / ".join(vals)
        return "多值不一致，看图上是哪个"

    if rc == "C009_OFFSET_AMBIGUOUS":
        vals = [str(z).strip() for z in list(v.values())[:3]]
        return "± 还是 + 不确定：%s，看图上符号" % (" / ".join(vals) or "—")

    if rc == "C014_GEOM_AUTHORITY_CONFLICT" or rc == "C013_GEOM_AUTHORITY_MATCH":
        return "与 3D 模型不一致，核对模型或图纸（%s）" % (_votes_text(item, 2))

    if rc == "C023_OCR_NOISE_FRAGMENT":
        return "疑为碎片（%r），确认图上是否有这个标注" % tok

    if rc == "C001_SINGLE_SOURCE":
        eng = ", ".join(list(v)[:2]) or "单一通道"
        if _RE_PLAIN_NUM.match(tok):
            return "仅 %s 读到 %r，确认图上是否漏了公差/符号" % (eng, tok)
        return "仅 %s 读到 %r，确认识别是否正确" % (eng, tok)

    if rc:
        return "原因码 %s，核对图上值（%s）" % (rc.split("_")[0], _votes_text(item, 2))
    return "核对图上值（%s）" % _votes_text(item, 2)


def pos_mm(bbox):
    """bbox(page_px@300) → `x,y` mm（与 report_md 同口径）。非法 → `—`。"""
    b = bbox or []
    if len(b) != 4:
        return "—"
    try:
        x0, y0, x1, y1 = [float(v) for v in b]
    except Exception:                                   # noqa: BLE001
        return "—"
    if x1 <= x0 or y1 <= y0:
        return "—"
    x = (x0 + x1) / 2.0 / 300.0 * 25.4
    y = (y0 + y1) / 2.0 / 300.0 * 25.4
    return "%.1f,%.1f" % (x, y)


def sort_items(items):
    """先易后难；同难度按 (页, y, x)。不丢条、不改原列表。"""
    def key(x):
        b = x.get("bbox") or [0, 0, 0, 0]
        try:
            bx, by = (float(b[0]) + float(b[2])) / 2.0, (float(b[1]) + float(b[3])) / 2.0
        except Exception:                               # noqa: BLE001
            bx = by = 0.0
        return (difficulty(x), x.get("_file") or "", x.get("page") or 0, by, bx)
    return sorted(items, key=key)


def _find_pdf(run_dir):
    """run 目录 = `<需求>/解析/<stem>`，PDF 在 `<需求>/<stem>.pdf|.PDF`。"""
    stem = os.path.basename(os.path.abspath(run_dir))
    dem = os.path.dirname(os.path.dirname(os.path.abspath(run_dir)))
    for ext in (".pdf", ".PDF"):
        p = os.path.join(dem, stem + ext)
        if os.path.exists(p):
            return p
    return None


def _load_runs(runs):
    """读一份或多份 contract.json，给每条打上来源文件标签（和 PDF 路径）。"""
    items = []
    for r in runs:
        cj = os.path.join(r, "contract.json")
        if not os.path.exists(cj):
            print("跳过（无 contract.json）：%s" % r, file=sys.stderr)
            continue
        with open(cj, encoding="utf-8") as f:
            c = json.load(f)
        label = os.path.basename(os.path.abspath(r))
        pdf = _find_pdf(r)
        for it in c.get("review_queue") or []:
            it2 = dict(it)
            it2["_file"] = label
            it2["_pdf"] = pdf
            items.append(it2)
    return items


def _req_runs(req_dir):
    out = []
    for dem in sorted(os.listdir(req_dir)):
        p = os.path.join(req_dir, dem, "解析")
        if not os.path.isdir(p):
            continue
        for sub in sorted(os.listdir(p)):
            d = os.path.join(p, sub)
            if os.path.exists(os.path.join(d, "contract.json")):
                out.append(d)
    return out


def build_md(items, title=None, with_images=False):
    """生成 Markdown 清单。"""
    items = sort_items(items)
    by_diff = collections.Counter(difficulty(x) for x in items)
    by_rc = collections.Counter(((x.get("l4") or {}).get("reason_code")) or "(无)" for x in items)

    L = []
    L.append("# 待人工核查清单")
    L.append("")
    if title:
        L.append("> %s" % title)
        L.append("")
    L.append("**共 %d 条**。按「难度」排序：先列容易判的（级 1 = 看图二选一，级 5 = 连是不是尺寸都要判断）。" % len(items))
    L.append("")
    L.append("| 难度 | 条数 | 含义 |")
    L.append("|---|---:|---|")
    _MEAN = {1: "两家读数不同，看图二选一", 2: "`±` 还是 `+`，看一个符号",
             3: "与 3D 模型不一致 / 其他", 4: "带符号或小数，核对识别",
             5: "纯数字或碎片，先判断是不是尺寸"}
    for d in sorted(by_diff):
        L.append("| %d | %d | %s |" % (d, by_diff[d], _MEAN.get(d, "")))
    L.append("")
    L.append("**原因码构成**：" + " / ".join("%s %d" % (k, v) for k, v in by_rc.most_common()))
    L.append("")
    L.append("---")
    L.append("")
    if with_images:
        L.append("| # | 难度 | 图 | 页 | 位置mm(x,y) | 交付读数 | 各引擎读数 | 建议动作 |")
        L.append("|---:|---:|---|---|---|---|---|---|")
    else:
        L.append("| # | 难度 | 页 | 位置mm(x,y) | 交付读数 | 各引擎读数 | 建议动作 |")
        L.append("|---:|---:|---|---|---|---|---|")
    for i, it in enumerate(items, 1):
        if with_images:
            _img = it.get("_img")
            L.append("| %d | %d | %s | %s | %s | `%s` | %s | %s |" % (
                i, difficulty(it), ("![](%s)" % _img) if _img else "—",
                _page(it), pos_mm(it.get("bbox")),
                _esc(it.get("token")), _esc(_votes_text(it)), _esc(advice(it))))
        else:
            L.append("| %d | %d | %s | %s | `%s` | %s | %s |" % (
                i, difficulty(it), _page(it), pos_mm(it.get("bbox")),
                _esc(it.get("token")), _esc(_votes_text(it)), _esc(advice(it))))
    L.append("")
    return "\n".join(L), {"total": len(items), "by_diff": dict(by_diff), "by_rc": dict(by_rc)}


def _page(it):
    f = it.get("_file") or ""
    if not f:
        return "p%s" % (it.get("page") or 1)
    return "%s/p%s" % (f[-14:], it.get("page") or 1)


def _esc(s):
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


_IMG_RE = re.compile(r"^\d{3}_[A-Za-z0-9_.\-]*\.png$")


def stale_images(out_dir, keep):
    """本模块**以前生成、但这次清单不再引用**的裁剪图（只算，不删）。

    为什么需要（轮次 33 实测）：文件名带清单序号（`001_...`），
    条目集一变序号就整体位移 —— `--only` 重跑一件时先生成 4 张，
    随后全量重建 91 张，那 4 张就成了没人引用的孤儿（实测 95 张里 4 张孤儿）。
    只认自己的命名格式（`^\\d{3}_...png$`，纯 ASCII 由 `safe_name` 保证），
    绝不碰用户放进来的其它文件。
    """
    d = os.path.join(out_dir, IMG_DIR)
    if not os.path.isdir(d):
        return []
    keep = set(keep or ())
    return sorted(f for f in os.listdir(d)
                  if _IMG_RE.match(f) and f not in keep)


def generate(items, out_path, title=None, with_images=True):
    """一站式：排序 → （可选）渲染裁剪图 → 写清单 → 清理孤儿图。返回统计 dict。

    批次收尾直接调这个（不用走命令行）。
    """
    items = sort_items(items)
    n_img = 0
    out_dir = os.path.dirname(os.path.abspath(out_path)) or "."
    if with_images:
        for i, it in enumerate(items, 1):
            pdf = it.get("_pdf")
            if not pdf:
                continue
            rel = "%s/%s.png" % (IMG_DIR, safe_name(it.get("token"), i))
            png, w, h, dark = render_item_png(pdf, it, os.path.join(out_dir, rel))
            if png:
                it["_img"] = rel
                n_img += 1
    md, st = build_md(items, title=title, with_images=bool(with_images and n_img))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(md)
    # 写完清单再清理：只删"本次没引用"的旧图（否则目录会越跑越脏）
    if with_images:
        keep = [os.path.basename(it["_img"]) for it in items if it.get("_img")]
        n_pruned = 0
        for f in stale_images(out_dir, keep):
            try:
                os.remove(os.path.join(out_dir, IMG_DIR, f))
                n_pruned += 1
            except OSError:
                pass
        st["pruned"] = n_pruned
    st["images"] = n_img
    st["out"] = out_path
    return st

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", nargs="+", default=None, help="一个或多个 run 目录")
    ap.add_argument("--req-dir", default=None, help="需求目录（自动扫 解析/*/contract.json）")
    ap.add_argument("--out", default=None)
    ap.add_argument("--title", default=None)
    ap.add_argument("--images", action="store_true",
                    help="为每条渲染裁剪图（人扫一眼就能核），输出到 <清单目录>/%s/" % IMG_DIR)
    a = ap.parse_args()

    runs = a.run or []
    if a.req_dir:
        runs = runs + _req_runs(a.req_dir)
    if not runs:
        print("需要 --run 或 --req-dir", file=sys.stderr)
        return 2
    items = _load_runs(runs)
    if not items:
        print("没有待人工条目", file=sys.stderr)
        return 1
    # **先排序再渲染**：文件名里的序号要与清单序号一致
    items = sort_items(items)
    n_img = 0
    if a.images:
        out_dir = os.path.dirname(os.path.abspath(a.out or "x.md"))
        for i, it in enumerate(items, 1):
            pdf = it.get("_pdf")
            if not pdf:
                continue
            rel = "%s/%s.png" % (IMG_DIR, safe_name(it.get("token"), i))
            png, w, h, dark = render_item_png(pdf, it, os.path.join(out_dir, rel))
            if png:
                it["_img"] = rel
                n_img += 1
        print("裁剪图 %d 张 → %s/" % (n_img, IMG_DIR))
    md, st = build_md(items, title=a.title, with_images=bool(a.images))
    out = a.out or os.path.join(os.getcwd(), "待人工核查清单.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(md)
    print("待人工 %d 条 → %s" % (st["total"], out))
    for d in sorted(st["by_diff"]):
        print("  难度 %d：%d 条" % (d, st["by_diff"][d]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
