# -*- coding: utf-8 -*-
"""生成「待人工核查包」：自包含、可直接对着图核的独立目录。

## 为什么

用户 2026-12-14：「你发我整理好文档，告诉我目录位置，我去核对，细致点。
例如 SINGLE 和 CONFLICT：你把原始文件（我要看实际是什么）、各家引擎读的结果
和截图（我会去比对看是实际问题出在哪里）……要单独出一个目录，自包含全部要让我看的文件。」

所以每一条要能独立回答四个问题：
  1. 它在图纸哪个位置？        → 00_位置.jpg（整页 + 红框）
  2. 那一小块原样是什么？      → 01_裁剪.png（300dpi 原像素）
  3. 具体到字长什么样？        → 02_放大.png（900dpi，3 倍）
  4. 周围有没有配合的标注？    → 03_上下文.png（bbox ±150px）
  5. 各家引擎各读了什么？      → 说明.md 的读数表（从 votes 原样取）

## 纪律

**不读图、不下判定**（D-01）。看图提示只写可计算的事实：
bbox 尺寸、是否落在表格内、token 长度、附近有无同域条目。
「这里可能是 10」这种话一句都不写。

用法：
  python scripts/make_review_pack.py [--out DIR] [--limit N]
"""
import argparse
import csv
import glob
import json
import os
import re
import shutil
import sys

ROOT = r"D:/work/projects/req-parser"
DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
DEFAULT_OUT = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14")

# 状态 → 分组目录（与契约 status 字段一一对应）
GROUPS = [
    ("SINGLE", "01_SINGLE", "仅 1 家引擎读到（另一家没读到或读数不同）"),
    ("CONFLICT", "02_CONFLICT", "多家读数不一致，无多数可采信"),
    ("ASYM_TOLERANCE", "03_ASYM_TOLERANCE", "只读到上偏差，下偏差没读到"),
    ("ACCEPT", "04_ACCEPT", "已过 L4 裁决但仍保守留痕"),
    ("OCR_NOISE", "05_OCR_NOISE", "形态不可信，疑似 OCR 碎片"),
]

# 需求短名（目录名过长，做前缀用）
SHORT = {"10 L97": "L97", "2 M50": "M50", "3 G68": "G68", "4 Blanc": "Blanc",
         "5 H67A": "H67A", "6 H66A二排": "H66A2", "7 H66A三排": "H66A3",
         "8 557": "S557", "9 761外管": "WG761"}


def load_contracts():
    """扫全部契约，返回 [(需求名, 契约目录, contract_dict)]。"""
    out = []
    for p in sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        req = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(p))))
        out.append((req, os.path.dirname(p), d))
    return out


def find_source(req, contract_dir):
    """找该契约对应的原始图（PDF 优先，其次 DWG）。"""
    stem = os.path.basename(contract_dir)
    base = os.path.join(DEMAND_ROOT, req)
    for ext in (".pdf", ".PDF"):
        p = os.path.join(base, stem + ext)
        if os.path.exists(p):
            return p
    # 兜底：目录里第一个同前缀文件
    for f in sorted(os.listdir(base)):
        if f.lower().startswith(stem.lower()[:18]) and f.lower().endswith((".pdf", ".dwg")):
            return os.path.join(base, f)
    return None


def snap_crop_to_items(bbox, items, member_ids=(), pad=30, max_w=1200, max_h=650,
                       item_max_side=500):
    """语义单元裁剪框：bbox ± pad，再**自动外扩**把被切到一半的邻项整个包进来。

    2026-12-16 用户指出 3 G68_L2_I0032：
      单元 bbox 顶边 y=509.7（pad=30 到 479.7）切到上方 `192.5±0.3`（y=465~514）下半截，
      右缘切到 `15.7±0.3`（x=2583~2799）的 `15` →
      qwen 读成 `92.5±0.5` / `15±0.5`、hunyuan 读成 `2.5±0.3`（都是半个字的残读）。
    规则：裁剪框与**非成员条目** bbox 相交而不完全包住它 → 扩张到包住它（迭代到闭包），
    图里不出现「半个字」。大块文本/表格（bbox 边长 > item_max_side）或扩张后超过上限
    （max_w × max_h）→ 放弃本次扩，退回原框。
    """
    if not bbox or list(bbox) == [0, 0, 0, 0]:
        return [0, 0, 0, 0]
    crop = [bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad]
    mem = set(member_ids or ())
    for _ in range(8):
        nb = list(crop)
        for it in items:
            if it.get("id") in mem:
                continue
            bb = it.get("bbox") or [0, 0, 0, 0]
            if bb == [0, 0, 0, 0]:
                continue
            if bb[2] <= crop[0] or bb[0] >= crop[2] or bb[3] <= crop[1] or bb[1] >= crop[3]:
                continue
            if crop[0] <= bb[0] and crop[1] <= bb[1] and crop[2] >= bb[2] and crop[3] >= bb[3]:
                continue
            if (bb[2] - bb[0]) > item_max_side or (bb[3] - bb[1]) > item_max_side:
                return crop
            nb = [min(nb[0], bb[0]), min(nb[1], bb[1]), max(nb[2], bb[2]), max(nb[3], bb[3])]
        if nb == crop:
            break
        if (nb[2] - nb[0]) > max_w or (nb[3] - nb[1]) > max_h:
            return crop
        crop = nb
    return crop


def token_is_annotation(tok):
    """token 像是图上可读的标注文字（尺寸/符号/文字），而不是图形轮廓被误读出的孤立数字。

    2026-12-16 用户指出 H66A二排 I0209：条目 token=`0` 其实是小孔轮廓被 paddle 读成 0，
    读数（6.8±0.1*4.8±0.1 / 安装孔 6 处）来自同语义单元的标注；只凭「墨迹占比」判不出
    框里是字还是轮廓（孔轮廓把自身小框填得很满），所以改用「自身 token 像不像文字 + 单元里有没有文字」。
    """
    t = (tok or "").strip()
    if not t:
        return False
    if any(ch in t for ch in ("±", ".", "×", "*")):
        return True
    # 纯数字（`0`/`20`/`24`）= 可能是序号/轮廓误读，不算文字标注；含字母/中文算（基准字母、文字说明）
    return bool(re.search(r"[A-Za-z\u4e00-\u9fff]", t))


