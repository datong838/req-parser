"""单一坐标系契约（canonical coordinate space）—— 全体系唯一事实。

## 定死的规则（改这个文件才叫改坐标系，别处一律不许自己算）

1. **唯一空间**：`page_px@<dpi>`
   - 单位：该 DPI 渲染下的图幅像素
   - 原点：左上角，x 向右、y 向下
   - 作用域：**页内局部**（每页独立，页与页的坐标不可比）
   - 运行时用 `define_space(dpi)` 登记，全局唯一；中途想换成别的 dpi → 直接抛错

2. **唯一换算入口**：`to_canonical()` / `from_points()` / `from_normalized()` / `from_crop_normalized()`
   任何地方再写一次 `x * w / 1000` 或 `v * dpi / 72` 都属于**第二套实现**，必须删掉。

3. **合法来源**（每批 token 进来时声明，不是猜）：
   | src | 含义 | 谁用 |
   |---|---|---|
   | `page_px` | 已是页面像素 | paddle_l1（原生）、已转换的 spot |
   | `pdf_pt` | PDF 点（pt） | pdf_text |
   | `norm1000` | 整页 0~1000 归一化 | hunyuan_l2 spot |
   | `crop_norm1000` | 裁剪图 0~1000 归一化 | L3 版面证据 |

4. **三档位置**（位置"说不清"的反面就是这三档，没有第四种）：
   - `item`：有逐条框（可聚簇、可指到图上某处）
   - `region`：只有分区框（L3 逐条无坐标，但"在哪个分区"确定）
   - `unlocated`：确实没有位置信息（值的语义仍保留）

5. **违规处置**（不是打标了事）：
   - 可判定的错误空间 → **自动重投影**，记 `resolved=True`
   - 判不定的越界/反框 → 记 `resolved=False`，**契约校验直接拒绝交付**（fail-closed）
   - 无论哪种，**都不丢引擎数据**（用户硬约束）：值原样保留

## 为什么"全体系只认一个"这么重要

2026-12-07 的 I0047：L1 的错值 704.2 带错坐标 `[1499,853,1749,1063]`，
L2-a 的正确值 792.2 在 `[1203,1059,1421,1116]`，两簇按坐标分开，永远聚不到一起。
只要有一个引擎"自己一套坐标"，互证按位置聚簇就必然失效——
所以这件事不能靠约定，只能靠闸门。
"""

import constants

# 唯一目标空间的名字。dpi 进名字里：换渲染分辨率就是换空间，必须显式可见。
SPACE_FMT = "page_px@%d"

# 越界容差：超过图幅 0.5% 才判 out_of_bounds（渲染取整会有 1~2px 溢出）
OOB_TOL = 0.005

# 归一化当像素的判据：图幅显著大于 1000，但所有框都落在 1000 以内
NORM_MAX = 1000.5

# 合法坐标来源
SRC_PAGE_PX = "page_px"
SRC_PDF_PT = "pdf_pt"
SRC_NORM1000 = "norm1000"
SRC_CROP_NORM1000 = "crop_norm1000"
VALID_SRC = (SRC_PAGE_PX, SRC_PDF_PT, SRC_NORM1000, SRC_CROP_NORM1000)

# 位置三档
LEVEL_ITEM = "item"
LEVEL_REGION = "region"
LEVEL_NONE = "unlocated"

_SPACE = {"name": None, "dpi": None}


class CoordViolation(Exception):
    """坐标空间违规：混用坐标系、未知来源、无法判定的越界。"""


# ---------------- 空间登记 ----------------

def define_space(dpi):
    """登记全体系唯一空间。同 dpi 幂等；不同 dpi 直接拒绝（不许中途换坐标）。"""
    name = SPACE_FMT % int(dpi)
    cur = _SPACE["name"]
    if cur and cur != name:
        raise CoordViolation(
            "坐标系已定义为 %s，不允许改为 %s（换 DPI 就是换空间，"
            "必须整轮重跑并显式 reset）" % (cur, name))
    _SPACE["name"], _SPACE["dpi"] = name, int(dpi)
    return name


