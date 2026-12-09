# -*- coding: utf-8 -*-
"""constants.py — 全局常量与"焊死"的约定（单一事实源）。

背景（用户 2026-11-25）："一定在逻辑上、代码和参数里把确定性定下来"。
2026-11-26 追加（用户指出过拟合风险）：**数值来自 `config/thresholds.json`**，
每个值都在那里标注来源（gb / geom / measured / project）。改口径只改 JSON；
`measured`（实测拟合）的值必须配扰动测试，否则视为未验证。

代码只 import 本模块，不出现字面量阈值。
"""

import settings as _settings

_VALUES = _settings.thresholds().get("values") or {}


def _v(name, default):
    """取阈值；配置缺失时退到代码内默认（与 JSON 同值），保证首次运行不崩。"""
    return _VALUES.get(name, default)


def sources():
    """阈值来源表：{常量名: "gb|geom|measured|project: 说明"}"""
    return _settings.threshold_sources()


# ============ 渲染与分辨率（M2） ============
RENDER_DPI = _v("RENDER_DPI", 300)
A4_300DPI = (2480, 3508)   # 纵向 A4
A3_300DPI = (3508, 4961)   # 横向 A3

# ============ 坐标系约定 ============
# 对齐系：渲染图像素坐标，左上原点，x 向右，y 向下
ALIGN_CSYS = "render_px_topleft"
# DXF 裸坐标不能直接与渲染像素比，需图框配准
DXF_NEEDS_TRANSFORM = True

# ============ 单位约定 ============
DIM_UNIT = "mm"
PIXEL_UNIT = "px"

# ============ 页面索引约定 ============
PAGE_BASE = 1

# ============ 符号域规范 ============
SYMBOL_CANONICAL = {
    "phi": "φ",
    "degree": "°",
    "plusminus": "±",
}

# ============ 引擎上下文长度（焊死！有实测依据） ============
# 不设 ctx → 默认 125K KV cache（峰值 14910MiB、慢 10 倍）
# 4096 → 输出被截断（finish=length，仅 13 字符）；8192 完整；10240 官方推荐
VLM_CTX = _v("VLM_CTX", 10240)
VLM_MAX_TOKENS = _v("VLM_MAX_TOKENS", 4096)
VLM_MAX_TOKENS_EFFECTIVE = _v("VLM_MAX_TOKENS_EFFECTIVE", 2048)

# ============ 端口分配（唯一出处） ============
PORT_BASE = 8211

# ============ 互证阈值（M6，单一事实源） ============
IOU_MATCH = _v("IOU_MATCH", 0.30)
CONF_LOW = _v("CONF_LOW", 0.90)
VOTE_TOTAL_EXPECTED = 3   # 完整票数（仅判"是否全参与"，绝不写死分母）

# ============ 矢量差分（M10） ============
POS_TOL = _v("POS_TOL", 1.0)               # mm，只吸收重画舍入
SIZE_MAX_CHANGE = _v("SIZE_MAX_CHANGE", 0.5)  # 半径/长度变化 >50% 视为不同图元

# ============ 符号几何（M12） ============
SYMBOL_SHAPE_RND = _v("SYMBOL_SHAPE_RND", 0.1)
SYMBOL_SHAPE_TOL = _v("SYMBOL_SHAPE_TOL", 1.0)
SYMBOL_MIN_SAMPLES = _v("SYMBOL_MIN_SAMPLES", 3)
SYMBOL_PAIR_TOL = _v("SYMBOL_PAIR_TOL", 20.0)
SYMBOL_MOVE_TOL = _v("SYMBOL_MOVE_TOL", 2.0)
SYMBOL_TAIL_DV = _v("SYMBOL_TAIL_DV", 0.5)
SYMBOL_SIDE_EPS = _v("SYMBOL_SIDE_EPS", 0.5)
SYMBOL_SIDE_PENALTY = _v("SYMBOL_SIDE_PENALTY", 1000.0)
SYMBOL_ROT_TOL = _v("SYMBOL_ROT_TOL", 0.5)