def display_bbox(it, unit_bbox=None, members=()):
    """00~03 展示框选择 → (bbox, kind)，kind ∈ {"own", "unit"}。

    自身 token 不像文字标注（如孔/箭头轮廓被读成 `0`），而同语义单元里有可读标注
    → 展示框改用语义单元 bbox（把读到的尺寸语义截进来）。其余情况用自身 bbox。
    """
    b = (it or {}).get("bbox") or [0, 0, 0, 0]
    ub = unit_bbox or b
    if ub != b and b != [0, 0, 0, 0] and not token_is_annotation((it or {}).get("token")):
        for m in members or ():
            if m.get("id") == (it or {}).get("id"):
                continue
            if token_is_annotation(m.get("token")):
                return ub, "unit"
    return b, "own"


def _x_overlap(a, b):
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0]))


def _y_gap(a, b):
    if min(a[3], b[3]) >= max(a[1], b[1]):
        return 0.0
    return min(abs(a[1] - b[3]), abs(b[1] - a[3]))


def callout_block_bbox(own_id, own_bbox, members):
    """同一标注块 bbox：从自身 bbox 出发，纳入同语义单元里 x 对齐、y 紧邻的成员行。

    2026-12-16 用户指出 H66A三排 I0124：红框只圈 `8.2±0.1x6.2±0.1` 尺寸行，下面同一标注的
    形位框 `⊕0.2Ⓜ CⓂ A` 与文字说明 `安装孔，标记为'e'，共7处` 被漏在框外（「它们是一起的」）。
    用「行高相近 + 水平重叠 ≥60% + 中心对齐 + 垂直间隙 ≤ max(15px, 0.35 行高)」把同一标注块的
    相邻行并入（闭包），不跨到旁边另一处标注（中心不对齐即停）。
    返回 (bbox, 成员 id 集合)。
    """
    b = list(own_bbox or [0, 0, 0, 0])
    ids = {own_id}
    if b == [0, 0, 0, 0]:
        return b, ids
    W = max(1.0, b[2] - b[0]); H = max(1.0, b[3] - b[1])
    cx = (b[0] + b[2]) / 2.0
    changed = True
    while changed:
        changed = False
        cur_w = max(1.0, b[2] - b[0])
        for m in members or ():
            mid = m.get("id")
            if mid in ids or not m.get("bbox"):
                continue
            b2 = m["bbox"]
            w2 = max(1.0, b2[2] - b2[0]); h2 = max(1.0, b2[3] - b2[1])
            if h2 > 2.5 * H or h2 < 0.2 * H:
                continue
            if _x_overlap(b, b2) < 0.6 * min(cur_w, w2):
                continue
            if _y_gap(b, b2) > max(15.0, 0.35 * H):
                continue
            c2 = (b2[0] + b2[2]) / 2.0
            if abs(c2 - cx) > max(30.0, 0.35 * W):
                continue
            ids.add(mid)
            b = [min(b[0], b2[0]), min(b[1], b2[1]), max(b[2], b2[2]), max(b[3], b2[3])]
            changed = True
    return b, ids


def _plain_text(s):
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", str(s or ""))


def _has_key(hay, key):
    """hay 里是否含完整 key（前后不能紧贴数字/小数点，防 `8.2±0.1` 误配 `18.2±0.1`）。"""
    if not key:
        return False
    start = 0
    while True:
        i = hay.find(key, start)
        if i < 0:
            return False
        before = hay[i - 1] if i > 0 else ""
        after = hay[i + len(key)] if i + len(key) < len(hay) else ""
        if not (before.isdigit() or before == ".") and not (after.isdigit() or after == "."):
            return True
        start = i + 1


def _is_frame_token(tok):
    from kb.semantic import _frame_symbols
    t = str(tok or "").strip()
    if not t:
        return False
    syms = _frame_symbols()
    if any(c in syms for c in t):
        return True
    return bool(re.match(r"^\s*\d+(?:\.\d+)?\s*[MLR]", t))


