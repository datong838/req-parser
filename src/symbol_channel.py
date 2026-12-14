# -*- coding: utf-8 -*-
"""symbol_channel.py — 图形符号通道（形位公差框 / 焊接符号三角）。

## 为什么需要独立通道

M50 p1 实测（2026-12-08）：7 处形位公差框，OCR 只读到 4 处的 `⊕`，
另外 3 处**符号格整个丢了**（`⊕Ø0.4 A B C` 只剩裸 `0.4`）。
而图上这三处的框**完整、清晰、结构规整**：

```
┌───┬───────┬───┬───┬───┐
│ ⊕ │ Ø0.4  │ A │ B │ C │
└───┴───────┴───┴───┴───┘
```

所以不靠"OCR 顺手读到"，改为**按框线切格 + 逐格分类**：
1. 框：矩形轮廓（长宽比 2.2~14）+ 内部 ≥2 条竖分隔线；
2. 符号格：几何特征分类（圆+十字=⊕、双圆=◎、横竖=⊥、平行线=∥、平行四边形=▱）；
3. 数值/基准格：det-free rec（`prim_container._rec_batch`）。

符号不用 OCR，是因为 rec 模型没见过"⊕ 这个字"——它会给 `Φ`/`4`/`0`（实测）。

## 边界

- 只处理**轴对齐的水平框**（图上形位框都是水平的；竖排框未覆盖）；
- 符号分类只做 GB/T 1182 的常见几种，未知形状记 `?` 不猜；
- 输出**不改动已有条目**，由调用方决定怎么合并（避免二次污染）。
"""
import math
import os
import re
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 符号 → 名称。**单一数据源是国标知识库**（docs/04-国标知识库/symbols.json）。
# 2026-12-14 之前这里自己维护 12 个，与知识库有 3 处冲突，其中 `▱` 是错的
# （写成"面轮廓"，国标 GB/T 1182 表1 第2条是平面度）。用户定调：
# 「知识库做成原子化服务，应用在链路各层；即使是文字和矢量解析出的东西也需要语义理解」。
#
# 内置表只作**兜底**（知识库文件缺失时链路不停摆），且必须是知识库的子集。
_SYMBOLS_FALLBACK = {
    "⊕": "位置度", "⌖": "位置度", "◎": "同心度", "⊥": "垂直度",
    "∥": "平行度", "∠": "倾斜度", "⌓": "面轮廓度", "▱": "平面度",
    "○": "圆度", "⌭": "圆柱度", "⏥": "平面度", "↗": "圆跳动",
}

# 这些"符号"是 OCR 对线型的近似写法，**必须排除**，否则会吞掉真数值：
#   `—`(U+2014 em dash) / `－`(U+FF0D 全角连字符) 是直线度 `⏤` 的近似，
#   但 `5—0.2`、`5－0.2` 里的就是减号；`//` 是平行度近似，也可能是路径分隔。
# 判据：单字符、非 ASCII、且不在连接符集合里。
_CONNECTOR_LIKE = set("—–－~～_/\\|ー−")
_MULTICHAR_OK = False      # 多字符别名（`//`）一律不收


def _load_symbols():
    """从知识库取形位符号；失败回退内置表。

    ## 跨域符号要剔除

    `⌒` 在知识库里既属 `arc_length`（弧长，尺寸域）又属 `gt_profile_line_*`
    （线轮廓度，形位域）；`∠` 既属 `slope`（斜度）又属 `gt_angularity`（倾斜度）。
    这类字符**单凭字形分不出是形位框还是尺寸标注**，收进来会让
    `⌒50`（弧长）被当成形位框。所以：只收「不在其他域出现过」的符号。

    （正确做法本应按上下文判 —— 那是 semantic_unit 的事，本层只做字形分类。）
    """
    syms = dict(_SYMBOLS_FALLBACK)
    try:
        from kb import get_kb
        K = get_kb()
        # 其他域用到的字符：这些字符出现时不能光看字形就判形位
        other_chars = set()
        for dom in ("dimension", "surface_texture", "element_id", "modifier",
                    "reference", "thread", "conventional"):
            for s in K.symbols(dom):
                for k in [s.get("canonical")] + list(s.get("aliases") or []):
                    if k and len(k) == 1:
                        other_chars.add(k)
        for s in K.symbols("geometric_tolerance"):
            cn = s.get("cn_name")
            if not cn:
                continue
            for k in [s.get("canonical")] + list(s.get("aliases") or []):
                if not k or len(k) != 1:
                    continue
                if k.isascii() or k in _CONNECTOR_LIKE:
                    continue
                if k in other_chars and k not in _SYMBOLS_FALLBACK:
                    continue          # 跨域符号：本层不认，交给语义层按上下文判
                syms.setdefault(k, cn)
    except Exception:
        pass
    return syms


SYMBOLS = _load_symbols()
UNKNOWN = "?"