def reset_space():
    """仅供测试/进程重启：清空登记。生产链路不许调用。"""
    _SPACE["name"], _SPACE["dpi"] = None, None


def space_name(dpi=None):
    """返回唯一空间名；给了 dpi 就**登记**（不同 dpi 直接被拒，这就是"定下来就改不动"）。"""
    if dpi is not None:
        return define_space(dpi)
    if not _SPACE["name"]:
        define_space(300)             # 未登记时给默认（300dpi 是链路唯一渲染档）
    return _SPACE["name"]


def space_dpi():
    return _SPACE["dpi"] or 300


# ---------------- 基础判定 ----------------

def is_zero(box):
    if not box or len(box) != 4:
        return True
    return [float(v) for v in box] == [0.0, 0.0, 0.0, 0.0]


def position_level(token):
    """三档位置：item / region / unlocated。"""
    if token.get("bbox") and not is_zero(token.get("bbox")):
        return LEVEL_ITEM
    if (token.get("region") or {}).get("bbox"):
        return LEVEL_REGION
    return LEVEL_NONE


# ---------------- 唯一换算入口 ----------------

def from_points(box, dpi=None):
    """PDF 点（pt）→ 页面像素。"""
    k = float(dpi or space_dpi()) / 72.0
    return [round(float(v) * k, 1) for v in box]


def from_normalized(box, page_w, page_h, scale=1000.0):
    """归一化 0~scale（相对整页）→ 页面像素。"""
    x0, y0, x1, y1 = [float(v) for v in box]
    return [round(x0 * page_w / scale, 2), round(y0 * page_h / scale, 2),
            round(x1 * page_w / scale, 2), round(y1 * page_h / scale, 2)]


def from_crop_normalized(box_norm, crop_box):
    """裁剪图归一化（0~1000，相对 crop）→ 页面像素。

    crop_box 是该次请求**实际裁剪**的页面像素矩形（含 pad），由 l3_tasks.plan 给出；
    不拿语义区 bbox 代替，否则会有 pad 带来的偏移。
    """
    x0, y0, x1, y1 = [float(v) for v in crop_box]
    w, h = x1 - x0, y1 - y0
    bx = box_norm
    return [round(x0 + bx[0] / 1000.0 * w, 1),
            round(y0 + bx[1] / 1000.0 * h, 1),
            round(x0 + bx[2] / 1000.0 * w, 1),
            round(y0 + bx[3] / 1000.0 * h, 1)]


def to_canonical(box, src, page_w, page_h, dpi=None, crop_box=None):
    """任意合法来源 → 唯一空间。**这是全体系唯一的换算出口。**"""
    if src == SRC_PAGE_PX:
        return [float(v) for v in box]
    if src == SRC_PDF_PT:
        return from_points(box, dpi)
    if src == SRC_NORM1000:
        return from_normalized(box, page_w, page_h)
    if src == SRC_CROP_NORM1000:
        if not crop_box:
            raise CoordViolation("crop_norm1000 缺 crop_box：裁剪图坐标无法回到页面")
        return from_crop_normalized(box, crop_box)
    raise CoordViolation("未知坐标来源 %r（合法值 %s）" % (src, ", ".join(VALID_SRC)))


# ---------------- 体检 ----------------

def check(box, page_w, page_h):
    """坐标体检。返回 flags 列表（空 = 干净）。只描述，不修改，不丢弃。"""
    flags = []
    if is_zero(box):
        return [LEVEL_NONE]
    b = [float(v) for v in box]
    if b[2] < b[0] or b[3] < b[1]:
        flags.append("inverted")
    if b[0] < -page_w * 0.05 or b[1] < -page_h * 0.05:
        flags.append("negative")
    if b[2] > page_w * (1 + OOB_TOL) or b[3] > page_h * (1 + OOB_TOL):
        flags.append("out_of_bounds")
    return flags