def callout_block_lines(own_id, block_members, readings, primary_token):
    """同一标注块（尺寸行 + 形位框行 + 文字说明行）按系统逐字读数行给出完整语义。

    只对「同一标注块里除自身外还有形位框行或中文说明行」的标注块返回内容（普通单行尺寸返回空）。
    读数行必须在对应通道原文里真实出现（尺寸/形位框按 annot_match_key 比对、带边界防误配；
    中文说明按去标点后匹配），随后交给 KB describe 生成语义句。
    返回 {"dims": [(line, desc, [通道])], "frames": [(line, desc, [通道])],
          "notes": [(token, [通道])]}。
    """
    from kb.semantic import describe, _frame_symbols
    reads = [(s, str(t or "")) for s, t in (readings or []) if t]
    if not reads:
        return {"dims": [], "frames": [], "notes": []}
    others = [m for m in (block_members or []) if m.get("id") != own_id]
    frame_toks = [str(m.get("token") or "").strip() for m in others if _is_frame_token(m.get("token"))]
    frame_keys = [annot_match_key(t) for t in frame_toks if len(annot_match_key(t)) >= 2]
    note_toks = [str(m.get("token") or "").strip() for m in others
                 if re.search(r"[\u4e00-\u9fff]", str(m.get("token") or ""))
                 and len(_plain_text(m.get("token"))) >= 4]
    if not frame_keys and not note_toks:
        return {"dims": [], "frames": [], "notes": []}

    dim_keys = ([annot_match_key(primary_token)]
                if (primary_token and not _is_frame_token(primary_token)) else [])
    for m in others:
        tok = str(m.get("token") or "").strip()
        if not tok or _is_frame_token(tok) or re.search(r"[\u4e00-\u9fff]", tok):
            continue
        if describe(tok):
            k = annot_match_key(tok)
            if len(k) >= 2 and k not in dim_keys:
                dim_keys.append(k)

    frsyms = _frame_symbols()
    dims, frames = {}, {}
    for src, text in reads:
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if any(c in frsyms for c in line):
                lk = annot_match_key(line)
                if frame_keys and any(_has_key(lk, k) for k in frame_keys):
                    d = describe(line)
                    if d:
                        k = _annot_compact(line)
                        ent = frames.setdefault(k, {"line": line, "desc": d, "srcs": []})
                        if src not in ent["srcs"]:
                            ent["srcs"].append(src)
                continue
            if re.search(r"[\u4e00-\u9fff]", line):
                continue
            lk = annot_match_key(line)
            if dim_keys and any(_has_key(lk, k) for k in dim_keys):
                d = describe(line)
                if d:
                    k = _annot_compact(line)
                    ent = dims.setdefault(k, {"line": line, "desc": d, "srcs": []})
                    if src not in ent["srcs"]:
                        ent["srcs"].append(src)

    # 文字说明：去标点后在某通道逐字读数里出现；被更长说明覆盖的短片段丢掉
    notes = []
    for tok in note_toks:
        tp = _plain_text(tok)
        srcs, shown = [], None
        for src, text in reads:
            mm = None
            for raw in text.splitlines():
                if tp and tp in _plain_text(raw):
                    mm = raw.strip()
                    break
            if mm:
                srcs.append(src)
                if shown is None:
                    shown = mm
        if srcs:
            notes.append((shown or tok, srcs, tp))
    ded, seen_tp = [], set()
    for shown, srcs, tp in notes:
        if any(tp != tp2 and tp in tp2 for _, _, tp2 in notes):
            continue
        if tp in seen_tp:
            continue
        seen_tp.add(tp)
        ded.append((shown, srcs))
    return {"dims": list(dims.values()), "frames": list(frames.values()), "notes": ded}


_DIA_SIGNS = ("⌀", "φ", "Φ", "Ø")


def _annot_compact(text):
    """比对用紧凑串：直径符号统一 ∅、带圈字母转普通字母、+/- 与 /- 写法归一、去空白。"""
    t = str(text or "")
    for a in _DIA_SIGNS:
        t = t.replace(a, "∅")
    t = t.replace("Ⓜ", "M").replace("Ⓛ", "L").replace("Ⓡ", "R")
    t = t.replace("+/-", "±").replace("/-", "-")
    return re.sub(r"\s+", "", t)


def annot_match_key(text):
    """契约 token ↔ 模型逐字读数 的比对键：去材料条件修饰 (M)/(L)/(R) 与 M/L/R 字母差异。"""
    t = _annot_compact(text)
    t = re.sub(r"\((?:M|L|R)\)", "", t)
    return re.sub(r"[MLR]", "", t)


_RE_TOL_DIM = re.compile(
    r"(?<![\d.])"
    r"(?:\d+\s*[-x×]\s*)?"
    r"[∅⌀φΦØ]?\s*"
    r"\d+(?:\.\d+)?"
    r"\s*(?:±\s*\d+(?:\.\d+)?"
    r"|\+\s*\d+(?:\.\d+)?(?:\s*[/-]\s*\d+(?:\.\d+)?)?)"
)


def extract_tol_dims(text):
    """从逐字读数里抽「带公差尺寸」写法（NN±t / NN+u-d / NN+u/-d / NN+u），空白归一去重。"""
    t = str(text or "").replace("\r", " ").replace("\n", " ")
    out = []
    for m in _RE_TOL_DIM.finditer(t):
        s = re.sub(r"\s+", "", m.group(0))
        for a in _DIA_SIGNS:
            s = s.replace(a, "∅")
        s = s.replace("+/-", "±").replace("/-", "-")
        if s not in out:
            out.append(s)
    return out