# 材料条件（实体要求）的写法 → 单字母代号。
# 依据 GB/T 1182-2018 表3（实体状态）→ GB/T 16671。图上三种写法都常见：
#   ① 圈字母 `Ⓜ` ② 括号 `(M)` ③ 裸字母 `M`
# 2026-12-14 之前这里只认 M（`("(M)" in t) or ("Ⓜ" in t)`），
# `(L)` 最小实体、`(R)` 可逆要求会被当成基准字母 L/R —— 而 L/R 恰好也是合法基准字母，
# 所以读出来"看着像对的"，实际把材料条件丢了。现在统一从知识库取。
def _load_modifiers():
    """{写法: 'M'|'L'|'R'}，从知识库 modifier 域构建；失败用内置三项。"""
    out = {"M": "M", "(M)": "M", "Ⓜ": "M",
           "L": "L", "(L)": "L", "Ⓛ": "L",
           "R": "R", "(R)": "R", "Ⓡ": "R"}
    try:
        from kb import get_kb
        K = get_kb()
        code = {"mod_mmc": "M", "mod_lmc": "L", "mod_rfs": "R"}
        got = {}
        for s in K.symbols("modifier"):
            c = code.get(s.get("key"))
            if not c:
                continue
            for k in [s.get("canonical")] + list(s.get("aliases") or []):
                if k:
                    got[str(k).strip().upper() if str(k).isascii() else str(k).strip()] = c
        if got:
            out.update(got)
    except Exception:
        pass
    return out


MODIFIERS = _load_modifiers()


def _mod_of(seg):
    """一格文字里的材料条件代号：'M' / 'L' / 'R' / None。

    兼容 `B(M)`（字母+材料条件连写）、`Ⓜ`（独立一圈）、`(M)`、`M`。
    """
    s = (seg or "").strip()
    if not s:
        return None
    if s.upper() in MODIFIERS:
        return MODIFIERS[s.upper()]
    # `B(M)` / `BⓂ`：取括号/圈里的
    m = re.search(r"[（(]\s*([MLRml])\s*[)）]", s)
    if m:
        return m.group(1).upper()
    for ch, code in (("Ⓜ", "M"), ("Ⓛ", "L"), ("Ⓡ", "R")):
        if ch in s:
            return code
    return None


# ---------------------------------------------------------------- 几何工具

def _rects(bw, min_w=24, max_w=460, min_h=16, max_h=92):
    """候选形位框（矩形轮廓，长宽比 2.2~14，填充率高 → 是框线不是图形）。"""
    cnts, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        if not (min_w <= w <= max_w and min_h <= h <= max_h):
            continue
        ar = w / float(h)
        # 单格可能是近正方形（符号格 54×49），所以 ar 下限放到 0.45；
        # 一个整体框（未分格）ar 通常 2.2~14，两种都要能进来（M50 实测）。
        if not (0.45 <= ar <= 14):
            continue
        peri = cv2.arcLength(c, True)
        if peri < 100:
            continue
        ap = cv2.approxPolyDP(c, 0.03 * peri, True)
        if len(ap) != 4:
            continue
        if cv2.contourArea(c) / float(w * h) < 0.85:
            continue
        out.append((x, y, w, h))
    # 同一框被内外轮廓各报一次 → 去重（保留外层）
    out.sort(key=lambda t: -t[2] * t[3])
    keep = []
    for x, y, w, h in out:
        if any(abs(x - k[0]) < 6 and abs(y - k[1]) < 6 and abs(w - k[2]) < 8 for k in keep):
            continue
        keep.append((x, y, w, h))
    return keep


def _vlines(bw, x, y, w, h, min_ratio=0.72):
    """框内竖分隔线的 x 位置（框内坐标）。

    只统计**框内**（去掉上下 3px 的框线），列墨迹占比 ≥ min_ratio 即视为分隔线。
    """
    y0, y1 = y + 3, y + h - 3
    x0, x1 = x + 2, x + w - 2
    if y1 <= y0 or x1 <= x0:
        return []
    sub = bw[y0:y1, x0:x1]
    col = (sub > 0).mean(axis=0)
    hits = [i for i, v in enumerate(col) if v >= min_ratio]
    # 合并相邻列（线宽 2~3px）
    groups = []
    for i in hits:
        if groups and i - groups[-1][-1] <= 2:
            groups[-1].append(i)
        else:
            groups.append([i])
    return [int(np.mean(g)) + x0 for g in groups]


def _is_box(bw, x, y, w, h, min_cells=3):
    """是不是形位框：内部竖线把框切成 ≥3 格（符号|数值|基准…）。

    普通表格格（如标题栏）也有竖线，但格高会超过 76px（已被 _rects 挡住）
    或格数极多；形位框的特征是"3~6 格、高度等于字高"。
    """
    vl = _vlines(bw, x, y, w, h)
    return len(vl) >= min_cells - 1, vl