def suspect_normalized_as_px(tokens, page_w, page_h):
    """整批框都 ≤1000、而图幅明显更大 → 疑似把 0~1000 归一化坐标当像素交了。"""
    boxes = [t["bbox"] for t in tokens if not is_zero(t.get("bbox"))]
    if len(boxes) < 5:
        return False
    if page_w <= NORM_MAX or page_h <= NORM_MAX:
        return False
    return max(max(float(v) for v in b) for b in boxes) <= NORM_MAX


# ---------------- 打标 ----------------

def attach(tokens, page_w, page_h, src, dpi, region=None):
    """给一批 token 打上 coord 元数据（返回新列表，不改原对象）。

    src: 字符串（整批同源）或 callable(token)->str（逐条判定）。
    逐条判定是必需的：同一引擎里 spot 读数是原生坐标、ocr 读数是借锚/无坐标，
    整批盖同一个 src 就是撒谎。
    """
    space = space_name(dpi)
    out = []
    for t in tokens:
        nt = dict(t)
        box = nt.get("bbox") or [0.0, 0.0, 0.0, 0.0]
        flags = check(box, page_w, page_h)
        s = src(nt) if callable(src) else src
        nt["coord"] = {
            "space": space,
            "src": s,
            "page_w": int(page_w),
            "page_h": int(page_h),
            "level": position_level(nt),
            "flags": flags,
        }
        if region:
            nt["region"] = dict(region)
        out.append(nt)
    return out


def _src_for(eng, base):
    """逐条判定坐标来源。

    判据是 `coord_source`（ground 打的 native/inherited/unlocated），**不是 grounded**：
    `ground()` 对原生坐标也会置 grounded=True（它表示"这条有位置了"），
    只看 grounded 会把 L2-a 的 spot 原生坐标误标成"借 L1 锚"（2026-12-07 实测踩过）。
    """
    def f(t):
        cs = t.get("coord_source")
        if cs == "native":
            return base
        if cs in ("inherited", "inherited_fuzzy"):
            return "borrowed"
        if cs == "unlocated":
            return LEVEL_NONE
        if is_zero(t.get("bbox")):
            return LEVEL_NONE
        if t.get("grounded"):
            return "borrowed"
        return base
    return f


# ---------------- 入口闸门（执法） ----------------