def unit_annotation_refs(members, readings):
    """非标注条目（孔/轮廓/序号/片段）同语义单元里「模型读数看得清」的标注 → [(token, [通道...])]。

    2026-12-16 用户指出 H66A二排 I0209：VLM 两通道把单元里的 `6.8±0.1*4.8±0.1`、`⊕0.2Ⓜ A CⓂ`、
    `安装孔，标记为'd'，共6处` 读得清清楚楚，但 KB describe 只写「不做尺寸/公差语义描述」——
    旧逻辑只在 cc 确认 token / fixed_read 存在时才描述，孔轮廓被读成 `0` 的条目 cc 是 NEED_MORE，
    同单元清晰标注被整体丢弃。此处按「契约成员 token + 逐字读数」两端对齐，给 describe 供料：

      · 成员 token：比对键出现在某通道逐字读数里，且 token 数值全部对得上（防 `796.2` 误配 `96.2`）、
        `±` / `∅` 形态一致（`8.2±0.2` 不配 `8.2+0.2`）；粘连长 token 若已被更短命中 token 覆盖则丢；
      · 读数抽取：公差尺寸写法须 ≥2 个逐字通道一致（防单通道幻觉，如空白框照抄 `100.000 ±0.005 mm`）；
      · 只认 copy/hunyuan/rot 逐字通道，不含描述式（描述式是转述，不作为逐字依据）。

    返回去重后的 [(token, [通道名...])]，成员命中在前、读数抽取补漏在后。
    """
    reads = [(s, str(t or "")) for s, t in (readings or []) if t]
    if not reads:
        return []

    def _seen(tok):
        k = annot_match_key(tok)
        if len(k) < 2:
            return []
        nums = re.findall(r"\d+(?:\.\d+)?", tok)
        if not nums:
            return []
        srcs = []
        for src, text in reads:
            kt = annot_match_key(text)
            if k not in kt:
                continue
            rnums = set(re.findall(r"\d+(?:\.\d+)?", text))
            if not all(n in rnums for n in nums):
                continue
            if "±" in tok and "±" not in _annot_compact(text):
                continue
            if "∅" in k and "∅" not in kt:
                continue
            srcs.append(src)
        return srcs

    hit = []
    for m in members or ():
        tok = (m.get("token") or "").strip() if isinstance(m, dict) else ""
        if not tok:
            continue
        srcs = _seen(tok)
        if srcs:
            hit.append((tok, srcs))
    # 粘连 token（如 `0.6M…(2)6.8±0.1*4.8±0.1`）若已被更短命中 token 覆盖 → 丢掉，避免重复语义
    keys = [annot_match_key(t) for t, _ in hit]
    out, got_keys = [], []
    for (tok, srcs), k in zip(hit, keys):
        # 只丢「被更短、且本身像标注（key ≥4 字符）的命中 token 完整包含」的粘连长 token；
        # 裸数字 `0.2` 不能把 `⊕0.2 A C` 当粘连品吃掉
        if any(k2 != k and len(k2) >= 4 and k2 in k for k2 in keys):
            continue
        out.append((tok, srcs))
        got_keys.append(k)

    # 读数抽取补漏（成员 token 缺失/过时时，如 3 G68 I0032 的 192.5±0.3、H67A I0159 的 Φ31+0.1-0.25）
    groups = {}
    for src, text in reads:
        for tok in extract_tol_dims(text):
            canon = re.sub(r"/0$", "", tok)
            g = groups.setdefault(canon, {"srcs": [], "forms": {}})
            if src not in g["srcs"]:
                g["srcs"].append(src)
            g["forms"][tok] = g["forms"].get(tok, 0) + 1
    for canon, g in groups.items():
        if len(g["srcs"]) < 2:
            continue
        k = annot_match_key(canon)
        if any(k == k2 or k in k2 for k2 in got_keys):
            continue
        form = max(g["forms"].items(), key=lambda kv: (kv[1], -len(kv[0])))[0]
        out.append((form, g["srcs"]))
        got_keys.append(k)
    return out


def bbox_ink_ratio(src, page_no, bbox_px, page_size=(3507, 2480), dpi=300, thresh=200):
    """bbox（page_px@300）内墨迹占比（0~1）——判断该框是否落在空白区。

    2026-12-16 用户指出 3 G68_L2_I0056：契约 bbox 来自 hunyuan_l2 单源 OCR，y 偏到
    倒三角 24 上方空白 → 01_裁剪/02_放大 是空白图。此处供打包时探测并回退到语义单元框。
    """
    import pymupdf
    try:
        doc = pymupdf.open(src)
        if page_no - 1 >= doc.page_count:
            return 1.0
        page = doc[page_no - 1]
        pw, ph = page_size
        x0, y0, x1, y1 = bbox_px
        rect = pymupdf.Rect(x0 * 72.0 / 300.0, y0 * 72.0 / 300.0,
                            x1 * 72.0 / 300.0, y1 * 72.0 / 300.0) & page.rect
        if rect.is_empty:
            return 0.0
        pix = page.get_pixmap(clip=rect, dpi=dpi, colorspace=pymupdf.csGRAY)
        if pix.n == 0 or pix.width <= 0 or pix.height <= 0:
            return 0.0
        buf = pix.samples
        n = pix.width * pix.height
        dark = sum(1 for v in buf[:n] if v < thresh)
        return dark / float(n)
    except Exception:
        return 1.0


def render(src, page_no, bbox_px, out_path, pad_px=0, dpi=300, page_size=(3507, 2480),
           draw_box=None, jpeg=False):
    """按 **page_px@300** 坐标裁剪并渲染。bbox_px 与契约 coord.space 一致。

    page_size 用于把像素换算回 pt（契约里 page_w/page_h 就是它）。
    """
    import pymupdf
    doc = pymupdf.open(src)
    if page_no - 1 >= doc.page_count:
        return False
    page = doc[page_no - 1]
    scale = dpi / 72.0
    # 契约坐标是 300dpi 像素；先归一到"页面比例"，再乘目标 dpi
    pw, ph = page_size
    x0, y0, x1, y1 = bbox_px
    # 加 pad（像素，按 300dpi 计）
    x0, y0, x1, y1 = x0 - pad_px, y0 - pad_px, x1 + pad_px, y1 + pad_px
    # 像素 → pt（pt = px * 72 / 300），再按目标 dpi 的 page rect 取
    k = 72.0 / 300.0
    rect = pymupdf.Rect(x0 * k, y0 * k, x1 * k, y1 * k)
    # 限制在页面内
    rect = rect & page.rect
    if rect.is_empty:
        return False
    pix = page.get_pixmap(clip=rect, dpi=dpi)
    if jpeg:
        pix.save(out_path, jpg_quality=78)
    else:
        pix.save(out_path)
    return True


def render_page_with_box(src, page_no, bbox_px, out_path, page_size=(3507, 2480), dpi=140):
    """整页渲染 + 红框标出该条位置（让用户先知道"在图纸哪儿"）。"""
    import pymupdf
    doc = pymupdf.open(src)
    if page_no - 1 >= doc.page_count:
        return False
    page = doc[page_no - 1]
    pix = page.get_pixmap(dpi=dpi)
    pix.save(out_path)
    # 用 PIL 画框
    try:
        from PIL import Image, ImageDraw
        im = Image.open(out_path).convert("RGB")
        W, H = im.size
        pw, ph = page_size
        sx, sy = W / float(pw), H / float(ph)
        x0, y0, x1, y1 = bbox_px
        box = [x0 * sx, y0 * sy, x1 * sx, y1 * sy]
        # 框太小时放大到至少 12px 可见
        # 小框在整页图上只有几个像素，不放大就"看不见框"（实测 G68 有几条 bbox 仅 36×41px，
        # 缩到整页后不足 10px，JPEG 一压就糊）。保底 24px，线宽 3。
        MIN = 24
        if box[2] - box[0] < MIN:
            cx = (box[0] + box[2]) / 2
            box[0], box[2] = cx - MIN / 2, cx + MIN / 2
        if box[3] - box[1] < MIN:
            cy = (box[1] + box[3]) / 2
            box[1], box[3] = cy - MIN / 2, cy + MIN / 2
        dr = ImageDraw.Draw(im)
        dr.rectangle(box, outline=(220, 30, 30), width=3)
        im.save(out_path, quality=80)
    except Exception:
        pass
    return True