def _rows(rects, y_tol=8, h_tol=6, gap_max=8):
    """把相邻的矩形格聚成"框行"。

    M50 实测：形位框在 findContours 里是**每格一个矩形**（符号格 54×49、
    数值格 88×49、基准格 39×49），不是一个整体大矩形。所以要按
    "y 对齐 + 高度一致 + x 相邻"聚成一行，这一行才是一个形位框。
    """
    rects = sorted(rects, key=lambda t: (t[1], t[0]))
    rows = []
    for x, y, w, h in rects:
        placed = False
        for r in rows:
            _, ry, rh, cells = r
            if abs(y - ry) <= y_tol and abs(h - rh) <= h_tol:
                cells.append((x, y, w, h))
                placed = True
                break
        if not placed:
            rows.append([x, y, h, [(x, y, w, h)]])
    out = []
    for _x, y, h, cells in rows:
        cells.sort(key=lambda t: t[0])
        chain = []
        for c in cells:
            if chain and c[0] - (chain[-1][0] + chain[-1][2]) > gap_max:
                out.append(chain)
                chain = []
            chain.append(c)
        if chain:
            out.append(chain)
    # 允许 2 格：`▱|0.5`（面轮廓，无基准）就是两格。
    # read_page 里还有 `2<=len<=7` + `require_symbol` 两道闸，不会放进普通表格。
    return [c for c in out if len(c) >= 2]


# ---------------------------------------------------------------- 符号分类

def _circle_score(c):
    """圆度：4πA/P²。正圆=1，正方形≈0.79，细长形 → 0。"""
    a = cv2.contourArea(c)
    p = cv2.arcLength(c, True)
    if p <= 0 or a <= 0:
        return 0.0
    return 4.0 * math.pi * a / (p * p)


