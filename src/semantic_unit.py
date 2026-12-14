# -*- coding: utf-8 -*-
"""语义单元：把「一个标注块」的多条碎片聚成一个完整语义，整体解释。

## 为什么必须这样做（用户 2026-12-14，给了一张实图）

> 「你在解析的时候一定要按完整上下文来看，不要拆得七零八落，否则构不成完整语义。
>  例如这张图真的是个完整语义模块，你可整体看清和语义理解。我担心你拆成非常多的符号后
>  乱了，具体到某个符号时没了上下文就不理解了。只有当看不清的时候才临时截一下识别符号，
>  整体的语义理解必须是完整上下文。」

图上那一个模块：

    8.2 ±0.1x6.2 ±0.1        两个尺寸连写
    ⊞ 0.2Ⓜ CⓂ A              位置度 0.2 最大实体，基准 C@MMC、A
    安装孔，标记为'e'，共7处    作用对象

契约里被拆成 **6 条**（实测 7 H66A三排 I0123/I0123s2/I0124/I0299/I0131/I0138），
而且三条尺寸的 bbox **完全相同**（同一个框被读成三条），两条形位框几乎重合。

逐条看时每条都"上下文不足"→ 全进待人工；整体看时语义清清楚楚。

## 三类碎片（实测）

1. **同框多读**：bbox 完全相同或高度重叠（IoU≥0.5）→ 同一处被读了多次
2. **行内碎片**：`8.2±0.1` 与 `2±0.1`（前者的尾巴被单独切出来）
3. **跨行配套**：尺寸行 + 形位框行（紧贴其下）+ 中文说明行

## 纪律

- **只聚合、只解释，不决策**（不改 status / review_required）
- 单元尺寸有上限：语义单元是「垂直 2~3 行、水平一位」，不是半张图
  （实测纯传递闭包会把 M50 的 66 条连成 1791×338 px 的一大块）
"""
import re

# 单元尺寸上限（px @300dpi）：约 39×22 mm，够装「尺寸+形位框+说明」三行
MAX_W = 460
MAX_H = 260
V_GAP = 15      # 垂直间隙：标注块内行距通常 < 1 行高
H_GAP = 120     # 水平间隙


def _iou(a, b):
    if not a or not b or a == [0, 0, 0, 0] or b == [0, 0, 0, 0]:
        return 0.0
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def _gap(a0, a1, b0, b1):
    if not (a1 < b0 or b1 < a0):
        return 0
    return min(abs(a0 - b1), abs(b0 - a1))


def union_bbox(items):
    bs = [it.get("bbox") for it in items]
    bs = [b for b in bs if b and b != [0, 0, 0, 0]]
    if not bs:
        return [0, 0, 0, 0]
    return [min(b[0] for b in bs), min(b[1] for b in bs),
            max(b[2] for b in bs), max(b[3] for b in bs)]


def build_units(items, v_gap=V_GAP, h_gap=H_GAP, max_w=MAX_W, max_h=MAX_H):
    """把条目聚成语义单元。返回 [{"members": [...], "bbox": [...], "review_ids": [...]}]。

    判据：
      ① bbox 高度重叠（IoU ≥ 0.5）→ 同一处被读成多条，必合并
      ② 垂直间隙 ≤ v_gap 且水平有交集/近邻 → 同一标注块
      ③ **集合级**尺寸上限（两两判断拦不住链式扩张）
    """
    n = len(items)
    parent = list(range(n))
    box = {}
    for i, it in enumerate(items):
        box[i] = list(it.get("bbox") or [0, 0, 0, 0])

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b, force=False):
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        ba, bb = box[ra], box[rb]
        u = [min(ba[0], bb[0]), min(ba[1], bb[1]),
             max(ba[2], bb[2]), max(ba[3], bb[3])]
        # IoU≥0.5 是「同一处被读成多条，**必**合并」——不受尺寸上限约束。
        # 实测 I0013∪I0015 IoU=0.86，合并框高 266 > MAX_H 260 被拒 →
        # 同一条标注的两家读数被拆成两个单元（2026-12-14 用户指出）。
        if not force and ((u[2] - u[0]) > max_w or (u[3] - u[1]) > max_h):
            return
        parent[rb] = ra
        box[ra] = u

    for i in range(n):
        bi = box[i]
        if bi == [0, 0, 0, 0]:
            continue
        for j in range(i + 1, n):
            bj = box[j]
            if bj == [0, 0, 0, 0]:
                continue
            if (items[i].get("page") or 1) != (items[j].get("page") or 1):
                continue
            if _iou(bi, bj) >= 0.5:
                union(i, j, force=True)
                continue
            if _gap(bi[1], bi[3], bj[1], bj[3]) <= v_gap and \
               _gap(bi[0], bi[2], bj[0], bj[2]) <= h_gap:
                union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(items[i])
    out = []
    for g in groups.values():
        # 无效框（全零）不单独成单元，避免噪声
        g2 = [it for it in g if (it.get("bbox") or [0, 0, 0, 0]) != [0, 0, 0, 0]]
        if not g2:
            continue
        out.append({
            "members": g2,
            "bbox": union_bbox(g2),
            "review_ids": [it.get("id") for it in g2 if it.get("review_required")],
        })
    return out