def fmt_mm(bbox, page_size=(3507, 2480)):
    """像素 → mm（A4 300dpi：1mm = 11.811px）。只给大概位置，不做量测依据。"""
    if not bbox or len(bbox) != 4:
        return "—"
    k = 25.4 / 300.0
    return "x %.1f~%.1f  y %.1f~%.1f mm" % (bbox[0] * k, bbox[2] * k, bbox[1] * k, bbox[3] * k)


def neighbors(all_items, bbox, radius=250, exclude_id=None):
    """找 bbox 附近的其它条目（150 与 250 px 两档），用于"附近有没有配合标注"。"""
    if not bbox or bbox == [0, 0, 0, 0]:
        return []
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    out = []
    for it in all_items:
        if it.get("id") == exclude_id:
            continue
        b = it.get("bbox") or [0, 0, 0, 0]
        if b == [0, 0, 0, 0]:
            continue
        dx = abs((b[0] + b[2]) / 2 - cx)
        dy = abs((b[1] + b[3]) / 2 - cy)
        if dx <= radius and dy <= radius * 0.6:
            out.append((round(dx), round(dy), it))
    out.sort(key=lambda x: (x[0] + x[1]))
    return out[:8]


def votes_table(item):
    """各家引擎读数表（原样，不加工）。"""
    v = item.get("votes") or {}
    src = item.get("sources") or []
    tok = item.get("token") or ""
    lines = ["| 引擎 | 读数 | 与契约的一致? |", "|---|---|---|"]
    if not v:
        lines.append("| — | （无 votes 记录） | — |")
    for eng, read in v.items():
        same = "一致" if str(read).strip() == tok.strip() else "**不同**"
        lines.append("| `%s` | `%s` | %s |" % (eng, str(read).replace("|", "\\|"), same))
    # 哪些引擎完全没读到
    all_eng = ["pdf_text", "paddle_l1", "hunyuan_l2", "teleocr_l3", "qwen_l2b", "p2_vector", "dxf"]
    absent = [e for e in all_eng if e not in v and e not in src]
    if absent:
        lines.append("| %s | （未读到 / 未参与） | — |" % "、".join("`%s`" % e for e in absent))
    return lines


def union_bbox(boxes):
    """多个 bbox 的并集。"""
    boxes = [b for b in boxes if b and len(b) == 4 and b != [0, 0, 0, 0]]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def render_semantic(src, page_no, self_bbox, nb, out_path, page_size=(3507, 2480),
                    pad=60, dpi=300, max_nb=3, tight=False):
    """语义上下文：范围取「本条 + 邻居」的联合 bbox，而不是固定 ±150px。

    ## 为什么改（用户 2026-12-14 实测反馈）

    `G68_L1_I0059` 的 token 是 `1`（焊接三角里的序号），旁边是 `650.6±0.4`。
    旧的固定 ±150px 只裁到 x=1637，而 `650.6±0.4` 的 bbox 右边界是 1695 ——
    **公差被切掉了**，看图的人就看不到"这个 1 其实在三角里、右边跟着一个带公差的尺寸"。

    所以上下文范围必须由**内容**决定：本条 ∪ 邻居，再外扩 pad。

    ## 画框

    红框 = 本条；蓝框 = 旁边的条目，框角写 ID（ASCII，不需要中文字体）。
    tight=True 时只取最近的一个邻居（用于"语义单元"特写）。
    """
    import pymupdf
    from PIL import Image, ImageDraw

    cand = nb[:1] if tight else nb[:max_nb]
    boxes = [self_bbox] + [o.get("bbox") for _, _, o in cand]
    u = union_bbox(boxes)
    if not u:
        return False
    rb = [u[0] - pad, u[1] - pad, u[2] + pad, u[3] + pad]

    doc = pymupdf.open(src)
    if page_no - 1 >= doc.page_count:
        return False
    page = doc[page_no - 1]
    k = 72.0 / 300.0
    rect = pymupdf.Rect(rb[0] * k, rb[1] * k, rb[2] * k, rb[3] * k) & page.rect
    if rect.is_empty:
        return False
    pix = page.get_pixmap(clip=rect, dpi=dpi)
    pix.save(out_path)

    # 换算：契约 px@300 → 裁剪图坐标
    SELF_DPI = 300.0
    x_off, y_off = rb[0], rb[1]
    sc = dpi / SELF_DPI
    try:
        im = Image.open(out_path).convert("RGB")
        dr = ImageDraw.Draw(im)
        def to_img(b):
            return [(b[0] - x_off) * sc, (b[1] - y_off) * sc,
                    (b[2] - x_off) * sc, (b[3] - y_off) * sc]
        # 邻居先画（在本条下面）
        for _, _, o in cand:
            b = o.get("bbox")
            if not b or b == [0, 0, 0, 0]:
                continue
            bb = to_img(b)
            dr.rectangle(bb, outline=(40, 90, 220), width=2)
            dr.text((bb[0] + 2, max(0, bb[1] - 11)), str(o.get("id")), fill=(40, 90, 220))
        # 本条后画（在最上层）
        bb = to_img(self_bbox)
        dr.rectangle(bb, outline=(220, 30, 30), width=3)
        dr.text((bb[0] + 2, max(0, bb[1] - 12)), "THIS", fill=(220, 30, 30))
        im.save(out_path)
    except Exception:
        pass
    return True