def _lines(bw_cell, min_len_ratio=0.30):
    """格内的直线（归一成 (角度, 长度, 中点)）。

    ratio 取 0.30 而不是 0.55：形位符号的十字线被圆切成两段，每段只有
    30~37px（格高 49px），用 0.55 阈值时**一条都检不到**（M50 实测），
    于是 ⊕ 一路掉到"无圆→看线→⊥"的兜底分支。
    """
    h, w = bw_cell.shape
    L = int(max(10, min(h, w) * min_len_ratio))
    ls = cv2.HoughLinesP(bw_cell, 1, np.pi / 180, threshold=max(10, L // 2),
                         minLineLength=L, maxLineGap=5)
    out = []
    if ls is None:
        return out
    # 兼容 cv2 4.x（返回 (N,1,4)）与 5.x（返回 (N,4)）：统一成 (N,4) 再解包。
    # 2026-12-09 环境升级到 Python3.13+cv2 5.1 后，`l[0]` 变成了 int32 而非 [x1,y1,x2,y2]。
    for x1, y1, x2, y2 in np.asarray(ls).reshape(-1, 4):
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180
        ln = math.hypot(x2 - x1, y2 - y1)
        out.append((round(ang, 1), round(ln, 1), ((x1 + x2) // 2, (y1 + y2) // 2)))
    return out


def _hough_circles(bw_cell):
    """格内的圆（霍夫），返回 [(cx,cy,r)]。

    为什么不用轮廓圆度：`⊕` 的十字线把圆切成 4 段弧，**没有任何一个闭合圆轮廓**，
    按 4πA/P² 算全是低分（M50 实测 7 个 ⊕ 全被判成 ▱）。霍夫圆对"被切开的圆"仍然有效。
    """
    h, w = bw_cell.shape
    if h < 14 or w < 14:
        return []
    blur = cv2.GaussianBlur(bw_cell, (3, 3), 0)
    cs = cv2.HoughCircles(blur, cv2.HOUGH_GRADIENT, dp=1.0,
                          minDist=max(8, h // 2), param1=70, param2=17,
                          minRadius=int(h * 0.20), maxRadius=int(h * 0.62))
    if cs is None:
        return []
    return [(float(c[0]), float(c[1]), float(c[2])) for c in cs[0]]


def _double_circle(cs):
    """cs: [(cx,cy,r)] → 是否真的是"两个同心圆"。

    同一圆的粗线会被检出内外两个轮廓/霍夫圆（r 差 1~2px），
    按"数量≥2"判会把单圆 ○ 误判成 ◎（单测实测 2 例）。
    真双圆（同轴度）半径比 0.28~0.75 且同心。
    """
    for i in range(len(cs)):
        for j in range(i + 1, len(cs)):
            x1, y1, r1 = cs[i]
            x2, y2, r2 = cs[j]
            rs, rl = min(r1, r2), max(r1, r2)
            if rl <= 0:
                continue
            if not (0.28 <= rs / rl <= 0.75):
                continue
            if ((x1 - x2) ** 2 + (y1 - y2) ** 2) ** 0.5 > 0.30 * rl:
                continue
            return True
    return False


def classify_cell(bw_cell):
    """一个格子里的符号是什么。返回 (符号, 置信提示)。

    判据顺序（先具体后笼统）：
      双圆 → ◎；圆+十字 → ⊕；仅圆 → ○；
      横+竖（无圆）→ ⊥；两条近平行线 → ∥；两线成角 → ∠；
      4 边形且含斜边 → ▱（面轮廓）；否则 ?
    """
    h, w = bw_cell.shape
    if h < 8 or w < 8:
        return UNKNOWN, "cell_too_small"
    inner = bw_cell.copy()
    # 去掉格线（四周 3px）
    inner[:3, :] = 0
    inner[-3:, :] = 0
    inner[:, :3] = 0
    inner[:, -3:] = 0
    ink = int((inner > 0).sum())
    if ink < 20:
        return UNKNOWN, "empty"

    cnts, hier = cv2.findContours(inner, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    circles = []
    polys = []
    for i, c in enumerate(cnts):
        a = cv2.contourArea(c)
        if a < 25:
            continue
        x, y, cw, ch = cv2.boundingRect(c)
        ar = cw / float(max(1, ch))
        cs = _circle_score(c)
        peri = cv2.arcLength(c, True)
        ap = cv2.approxPolyDP(c, 0.035 * peri, True)
        # 圆：圆度高 + 近似正方形 + 尺寸接近格高
        # 圆必须多边近似（≥6 点）：菱形/正方形的 4πA/P² 也接近 0.79，
        # 光看圆度会把 ▱ 认成圆（单测实测）。再看内圆的门槛放到 0.25h，
        # 否则同轴度的内圆（直径 14px / 格高 49px）被滤掉，◎ 判不出来。
        if cs >= 0.62 and 0.7 <= ar <= 1.42 and ch >= h * 0.25 and len(ap) >= 6:
            circles.append((a, cs, x, y, cw, ch))
        elif 3 <= len(ap) <= 6 and a > h * h * 0.06:
            polys.append((a, len(ap), ap, cw, ch))

    lines = _lines(inner)
    horiz = [l for l in lines if l[0] <= 12 or l[0] >= 168]
    vert = [l for l in lines if 78 <= l[0] <= 102]
    diag = [l for l in lines if 12 < l[0] < 78 or 102 < l[0] < 168]

    if len(circles) >= 2:
        _cs = [(c[2] + c[4] / 2.0, c[3] + c[5] / 2.0, c[4] / 2.0) for c in circles]
        if _double_circle(_cs):
            return "◎", "two_circles"
    if circles:
        big = max(circles, key=lambda t: t[0])
        cx, cy = big[2] + big[4] / 2.0, big[3] + big[5] / 2.0
        # 十字：一条横线 + 一条竖线，且中点落在圆内
        def _through(ls, need=0.55):
            # 必须"中点落在圆内 + 长度够"：圆弧的两侧会被 HoughLinesP 切成短线段，
            # 只按"中点位置"判会把 ○/◎ 误判成 ⊕/⌖（单测实测）。
            # need 取 0.55×格短边（≈27px）：真实图上十字被圆切成 30~37px，
            # 取 0.72（35px）会让 5/7 的 ⊕ 掉成 ⌖（M50 实图实测）。
            for _a, ln, (mx, my) in ls:
                if ln < need * max(1.0, min(w, h)):
                    continue
                if (mx - cx) ** 2 + (my - cy) ** 2 <= (big[4] / 2.0 + 5) ** 2:
                    return True
            return False
        if _through(horiz) and _through(vert):
            return "⊕", "circle+cross"
        if _through(horiz) or _through(vert):
            return "⌖", "circle+one_line"
        # 半圆（面轮廓/线轮廓）：轮廓高度明显小于宽
        if big[5] < big[4] * 0.72:
            return "⌓", "arc"
        return "○", "circle"

    # 平行四边形优先：4 边、≥2 条斜边、无贯穿横竖线 → ▱（面轮廓）
    # 放在霍夫之前，因为平行四边形会被霍夫误检成"两个圆"（单测实测）。
    if polys:
        a, k, ap, cw, ch = max(polys, key=lambda t: t[0])
        if k == 4 and not (horiz and vert):
            pts = ap.reshape(-1, 2).astype(float)
            angs = [round(math.degrees(math.atan2(*(pts[(i + 1) % 4] - pts[i])[::1])) % 180, 1)
                    for i in range(4)]
            n_diag = sum(1 for x in angs if 12 < x < 78 or 102 < x < 168)
            if n_diag >= 2:
                return "▱", "parallelogram"

    # 轮廓没找到圆时，用霍夫圆再判一次（⊕ 的圆被十字切开，轮廓法必失败）
    hc = _hough_circles(inner)
    if hc:
        cx, cy, r = max(hc, key=lambda t: t[2])
        def _through2(ls, need=0.55):
            for _a, ln, (mx, my) in ls:
                if ln < need * max(1.0, min(w, h)):
                    continue
                if (mx - cx) ** 2 + (my - cy) ** 2 <= (r + 6) ** 2:
                    return True
            return False
        if _through2(horiz) and _through2(vert):
            return "⊕", "hough_circle+cross"
        if _double_circle(hc):
            return "◎", "hough_two_circles"
        if _through2(horiz) or _through2(vert):
            return "⌖", "hough_circle+line"
        return "○", "hough_circle"

    # 无圆：看线
    if horiz and vert:
        return "⊥", "h+v"
    if len(diag) >= 2:
        a1, a2 = diag[0][0], diag[1][0]
        d = abs(a1 - a2)
        if d < 15 or d > 165:
            return "∥", "parallel"
        return "∠", "angle"
    if len(horiz) >= 2:
        return "⏥", "two_horizontal"
    if len(vert) >= 2:
        return "∥", "two_vertical"
    # 多边形：4 边且含斜边 → 平行四边形（面轮廓）
    if polys:
        a, k, ap, cw, ch = max(polys, key=lambda t: t[0])
        if k == 4:
            pts = ap.reshape(-1, 2).astype(float)
            edges = [pts[(i + 1) % 4] - pts[i] for i in range(4)]
            angs = [round(math.degrees(math.atan2(e[1], e[0])) % 180, 1) for e in edges]
            has_diag = any(12 < x < 78 or 102 < x < 168 for x in angs)
            # 必须有 2 条以上斜边，且没有贯穿的横/竖长线：
            # `⊕` 被十字切开时，4 段弧各自是"4 边形含斜边"，会被误判成 ▱（M50 实测）
            n_diag = sum(1 for x in angs if 12 < x < 78 or 102 < x < 168)
            if has_diag and n_diag >= 2 and not (horiz and vert):
                return "▱", "parallelogram"
            return UNKNOWN, "rect_inside"
        if k == 3:
            return UNKNOWN, "triangle_inside"
    return UNKNOWN, "unclassified"


# ---------------------------------------------------------------- 读整框

def _crop(gray, x0, y0, x1, y1, pad=2):
    H, W = gray.shape
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(W, int(x1)), min(H, int(y1))
    return gray[y0:y1, x0:x1]


def read_box(gray, bw, box, rec=None):
    """读一个形位框：切格 → 分类/识别 → 组装文本。

    返回 {"bbox","symbol","cells","value","datums","mmc","text","conf"}
    """
    x, y, w, h = box
    vl = _vlines(bw, x, y, w, h)
    xs = [x] + vl + [x + w]
    xs = sorted(set(int(v) for v in xs))
    cells = []
    for i in range(len(xs) - 1):
        cx0, cx1 = xs[i] + 2, xs[i + 1] - 2
        if cx1 - cx0 < 6:
            continue
        cells.append((cx0, cx1))
    if len(cells) < 2:
        return None

    out = {"bbox": [x, y, x + w, y + h], "symbol": UNKNOWN, "why": "",
           "cells": [], "value": None, "datums": [], "mmc": [], "text": ""}

    # 第 1 格：符号（几何分类，不走 OCR）
    c0 = cells[0]
    sub_bw = bw[y + 2:y + h - 2, c0[0]:c0[1]]
    sym, why = classify_cell(sub_bw)
    out["symbol"] = sym
    out["why"] = why
    out["cells"].append({"role": "symbol", "text": sym, "bbox": [c0[0], y, c0[1], y + h]})

    # 其余格：rec（数值格 + 基准字母格）
    imgs, metas = [], []
    for k, (cx0, cx1) in enumerate(cells[1:], start=1):
        g = _crop(gray, cx0, y + 1, cx1, y + h - 1, pad=1)
        if g.size == 0:
            continue
        g = cv2.resize(g, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
        g = cv2.copyMakeBorder(g, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255)
        imgs.append((255 - g, "cell%d" % k))     # rec 要黑底白字
        metas.append((k, cx0, cx1))
    texts = []
    if imgs and rec is not None:
        texts = rec(imgs, k=3.0)
    for (k, cx0, cx1), (txt, conf) in zip(metas, texts or [("", 0.0)] * len(metas)):
        t = (txt or "").strip()
        out["cells"].append({"role": "value" if k == 1 else "datum",
                             "text": t, "conf": round(float(conf), 3),
                             "bbox": [cx0, y, cx1, y + h]})
        if k == 1:
            out["value"] = t
        elif t:
            # 基准字母：`A` / `B(M)` / `CM` / `BM` 这类
            for ch in t.upper():
                if "A" <= ch <= "Z":
                    out["datums"].append(ch)
                    out["mmc"].append("(M)" in t or "Ⓜ" in t)

    # 组装文本：`⊕Ø0.4 A B C(M)`
    parts = []
    if out["value"]:
        parts.append(out["value"])
    for d, m in zip(out["datums"], out["mmc"]):
        parts.append(d + ("(M)" if m else ""))
    out["text"] = (sym if sym != UNKNOWN else "") + "".join(parts[:1]) + \
                  (" " + " ".join(parts[1:]) if len(parts) > 1 else "")
    return out


def read_row(gray, bw, cells, rec=None):
    """读一行形位框（cells 是按 x 排好的格子矩形）。"""
    x0 = cells[0][0]
    y0 = min(c[1] for c in cells)
    x1 = max(c[0] + c[2] for c in cells)
    y1 = max(c[1] + c[3] for c in cells)
    out = {"bbox": [x0, y0, x1, y1], "symbol": UNKNOWN, "why": "",
           "cells": [], "value": None, "datums": [], "mmc": [], "text": "",
           "n_cells": len(cells)}
    # 第 1 格：符号（几何分类，不走 OCR）
    sx, sy, sw, sh = cells[0]
    sym, why = classify_cell(bw[sy:sy + sh, sx:sx + sw])
    out["symbol"] = sym
    out["why"] = why
    out["cells"].append({"role": "symbol", "text": sym, "bbox": [sx, sy, sx + sw, sy + sh]})

    imgs, metas = [], []
    for k, (cx, cy, cw, ch) in enumerate(cells[1:], start=1):
        g = _crop(gray, cx + 2, cy + 2, cx + cw - 2, cy + ch - 2, pad=0)
        if g.size == 0 or g.shape[0] < 6 or g.shape[1] < 4:
            continue
        g = cv2.resize(g, None, fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)
        g = cv2.copyMakeBorder(g, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
        imgs.append((255 - g, "cell%d" % k))     # rec 要黑底白字
        metas.append((k, cx, cy, cw, ch))
    texts = []
    if imgs and rec is not None:
        texts = rec(imgs, k=3.0)
    for (k, cx, cy, cw, ch), (txt, conf) in zip(metas, texts or [("", 0.0)] * len(metas)):
        t = (txt or "").strip()
        out["cells"].append({"role": "value" if k == 1 else "datum",
                             "text": t, "conf": round(float(conf), 3),
                             "bbox": [cx, cy, cx + cw, cy + ch]})
        if k == 1:
            out["value"] = t
        elif t:
            for chx in t.upper():
                if "A" <= chx <= "Z":
                    out["datums"].append(chx)
                    out["mmc"].append(("(M)" in t) or ("Ⓜ" in t))
    parts = []
    if out["value"]:
        parts.append(out["value"])
    for d, m in zip(out["datums"], out["mmc"]):
        parts.append(d + ("(M)" if m else ""))
    if parts:
        out["text"] = (sym if sym != UNKNOWN else "") + parts[0] + \
                      (" " + " ".join(parts[1:]) if len(parts) > 1 else "")
    return out


# prompt 里**不能写"基准1|基准2|基准3"这种占位模板**：VLM 会直接照抄字面量
# （实测返回 `⊕|0.6|基准1|基准2|基准3`）。要描述"做什事"，不给"填什么"的样式。
_VLM_PROMPT = ("读出图中形位公差框里每一格的内容，从左到右用 | 分隔，只输出一行。"
               "第一格是几何符号（如 ⊕ 位置度、∥ 平行度、⊥ 垂直度、◎ 同轴度、▱ 面轮廓、○ 圆度）；"
               "数值格照抄数字（有直径符号就连 Ø 一起写）；其余格是基准字母，"
               "字母右边有小圆圈 M 的写成 字母(M)。不要输出任何解释或表头。")


def _b64_png(gray, box, k=4):
    import base64
    x0, y0, x1, y1 = [int(v) for v in box]
    c = gray[max(0, y0):y1, max(0, x0):x1]
    if c.size == 0:
        return None
    c = cv2.resize(c, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    ok, buf = cv2.imencode(".png", c)
    return base64.b64encode(buf).decode() if ok else None


def _vlm_read(gray, box, port=8211, timeout=120, prompt=None):
    """让 VLM 读一个形位框，返回原始文本。

    为什么把整框交给 VLM 而不是"逐格分类+rec"：实测（M50 p1，7 个框）
    - 只给符号格 → VLM 答"十字"（丢掉圆，分不出 ⊕ 与 +）；
    - 给整框（符号+数值+基准）→ 5/5 全对，连 `B(M)` 的最大实体要求都读出来。
    上下文决定了它认不认得出"位置度"。
    """
    import json
    import urllib.request
    b64 = _b64_png(gray, box)
    if not b64:
        return None
    body = {"model": "hunyuan", "messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
        {"type": "text", "text": prompt or _VLM_PROMPT}]}],
        "max_tokens": 160, "temperature": 0}
    req = urllib.request.Request("http://127.0.0.1:%d/v1/chat/completions" % port,
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        return (d["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        return None


def parse_vlm_form(text):
    """把 VLM 返回的一行（`⊕ 0.4 A B M C M` / `▱|0.5|`）解析成结构。

    `M` 单列出现时是**前一个基准的最大实体要求**，不是新基准
    （VLM 会把 `B(M)` 拆成 `B` + `M` 两格，图上它们在同一格）。
    """
    t = (text if isinstance(text, str) else ("" if text is None else str(text))).strip().replace("｜", "|")
    if not t:
        return None
    t = t.split("\n")[0]
    sym = UNKNOWN
    for ch in t:
        if ch in SYMBOLS:
            sym = ch
            break
    # 数值：第一段带数字的
    val = None
    for seg in re.split(r"[|\s]+", t):
        if re.search(r"\d", seg):
            m = re.search(r"[ØφΦø∅⌀]?\s*(\d+(?:\.\d+)?)", seg)
            if m:
                val = ("Ø" if re.search(r"[ØφΦø∅⌀]", seg) else "") + m.group(1)
                break
    # 基准：单字母序列，材料条件归**同一个格子**的字母
    # 2026-12-14：材料条件判定改走 _mod_of（知识库 modifier 域）。
    # 一格可能是三种形态，要分开处理：
    #   ① 纯字母 `B`              → 新基准，无材料条件
    #   ② 字母+条件 `B(M)` / `BM`  → 新基准 B，材料条件 M
    #   ③ 纯条件 `M` / `(M)` / `Ⓜ`  → 归到**前一个**基准（VLM 会把 B(M) 拆成两格）
    datums, mmc, mods = [], [], []
    for seg in re.split(r"[|\s]+", t):
        s2 = seg.strip().upper()
        if not s2:
            continue
        code = _mod_of(seg)
        # 这一格里的基准字母（排除 M/L/R —— 它们是材料条件代号，不是基准字母）
        letters = [ch for ch in s2 if "A" <= ch <= "Z" and ch not in "MLR"]
        if letters:
            for ch in letters:
                datums.append(ch)
                mmc.append(code == "M")
                mods.append(code)
            continue
        if code:
            if mods:                     # ③ 归前一个基准
                mods[-1] = code
                mmc[-1] = (code == "M")
            continue                     # 前面没基准：公差值自身的条件，由调用方看 value
        for ch in s2:
            if "A" <= ch <= "Z":
                datums.append(ch)
                mmc.append(False)
                mods.append(None)
    if sym == UNKNOWN and val is None and not datums:
        return None
    parts = []
    if val:
        parts.append(val)
    for d, m, c in zip(datums, mmc, mods):
        parts.append(d + ("(%s)" % c if c else ""))
    return {"symbol": sym, "value": val, "datums": datums, "mmc": mmc,
            "mods": mods,          # 每基站的实体要求：'M'/'L'/'R'/None
            "raw": t,
            "text": (sym if sym != UNKNOWN else "") + (parts[0] if parts else "") +
                    (" " + " ".join(parts[1:]) if len(parts) > 1 else "")}


def read_row_vlm(gray, cells, port=8211):
    """几何定位的框 → VLM 读内容 → 统一结构。"""
    x0 = cells[0][0]
    y0 = min(c[1] for c in cells)
    x1 = max(c[0] + c[2] for c in cells)
    y1 = max(c[1] + c[3] for c in cells)
    box = [x0 - 3, y0 - 3, x1 + 3, y1 + 3]
    raw = _vlm_read(gray, box, port=port)
    pr = parse_vlm_form(raw) if raw else None
    if not pr:
        return None
    pr["bbox"] = [x0, y0, x1, y1]
    pr["via"] = "vlm"
    pr["n_cells"] = len(cells)
    pr["why"] = (raw or "")[:60]
    return pr


def _write_png(gray_crop, path, k=4):
    c = cv2.resize(gray_crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    ok, buf = cv2.imencode(".png", c)
    if ok:
        buf.tofile(path)          # Windows 中文路径不能 imwrite
    return path if ok else None


def read_rows_lease(gray, row_list, tmpdir, engine="hunyuan_l2"):
    """一批形位框交给**一个** llama-server 会话读完（run_batch 只加载一次模型）。

    为什么不逐框走 HTTP：gpu_lease.run_lease 默认用完即关，L4 阶段服务早没了
    （M50 实测：chain 里 health 检查失败 → 全回落几何，7 个框只对 5 个）。
    这里自己租一次显存、一次加载、批量问完，7 个框约 5s。
    """
    import json as _json
    import os as _os
    sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__))))
    import gpu_lease

    _os.makedirs(tmpdir, exist_ok=True)
    reqs, metas = [], []
    for idx, cells in enumerate(row_list):
        x0 = cells[0][0]
        y0 = min(c[1] for c in cells)
        x1 = max(c[0] + c[2] for c in cells)
        y1 = max(c[1] + c[3] for c in cells)
        box = [x0 - 3, y0 - 3, x1 + 3, y1 + 3]
        crop = _crop(gray, box[0], box[1], box[2], box[3], pad=0)
        if crop.size == 0:
            continue
        path = _write_png(crop, _os.path.join(tmpdir, "sym_%03d.png" % idx))
        if not path:
            continue
        reqs.append({"image": path, "prompt": _VLM_PROMPT, "max_tokens": 160})
        metas.append((idx, [x0, y0, x1, y1], len(cells)))
    if not reqs:
        return []
    try:
        outs = gpu_lease.run_batch(engine, reqs)
    except Exception:
        return []
    out = []
    for (idx, bbox, ncell), o in zip(metas, outs):
        raw = (o.get("text") or "").strip()
        pr = parse_vlm_form(raw) if raw else None
        if not pr:
            continue
        pr["bbox"] = bbox
        pr["via"] = "vlm_lease"
        pr["n_cells"] = ncell
        pr["why"] = raw[:60]
        out.append(pr)
    return out


def read_page(gray, bw=None, rec=None, max_rows=40, require_symbol=True,
              vlm_port=None, vlm_lease=False, tmpdir=None):
    """整页：找矩形格 → 聚成行 → 逐行读形位框。

    require_symbol=True 时，首格符号必须分类成功（不是 ?），否则不算形位框
    —— 这条把标题栏/公差表的普通表格行挡在外面（它们首格是文字）。
    vlm_port 给了就走 VLM 读框内容（更准），否则走几何切格 + rec。
    """
    if bw is None:
        bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    if rec is None:
        try:
            from prim_container import _rec_batch
            rec = _rec_batch
        except Exception:
            rec = None
    rows = _rows(_rects(bw))
    out = []
    for cells in rows:
        # ---- 形位框的形状约束（挡掉标题栏/技术要求行）----
        # 形位框每格都很窄：符号格 ~54px、数值格 ~88px、基准格 ~39px；
        # 标题栏/技术要求的格常有 300px 以上，且行内格数很多。
        # 2 格也算：形位框可以只有"符号 + 公差值"、没有基准
        # （`▱|0.5` 面轮廓就是这样，M50 p1/p2 各一处）。
        # 只有 2 格时靠 require_symbol（首格必须是形位符号）挡掉普通表格。
        if not (2 <= len(cells) <= 7):
            continue
        if max(c[2] for c in cells) > 200:
            continue
        sw0, sh0 = cells[0][2], cells[0][3]
        if sh0 <= 0 or not (0.55 <= sw0 / float(sh0) <= 1.8):
            continue                     # 符号格是近正方形
        # 先只分类首格（便宜），不合格就不做 rec（贵）
        sx, sy, sw, sh = cells[0]
        sym, why = classify_cell(bw[sy:sy + sh, sx:sx + sw])
        if require_symbol and sym == UNKNOWN:
            continue
        r = None
        if vlm_port:
            r = read_row_vlm(gray, cells, port=vlm_port)
        if r is None:
            r = read_row(gray, bw, cells, rec=rec)   # 回落几何切格 + rec
        r["bbox_cells"] = [list(c) for c in cells]
        out.append(r)
        if len(out) >= max_rows:
            break

    # 没有在线服务但有 lease 授权 → 自己租一次显存，批量把框读准
    if vlm_lease and not vlm_port and out and tmpdir:
        _rows2 = [r["bbox_cells"] for r in out]
        got = read_rows_lease(gray, _rows2, tmpdir)
        if got:
            by_box = {tuple(g["bbox"]): g for g in got}
            for r in out:
                b = r.get("bbox")
                # lease 结果的 bbox 比几何 bbox 大 3px（外扩），按中心匹配
                best, bd = None, None
                for g in got:
                    d = abs((g["bbox"][0] + g["bbox"][2]) - (b[0] + b[2])) + \
                        abs((g["bbox"][1] + g["bbox"][3]) - (b[1] + b[3]))
                    if bd is None or d < bd:
                        best, bd = g, d
                if best is not None and bd is not None and bd <= 24:
                    r.update({k: best[k] for k in ("symbol", "value", "datums", "mmc", "text", "why")})
                    r["via"] = "vlm_lease"
    return out


def main():
    import argparse
    import json
    import glob
    ap = argparse.ArgumentParser()
    ap.add_argument("png")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    buf = np.fromfile(a.png, dtype=np.uint8)
    gray = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    res = read_page(gray)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return
    print("形位框 %d 个" % len(res))
    for r in res:
        print("  %-28r sym=%s(%s) bbox=%s" % (r["text"], r["symbol"], r["why"], r["bbox"]))


if __name__ == "__main__":
    main()