# ---- 与图比例无关的相对容差（按符号文本高度 h 折算） ----
# 动机（2026-11-26）：绝对 mm 阈值在图纸放大/缩小 2 倍后全部失效；
# 那不是逻辑错误，是把样本比例写死了。改成 h 的倍数后随图缩放。
REL_PAIR_TOL_H = _v("REL_PAIR_TOL_H", 6.0)     # 6h ≈ 21mm @ h=3.5
REL_SHAPE_TOL_H = _v("REL_SHAPE_TOL_H", 0.3)   # 0.3h ≈ 1.05mm
REL_LINK_TOL_H = _v("REL_LINK_TOL_H", 3.0)     # 3h ≈ 10.5mm


def rel_pair_tol(text_height, fallback=None):
    """按文本高度折算的配对容差（mm）；h 缺失时退回绝对阈值。"""
    try:
        h = float(text_height)
        if h > 0:
            return max(1.0, REL_PAIR_TOL_H * h)
    except (TypeError, ValueError):
        pass
    return SYMBOL_PAIR_TOL if fallback is None else fallback


def rel_shape_tol(text_height, fallback=None):
    try:
        h = float(text_height)
        if h > 0:
            return max(0.2, REL_SHAPE_TOL_H * h)
    except (TypeError, ValueError):
        pass
    return SYMBOL_SHAPE_TOL if fallback is None else fallback


def rel_link_tol(text_height, fallback=None):
    try:
        h = float(text_height)
        if h > 0:
            return max(2.0, REL_LINK_TOL_H * h)
    except (TypeError, ValueError):
        pass
    return ARROW_LINK_TOL if fallback is None else fallback


# ============ 代理对象内容差分（M13） ============
# 实测 T01 同一公差框整体挪 18.1mm；配对由"内容键"先行约束，不靠容差兜底。
PROXY_PAIR_TOL = _v("PROXY_PAIR_TOL", 20.0)

# ============ 螺纹画法（M14） ============
# GB/T 4459.1：螺纹牙底线约 3/4 圈细实线。单看角度不可判对错（正确版也有 251.5° 弧），
# 只做"整圆↔3/4弧"的跨版配对。
THREAD_SWEEP_MIN = _v("THREAD_SWEEP_MIN", 240.0)
THREAD_SWEEP_MAX = _v("THREAD_SWEEP_MAX", 300.0)
THREAD_CENTER_TOL = _v("THREAD_CENTER_TOL", 0.5)
THREAD_RADIUS_TOL = _v("THREAD_RADIUS_TOL", 0.5)

# ============ 公差带大小写（M15） ============
# 孔大写、轴小写（GB/T 1800.1）；只在"数量差 ≥ 此值"时判少数派。
TOL_CASE_MIN_MARGIN = _v("TOL_CASE_MIN_MARGIN", 2)

# ============ 剖切符号箭头（M16） ============
ARROW_LINK_TOL = _v("ARROW_LINK_TOL", 10.0)
ARROW_MATCH_TOL = _v("ARROW_MATCH_TOL", 5.0)

# ============ 视图切分（M18，仅用于呈现） ============
VIEW_GAP = _v("VIEW_GAP", 8.0)
VIEW_MIN_ENTITIES = _v("VIEW_MIN_ENTITIES", 3)

# ============ SVG 定位图（M19，零依赖） ============
SVG_WIDTH_PX = _v("SVG_WIDTH_PX", 900)
SVG_DEFAULT_LW = _v("SVG_DEFAULT_LW", 25)
SVG_ARC_STEP_DEG = _v("SVG_ARC_STEP_DEG", 6.0)
SVG_SPLINE_TOL = _v("SVG_SPLINE_TOL", 0.3)
SVG_BOX_MARGIN = _v("SVG_BOX_MARGIN", 2.0)
SVG_BOX_CLAMP = _v("SVG_BOX_CLAMP", 60.0)

# ============ 编码约定 ============
TEXT_ENCODING = "utf-8"
DXF_ENCODING = "utf-8"