def hints(item):
    """看图提示 —— **只写可计算的事实**，不写"这里是什么"。"""
    out = []
    b = item.get("bbox") or [0, 0, 0, 0]
    w, h = max(0, b[2] - b[0]), max(0, b[3] - b[1])
    tok = (item.get("token") or "").strip()
    if b == [0, 0, 0, 0]:
        out.append("**无位置锚**：这条的 bbox 是零框，图上定位不了（可能来自表格/文本块而非图形标注）。")
    else:
        out.append("标注框 %.0f × %.0f px（300dpi 下约 %.1f × %.1f mm）" % (
            w, h, w * 25.4 / 300, h * 25.4 / 300))
        if h > 0 and h <= 22:
            out.append("**字很小**（高 ≤22px ≈ 1.9mm）：`10`/`1O`、`8`/`B`、`0`/`O`、`1`/`l` 在这个尺度下极易混。")
        # 方向要分开说，别把横条写成竖条（第一版写反过：216×52 的横条被写成"竖长条"）。
        if h > 0 and w / h >= 3:
            out.append("**横向长条**（宽 %.0f / 高 %.0f = %.1f）：可能是「数量前缀 + 尺寸 + 公差」"
                       "连在一起的一个标注，注意前缀（如 `4-`/`6-`）是不是数量。" % (w, h, w / h))
        if w > 0 and h / w >= 3:
            out.append("**竖向长条**（高 %.0f / 宽 %.0f = %.1f）：可能是竖排文字，"
                       "读数顺序（从上到下/从左到右）要核对。" % (h, w, h / w))
    if item.get("cell"):
        out.append("**落在表格单元格内**（cell=%s）：表格里的数字可能是序号/数量，不是零件尺寸。" % (
            str(item.get("cell"))[:40]))
    if len(tok) <= 2 and tok.replace(".", "").isdigit():
        out.append("token 只有 %d 个字符的纯数字：图纸上一个孤立数字有多重可能（尺寸/序号/数量）。" % len(tok))
    if item.get("tol_src") and "paired" in str(item.get("tol_src")):
        out.append("**公差是配对来的**（tol_src=%s），不是这个 token 自带的。" % item.get("tol_src"))
    if item.get("superseded_token"):
        out.append("契约取值改过：原文 `%s` → 现 `%s`。" % (item.get("superseded_token"), tok))
    if not out:
        out.append("无特殊形态提示。")
    return out