def enforce(reads, page_w, page_h, dpi, regions=None):
    """坐标闸门：把每批 token 强制落到唯一空间，并产出违规清单。

    返回 (reads_marked, report)
      report = {"space", "engines": {...}, "violations": [...], "auto_rescaled": n}

    处置原则：
      - 已带 coord 但 space 不一致 → 违规 wrong_space（有人绕过了换算入口）
      - 整批 ≤1000 而图幅更大 → 判为 norm1000，**自动重投影**，记 resolved=True
      - 越界（>图幅 0.5%）/ 反框 → 记 resolved=False（契约校验会拒绝交付）
      - 零框 → unlocated，不算违规（如实无坐标）
      - 任何情况下**不删 token、不改值**
    """
    space = space_name(dpi)
    base_of = {
        "pdf_text": SRC_PAGE_PX,       # read_text_layer 已用 coord.from_points 转过
        "paddle_l1": SRC_PAGE_PX,      # 渲染图原生像素
        "hunyuan_l2": SRC_PAGE_PX,     # spot 已用 coord.from_normalized 转过
        "teleocr_l3": SRC_PAGE_PX,     # 零框 + region
    }
    out, engines, violations = {}, {}, []
    auto_rescaled = 0

    for eng, toks in reads.items():
        if not toks:
            out[eng] = toks
            continue

        # 1) 整批尺度自检：归一化当像素 → 自动重投影（可判定，必须纠正而不是放任）
        rescaled = False
        if suspect_normalized_as_px(toks, page_w, page_h):
            fixed = []
            for t in toks:
                nt = dict(t)
                if not is_zero(t.get("bbox")):
                    nt["bbox"] = from_normalized(t["bbox"], page_w, page_h)
                fixed.append(nt)
            toks = fixed
            rescaled = True
            auto_rescaled += len(toks)
            violations.append({"engine": eng, "kind": "normalized_as_px", "count": len(toks),
                               "resolved": True,
                               "detail": "整批坐标 ≤1000 而图幅 %dx%d → 已按 norm1000 重投影"
                                         % (page_w, page_h)})

        base = base_of.get(eng, SRC_PAGE_PX)
        reg = (regions or {}).get(eng)
        marked = []
        for t in toks:
            nt = dict(t)
            # 2) 已有 coord 且空间不符 → 违规（说明有路径绕过了换算入口）
            cm = nt.get("coord") or {}
            if cm.get("space") and cm["space"] != space:
                violations.append({"engine": eng, "kind": "wrong_space", "count": 1,
                                   "resolved": True,
                                   "detail": "token 声称在 %s，期望 %s → 已按 %s 重投影"
                                             % (cm["space"], space, base)})
                nt.pop("coord", None)
            if rescaled:
                nt.pop("coord", None)
            marked.append(nt)

        marked = attach(marked, page_w, page_h, _src_for(eng, base), dpi, region=reg)
        out[eng] = marked

        # 3) 越界/反框：判不定，记未解决违规（不删、不改值）
        oob = [t for t in marked if "out_of_bounds" in t["coord"]["flags"]]
        inv = [t for t in marked if "inverted" in t["coord"]["flags"]]
        for kind, hit, why in (("out_of_bounds", oob, "超出图幅"),
                               ("inverted", inv, "右下小于左上")):
            if hit:
                violations.append({"engine": eng, "kind": kind, "count": len(hit),
                                   "resolved": False,
                                   "detail": "%s（例 %s）；值已保留，坐标需引擎侧排查"
                                             % (why, str(hit[0].get("bbox")))})

        srcs = {}
        levels = {}
        for t in marked:
            srcs[t["coord"]["src"]] = srcs.get(t["coord"]["src"], 0) + 1
            levels[t["coord"]["level"]] = levels.get(t["coord"]["level"], 0) + 1
        engines[eng] = {
            "space": space,
            "src": srcs if len(srcs) > 1 else (next(iter(srcs)) if srcs else base),
            "level": levels,
            "n": len(marked),
            "with_pos": sum(1 for t in marked if not is_zero(t.get("bbox"))),
            "unlocated": sum(1 for t in marked if is_zero(t.get("bbox"))),
            "out_of_bounds": len(oob),
            "normalized_as_px": rescaled,
        }
        if regions and reg:
            engines[eng]["region"] = reg.get("zone")

    report = {"space": space, "page_w": int(page_w), "page_h": int(page_h),
              "engines": engines, "violations": violations,
              "auto_rescaled": auto_rescaled,
              "complete": sum(1 for v in violations if not v["resolved"]) == 0}
    return out, report


def audit_ok(report):
    """未解决的违规（会阻断交付）。"""
    return [v for v in (report or {}).get("violations", []) if not v.get("resolved")]


def fmt(report):
    """一行日志：每引擎 位置档位 + 违规数。"""
    parts = []
    for eng in ("pdf_text", "paddle_l1", "hunyuan_l2", "teleocr_l3"):
        a = (report.get("engines") or {}).get(eng)
        if not a:
            continue
        lv = a.get("level") or {}
        lvs = "/".join("%s%d" % (k[:2], lv[k]) for k in (LEVEL_ITEM, LEVEL_REGION, LEVEL_NONE) if lv.get(k))
        s = "%s %s" % (eng, lvs or "%d/%d" % (a["with_pos"], a["n"]))
        if a.get("out_of_bounds"):
            s += "!越界%d" % a["out_of_bounds"]
        parts.append(s)
    n_bad = len(audit_ok(report))
    return "%s（space=%s%s）" % (" | ".join(parts), report.get("space"),
                                "，未解决违规 %d" % n_bad if n_bad else "")