def _dedupe_tokens(toks):
    """去掉被别的 token 包含的碎片：`2±0.1` 是 `8.2±0.1` 的尾巴，丢弃。"""
    toks = [t for t in dict.fromkeys(toks) if t]
    keep = []
    for t in toks:
        if any(t != o and t in o for o in toks):
            continue
        keep.append(t)
    return keep


def explain_unit(unit, kb, read_text=None):
    """对一个语义单元给出完整解释。**不判合格，只说清这是什么。**

    read_text: 语义单元**整体截图**喂 VLM 后得到的读数。给了就用它解释 ——
    这才是「按完整上下文理解」：整体读出来的 `8.2±0.1x6.2±0.1 0.2M C A 安装孔…`
    比拿契约里三条碎片（8.2±0.1 / 2±0.1 / 6.2±0.1）去拼准确得多。

    返回 {kind, explain, dims, frame, target, members, complete, n_fragments, source}
    """
    mem = unit["members"]

    # ---- 优先：用整体读数解释 ----
    if read_text and not re.search(r"没有文字|无文字|没写|无任何", read_text):
        rt = read_text.strip()
        # 注意：**整块读数不走单 token 的职责边界闸**（那条闸对「含汉字/英文长句」
        # 返回「文字/说明」，会把这句整块读数直接拒掉）。
        # 这里的 read 是一句话（如 `8.2 ±0.1x6.2±0.1 0.2M C A 安装孔…`），
        # 本来就该按整体语义解释。所以 kb.explain(rt) 只取它的 frame（若恰好是
        # 纯符号串），结构主要靠 parse_frame_loose。
        try:
            from kb.semantic import parse_frame_loose
            loose = parse_frame_loose(rt)
        except Exception:
            loose = None
        r = kb.explain(rt, item=None)
        frame_rt = (r.get("frame") or None) or loose
        # 抽尺寸前先剥掉「共 N 处 / 标记为 x / 数量」这类不是尺寸的片段，
        # 否则 `共7处` 里的 7 会被当成尺寸（实测用户那张图就多出一个 × 7）
        rt_clean = re.sub(r"共\s*\d+\s*[处个件]", " ", rt)
        rt_clean = re.sub(r"标记为\s*[‘'\"”]?\w[’'\"”]?", " ", rt_clean)
        rt_clean = re.sub(r"[\u4e00-\u9fff]{2,}", " ", rt_clean)
        # 从读数里抽尺寸（连着公差/符号的数值段）与中文说明
        dims_rt = re.findall(
            r"[⌀∅φΦØR]?\s*\d+(?:\.\d+)?(?:\s*[±]\s*\d+(?:\.\d+)?|"
            r"\s*\+\s*\d+(?:\.\d+)?\s*[/^]?\s*-?\s*\d+(?:\.\d+)?)?", rt_clean)
        dims_rt = [d.strip() for d in dims_rt if re.search(r"\d", d)]
        # 排掉「共N处/标记…共7处」里的数量、以及形位框的公差值
        frame_rt = ((r.get("frame") if (r.get("frame") or {}).get("value") else None)
                    or loose)
        fv = ((frame_rt or {}).get("value") or "").strip()
        dims_rt = [d for d in dims_rt
                   if not re.search(r"[\u4e00-\u9fff]", d) and d.strip() != fv]
        txt_rt = re.search(r"([\u4e00-\u9fff][\u4e00-\u9fff，,、'’\w]{3,30})", rt)
        parts = []
        if dims_rt:
            parts.append("尺寸 " + " × ".join(dict.fromkeys(dims_rt[:4])))
        if frame_rt and frame_rt.get("value"):
            ds = []
            for d in frame_rt.get("datums") or []:
                ds.append(d["letter"] + ("@" + {"M": "最大实体", "L": "最小实体",
                                                "R": "可逆要求"}[d["mod"]] if d["mod"] else ""))
            parts.append("形位公差 %s%s%s" % (
                "Ø" if frame_rt.get("cylindrical") else "", frame_rt["value"],
                "，基准 " + "、".join(ds) if ds else ""))
        if txt_rt:
            parts.append("作用/说明「%s」" % txt_rt.group(1)[:30])
        return {
            "kind": "整体读出" + ("（含形位框）" if frame_rt else ""),
            "explain": "；".join(parts) if parts else (r.get("explain") or rt[:50]),
            "desc": kb.describe(rt) if hasattr(kb, "describe") else "",
            "dims": dims_rt, "frame": frame_rt,
            "target": txt_rt.group(1)[:30] if txt_rt else None,
            "members": [it.get("id") for it in mem],
            "complete": bool(dims_rt or frame_rt),
            "n_fragments": max(0, len(mem) - len(dims_rt)),
            "source": "unit_read",
        }

    # 表格/标题栏：成员多（>8）或多数带 cell 标记。
    # 实测 8 557 的标题栏被聚成 14/20/24 条，解释成「尺寸 ±0.4 × ±0.2 × ±0.5…」——
    # 那是公差表的各行，不是零件尺寸。表格要按表格说，不能拼成尺寸。
    n_cell = sum(1 for it in mem if it.get("cell"))
    if len(mem) > 8 or (n_cell and n_cell >= len(mem) * 0.5):
        keys = [t for t in ((it.get("token") or "").strip() for it in mem)
                if t and len(t) <= 14]
        return {"kind": "表格/标题栏",
                "explain": "表格块（%d 格）：%s%s" % (
                    len(mem), "、".join(keys[:6]),
                    "…" if len(keys) > 6 else ""),
                "dims": [], "frame": None, "target": None,
                "members": [it.get("id") for it in mem],
                "complete": False, "n_fragments": 0, "source": "table"}

    # ---- 文字层碎片拼接：`310.2`（dimension）与 `±0.2`（tolerance）是同一条标注 ----
    # PDF 文本层把一条标注拆成多个 text object（实测 Blanc：I0002=310.2、I0004=±0.2，
    # x 相距 149px 紧邻）。这类必须配对，否则会输出 `尺寸 310.2 × ±0.2` 这种错话。
    _dims = [it for it in mem if (it.get("domain") or "") == "dimension"]
    _tols = [it for it in mem if (it.get("domain") or "") == "tolerance"]
    _pairs = {}
    for t in _tols:
        tb = t.get("bbox") or [0, 0, 0, 0]
        best, bd = None, 1e9
        for dm in _dims:
            db = dm.get("bbox") or [0, 0, 0, 0]
            if db == [0, 0, 0, 0] or tb == [0, 0, 0, 0]:
                continue
            d = abs(db[0] - tb[2]) + abs(db[1] - tb[1])          # 公差通常在尺寸右侧
            if d < bd:
                bd, best = d, dm
        if best is not None and bd <= 400:
            _pairs.setdefault(best.get("id"), []).append(t.get("token") or "")

    dims, forms, texts, others = [], [], [], []
    for it in mem:
        tok = (it.get("token") or "").strip()
        dom = it.get("domain") or ""
        sem = kb.explain(tok, item=it) if tok else {}
        k = sem.get("kind") or ""
        # 记 x 起点，用于按图上从左到右排序
        x0 = (it.get("bbox") or [0, 0, 0, 0])[0]
        if k in ("带公差的尺寸", "带数量前缀的尺寸", "孤立数字", "倒角标注", "半径标注"):
            dims.append((x0, tok))
        elif k.startswith("形位公差"):
            forms.append({"token": tok, "frame": sem.get("frame")})
        elif dom == "text" or re.search(r"[\u4e00-\u9fff]{2,}", tok):
            texts.append(tok)
        else:
            others.append(tok)

    dims = [t for _x, t in sorted(dims, key=lambda z: z[0])]     # 图上从左到右
    dims = _dedupe_tokens(dims)
    if _pairs:
        # 有配对的尺寸 → 输出合并后的 `310.2±0.2`，且**不再输出裸的 310.2**
        merged, consumed = [], set()
        for dm in _dims:
            tok_ = (dm.get("token") or "").strip()
            tl = _pairs.get(dm.get("id")) or []
            if not tl:
                continue
            merged.append(tok_ + "".join(tl))
            consumed.add(tok_)
        # 公差 token 本身不该单独出现
        consumed |= {t.get("token") or "" for t in _tols}
        dims = merged + [d for d in dims if d not in consumed]

    # 形位框：同一框常有多条读法（`⊕0.2 A` 与 `0.2MCMA`）。
    # 取公差值最全的一条，**基准从所有读法里并集补全**（缺 M 标注的用带 M 的那份）。
    frame = None
    base = None
    all_d = {}
    for f in forms:
        fr = f.get("frame") or {}
        if not fr:
            continue
        if fr.get("value") and (base is None or len(fr.get("datums") or []) >
                                len(base.get("datums") or [])):
            base = fr
        for d in fr.get("datums") or []:
            key = d["letter"]
            if key not in all_d or (d.get("mod") and not all_d[key].get("mod")):
                all_d[key] = d
    if base:
        frame = dict(base)
        if all_d:
            # 保持原有顺序，用并集里的 mod 补全
            frame["datums"] = [all_d.get(d["letter"], d) for d in (base.get("datums") or [])] \
                or list(all_d.values())

    n_frag = len(mem) - (len(dims) + (1 if frame else 0) + len(texts))

    if len(mem) == 1:
        sem = kb.explain((mem[0].get("token") or ""), item=mem[0])
        return {"kind": sem.get("kind"), "explain": sem.get("explain"),
                "dims": dims, "frame": frame, "target": None,
                "members": [it.get("id") for it in mem], "complete": False,
                "n_fragments": 0, "source": "item"}

    parts = []
    if dims:
        parts.append("尺寸 " + " × ".join(dims) if len(dims) > 1 else "尺寸 " + dims[0])
    if frame and frame.get("value"):
        ds = []
        for d in frame.get("datums") or []:
            ds.append(d["letter"] + ("@" + {"M": "最大实体", "L": "最小实体",
                                            "R": "可逆要求"}[d["mod"]] if d["mod"] else ""))
        s = "位置/形位公差 %s%s" % ("Ø" if frame.get("cylindrical") else "", frame["value"])
        if ds:
            s += "，基准 " + "、".join(ds)
        parts.append(s)
    if others:
        # 同框的其他读法/残片：不硬解析，原样列出（拼错不如不拼）
        seen_o = [o for o in dict.fromkeys(others) if o and len(o) <= 16]
        if seen_o:
            parts.append("同处另有「%s」" % "、".join(seen_o[:3]))
    if texts:
        parts.append("作用于「%s」" % texts[0][:40])

    kind = "标注块"
    if dims and frame:
        kind = "尺寸+形位公差标注块"
    elif frame:
        kind = "形位公差标注块"
    elif dims:
        kind = "尺寸标注块"
    elif texts:
        kind = "文字块"

    return {
        "kind": kind,
        "explain": "；".join(parts) if parts else "（未从成员中拼出语义）",
        "dims": dims, "frame": frame,
        "target": texts[0] if texts else None,
        "members": [it.get("id") for it in mem],
        "complete": bool(dims or frame),
        "n_fragments": max(0, n_frag),
        "source": "members",
    }