def write_item_md(path, req, item, ctr, src_path, src_rel, nb):
    tok = item.get("token") or ""
    st = item.get("status")
    dom = item.get("domain")
    b = item.get("bbox") or [0, 0, 0, 0]
    L = []
    L.append("# %s · %s · `%s`" % (req, item.get("id"), tok))
    L.append("")
    L.append("> 需求 `%s` ｜ 契约 `%s` ｜ 状态 **%s** ｜ 域 `%s`" % (
        req, os.path.basename(ctr), st, dom))
    L.append("")
    L.append("## 1. 看图")
    L.append("")
    L.append("| 文件 | 看什么 |")
    L.append("|---|---|")
    L.append("| `00_位置.jpg` | 整页缩略图，**红框**标出这条在哪 |")
    L.append("| `01_裁剪.png` | 该位置原样（300dpi，四周留 20px） |")
    L.append("| `02_放大.png` | 3 倍放大（900dpi，四周留 10px），看清笔画 |")
    L.append("| `03_上下文.png` | **语义上下文**：本条 + 附近最多 3 条的联合范围。"
             "红框=`THIS`（本条），蓝框=旁边的条目（框角标 ID）|")
    L.append("| `04_语义单元.png` | 本条 + 最近那一条的联合特写（600dpi）："
             "用来判断「这个数字是不是被别的标注包着」，例如焊接三角里的序号 |")
    L.append("")
    L.append("位置（第 %d 页）：%s" % (item.get("page") or 1, fmt_mm(b)))
    L.append("原始像素框：`%s`" % b)
    L.append("原始文件：`%s`" % src_rel)
    L.append("")
    L.append("## 2. 各家引擎读的结果")
    L.append("")
    L += votes_table(item)
    L.append("")
    L.append("`sources`（参与这条的引擎）：%s" % (
        "、".join("`%s`" % s for s in (item.get("sources") or [])) or "（空）"))
    L.append("")
    # 聚焦重读 / 符号补齐时的原始输出：这是最直接的"另一家读了什么"的证据，
    # 比 note 里那串拼接字符串更好用，所以单独列。
    srs = item.get("symbol_refill_single") or item.get("symbol_refill")
    if srs:
        L.append("## 2b. 聚焦重读（补符号时的两家原始输出）")
        L.append("")
        L.append("触发原因：`%s` ｜ 补齐的符号：`%s`" % (
            srs.get("reason_code") or srs.get("why") or "—",
            "、".join(srs.get("shapes") or []) or "—"))
        L.append("")
        vv = srs.get("votes") or {}
        if vv:
            L.append("| 引擎 | 原始输出（照抄，未加工） | 读到符号? | 数值一致? |")
            L.append("|---|---|---|---|")
            for eng, r in vv.items():
                if isinstance(r, dict):
                    L.append("| `%s` | %s | %s | %s |" % (
                        eng, str(r.get("text") or "").replace("|", "\\|")[:80],
                        r.get("shape") or "—", "是" if r.get("nom_ok") else "否"))
                else:
                    L.append("| `%s` | %s | — | — |" % (eng, str(r)[:80]))
            L.append("")
        L.append("> 这一栏是**聚焦裁剪后重读**的结果（裁剪方式与主链路不同），"
                 "两边都读到同一个符号才补；单票只留痕不改值。")
        L.append("")
    rep = item.get("repeats") or []
    if rep:
        L.append("## 2c. 同引擎复读（同一处被读了多次）")
        L.append("")
        L.append("| 引擎 | 复读文本 |")
        L.append("|---|---|")
        for r in rep[:6]:
            L.append("| `%s` | `%s` |" % (r.get("engine"), str(r.get("text"))[:60]))
        L.append("")
    L.append("## 3. 契约最终取值")
    L.append("")
    dm = item.get("dimension") or {}
    if dm:
        L.append("```json")
        L.append(json.dumps(dm, ensure_ascii=False, indent=1))
        L.append("```")
    else:
        L.append("（无 dimension 字段）")
    L.append("")
    L.append("## 4. 为什么进待人工")
    L.append("")
    L.append("> %s" % (item.get("note") or "（note 空）").replace("\n", " "))
    L.append("")
    if item.get("l4"):
        L.append("L4 预裁决：")
        L.append("")
        L.append("```json")
        L.append(json.dumps(item["l4"], ensure_ascii=False, indent=1))
        L.append("```")
        L.append("")
    L.append("## 5. 看图时注意（只列可计算的事实，不下结论）")
    L.append("")
    for h in hints(item):
        L.append("- %s" % h)
    L.append("")
    if nb:
        L.append("## 6. 附近还有这些条目（同一契约，%d px 内）" % 250)
        L.append("")
        L.append("| ID | 读数 | 状态 | 域 | 距中心 dx/dy |")
        L.append("|---|---|---|---|---|")
        for dx, dy, o in nb:
            L.append("| %s | `%s` | %s | %s | %s / %s |" % (
                o.get("id"), (o.get("token") or "")[:24], o.get("status"),
                o.get("domain"), dx, dy))
        L.append("")
        L.append("> 核对时留意：这些条目在图上彼此靠近，容易互相干扰（一个数字被拆成两条、"
                 "或公差标到了隔壁）。")
        L.append("")
    open(path, "w", encoding="utf-8").write("\n".join(L) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--limit", type=int, default=0, help="只生成前 N 条（调试用）")
    a = ap.parse_args()

    contracts = load_contracts()
    # 同需求多契约（3 G68 有 L-1/L-2）时，两个契约的条目 ID 各自从 I0001 起，
    # 目录名只用 `<需求短名>_<ID>` 会**互相覆盖**（实测 L-1 的 I0037 被 L-2 的同名条目冲掉，
    # 26 条只剩 16 条）。所以按需求统计契约数，多于一个就加契约 tag。
    from collections import Counter as _C
    _cnt = _C(r for r, _, _ in contracts)
    def ctr_tag(req, ctr):
        if _cnt[req] <= 1:
            return ""
        base = os.path.basename(ctr)
        m = re.search(r"-L-(\d+)$", base)
        if m:
            return "L%s" % m.group(1)
        m2 = re.search(r"页_(\d+)$|_(\d+)$", base)
        if m2:
            return "P%s" % (m2.group(1) or m2.group(2))
        return base[-3:].strip("-_") or "x"
    total = sum(len(d.get("review_queue") or []) for _, _, d in contracts)
    print("待人工合计 %d 条，来自 %d 个契约" % (total, len(contracts)))

    out_root = a.out
    if os.path.isdir(out_root):
        shutil.rmtree(out_root)
    os.makedirs(out_root, exist_ok=True)
    for _, gdir, _ in GROUPS:
        os.makedirs(os.path.join(out_root, gdir), exist_ok=True)
    src_root = os.path.join(out_root, "源文件")
    os.makedirs(src_root, exist_ok=True)

    rows = []
    n = 0
    src_copied = {}
    for req, ctr, doc in contracts:
        rq = doc.get("review_queue") or []
        if not rq:
            continue
        items = doc.get("items") or []
        src = find_source(req, ctr)
        src_rel = "（无原始图）"
        if src:
            # 复制原始文件（自包含）
            dst_dir = os.path.join(src_root, req)
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, os.path.basename(src))
            if dst not in src_copied:
                shutil.copy2(src, dst)
                src_copied[dst] = True
            src_rel = os.path.relpath(dst, out_root).replace("\\", "/")

        # 用契约自带的 page_w/page_h（G68 实测 3509，写死 3507 会让红框偏 ~2px）
        _c0 = ((doc.get("items") or [{}])[0].get("coord") or {})
        page_size = (int(_c0.get("page_w") or 3507), int(_c0.get("page_h") or 2480))
        for it in rq:
            st = it.get("status") or "SINGLE"
            gdir = next((g for s, g, _ in GROUPS if s == st), "09_OTHER")
            os.makedirs(os.path.join(out_root, gdir), exist_ok=True)
            _tg = ctr_tag(req, ctr)
            name = "%s_%s%s" % (SHORT.get(req, req.replace(" ", "")),
                                (_tg + "_") if _tg else "", it.get("id"))
            idir = os.path.join(out_root, gdir, name)
            os.makedirs(idir, exist_ok=True)
            b = it.get("bbox") or [0, 0, 0, 0]
            nb = neighbors(items, b, exclude_id=it.get("id"))
            ok = False
            if src and b != [0, 0, 0, 0]:
                ok |= render_page_with_box(src, it.get("page") or 1, b,
                                           os.path.join(idir, "00_位置.jpg"), page_size)
                ok |= render(src, it.get("page") or 1, b, os.path.join(idir, "01_裁剪.png"),
                             pad_px=20, dpi=300, page_size=page_size)
                ok |= render(src, it.get("page") or 1, b, os.path.join(idir, "02_放大.png"),
                             pad_px=10, dpi=900, page_size=page_size)
                ok |= render_semantic(src, it.get("page") or 1, b, nb,
                                      os.path.join(idir, "03_上下文.png"),
                                      page_size, pad=60, dpi=300, max_nb=3)
                ok |= render_semantic(src, it.get("page") or 1, b, nb,
                                      os.path.join(idir, "04_语义单元.png"),
                                      page_size, pad=40, dpi=600, max_nb=1, tight=True)
            write_item_md(os.path.join(idir, "说明.md"), req, it, ctr, src, src_rel, nb)

            rows.append({
                "需求": req, "契约": os.path.basename(ctr), "ID": it.get("id"),
                "token": it.get("token"), "状态": st, "域": it.get("domain"),
                "bbox": json.dumps(b), "页": it.get("page") or 1,
                "位置mm": fmt_mm(b), "分组": gdir, "子目录": "%s/%s" % (gdir, name),
                "note": (it.get("note") or "")[:120],
                "截图": "有" if ok else "无（缺原始图或零框）",
            })
            n += 1
            if a.limit and n >= a.limit:
                break
        if a.limit and n >= a.limit:
            break

    # 总览 CSV
    csv_path = os.path.join(out_root, "总览.csv")
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    # README
    L = []
    L.append("# 待人工核查包 · %d 条" % len(rows))
    L.append("")
    L.append("> 生成时间 2026-12-14 ｜ 数据源：各需求的 `contract.json` 的 `review_queue`")
    L.append("> **自包含**：原始 PDF/DWG 已复制到 `源文件/`，截图与说明都在各条子目录里。")
    L.append("")
    L.append("## 怎么用")
    L.append("")
    L.append("1. 打开 `总览.csv`（Excel）—— 86 行，可按下拉筛选「状态」「需求」。")
    L.append("2. 挑一条，进它的 `子目录`，按顺序看五张图：")
    L.append("   `00_位置.jpg`（在哪）→ `01_裁剪.png`（原样）→ `02_放大.png`（笔画）"
             "→ `03_上下文.png`（语义上下文）→ `04_语义单元.png`（本条+最近那条的特写）")
    L.append("3. 对照 `说明.md` 第 2 节「各家引擎读的结果」，看是哪家读错、错在哪个字符。")
    L.append("4. 判定写在 `说明.md` 最后或另录表格，**你的判定就是真值**。")
    L.append("")
    L.append("## 分组")
    L.append("")
    L.append("| 目录 | 状态 | 条数 | 含义 |")
    L.append("|---|---|---:|---|")
    for st, gdir, desc in GROUPS:
        c = sum(1 for r in rows if r["状态"] == st)
        L.append("| `%s/` | %s | %d | %s |" % (gdir, st, c, desc))
    L.append("")
    L.append("## 按需求分布")
    L.append("")
    L.append("| 需求 | 条数 |")
    L.append("|---|---:|")
    from collections import Counter
    for k, v in sorted(Counter(r["需求"] for r in rows).items()):
        L.append("| %s | %d |" % (k, v))
    L.append("")
    # 形态统计：让核对的人先知道这批东西长什么样，好排优先级
    L.append("## 这 %d 条长什么样（数据统计，非结论）" % len(rows))
    L.append("")
    _short = sum(1 for r in rows if len((r["token"] or "").strip()) <= 3)
    _pure = sum(1 for r in rows if (r["token"] or "").strip().replace(".", "").isdigit())
    _nobox = sum(1 for r in rows if r["bbox"] == "[0.0, 0.0, 0.0, 0.0]")
    L.append("| 形态 | 条数 | 说明 |")
    L.append("|---|---:|---|")
    L.append("| token ≤ 3 字符 | %d | 短 token：一个数字既可能是尺寸、也可能是序号/数量 |" % _short)
    L.append("| token 是纯数字（无符号无公差） | %d | 这类图上通常只有孤零零一个数，最需要看上下文判断 |" % _pure)
    L.append("| 无位置锚（bbox 全零） | %d | 定位不了，说明这条来自文本块/表格而非图形标注 |" % _nobox)
    L.append("| 有位置锚 | %d | 可按 00~03 四张图核对 |" % (len(rows) - _nobox))
    L.append("")
    # 形态统计：让核对的人先知道这批东西长什么样，好排优先级
    L.append("## 口径说明（重要）")
    L.append("")
    L.append("- bbox 是 **300dpi 页面像素**（A4 = 3507×2480），换算 mm 用 1mm ≈ 11.81px。")
    L.append("- `01_裁剪` / `02_放大` 是**按契约里的 bbox 裁的**，不是人工挑的；bbox 偏了截图就偏，")
    L.append("  这本身也是信息（说明位置锚有问题）。")
    L.append("- `03_上下文` / `04_语义单元` 不再用固定像素范围，而是取**本条 + 附近条目的联合 bbox**：")
    L.append("  固定 ±150px 会把旁边的宽标注切掉（实测 `G68_L1_I0059` 的 `1` 旁边是 `650.6±0.4`，")
    L.append("  bbox 右边界 1695，±150px 只到 1637，公差被切掉）。86 条里有 **43 条**属于这种情况。")
    L.append("- 本包**不含任何判定结论**。`说明.md` 的「看图时注意」只列可计算的事实")
    L.append("  （框多高、是否在表格内、token 几个字符），不猜图里写的是什么。")
    L.append("- 「各家引擎读的结果」原样取自 `votes` 字段；`未读到` 表示该引擎没给出这条的读数。")
    L.append("")
    L.append("## 核完之后")
    L.append("")
    L.append("这个目录是**过程产物**（约 30MB，含原始图副本 + 86×4 张截图），")
    L.append("整改完成后可整体归档或删除；契约里的 `review_queue` 才是长期数据。")
    L.append("")
    open(os.path.join(out_root, "README.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

    print("已生成 %d 条 → %s" % (len(rows), out_root))
    print("总览: %s" % csv_path)
    sizes = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(out_root) for f in fs)
    print("总体积: %.1f MB" % (sizes / 1e6))
    return 0


if __name__ == "__main__":
    sys.exit(main())
