# -*- coding: utf-8 -*-
"""尺寸标注文字解析（DIMENSION 的 MTEXT 格式串 → 人可读文本）。

## 为什么需要（实测依据 2026-11-26，T05 轴承盖两版）

T05 两版 11 个 DIMENSION 中，**唯一差异**是：
    框架8: meas=80.0 text='{%%c<>}'   → 显示 `φ80`
    框架9: meas=80.0 text='{<>}'      → 显示 `80`
即 T05-1「尺寸类型标注错误，缺失直径符号Ø」。

但 DIMENSION 的 text 是 MTEXT 格式串，直接比会因格式差异误报：
    '{\\A1;{%%c<>}{}{\\H0.71x;\\C2;\\S+0.028^ +0.003;}}'
必须先清洗成"人看的样子"，再比较。

## 清洗规则（GB/T CAD 通用控制码）

| 控制码 | 含义 | 清洗为 |
|---|---|---|
| `%%c` / `%%C` | 直径符号 | `φ` |
| `%%d` / `%%D` | 度数符号 | `°` |
| `<>` | 实际测量值 | 数值 |
| `\\S上^ 下;` | 上下偏差叠写 | `上/下` |
| `\\A1;` `\\H0.71x;` `\\C2;` | 对齐/字高/颜色 | 去掉 |
| `{ }` | 分组 | 去掉 |

**注意**：清洗只做"显示层还原"，不改数值语义——
`+0.028/+0.003`（非对称公差）不会被折成 `±`（这是上几波踩过的坑）。
"""

import re

_DIA_CODES = (("%%c", "φ"), ("%%C", "φ"), ("%%d", "°"), ("%%D", "°"))


def _fmt_num(v):
    """数值 → 紧凑字符串（80.0 → '80'，12.50 → '12.5'）。"""
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    s = ("%.4f" % f).rstrip("0").rstrip(".")
    return s if s else "0"


def plain(text, measurement=None):
    """DIMENSION 的 text（MTEXT 格式串）→ 人可读标注文本。

    text 为空/None 时回落到测量值（CAD 里"无 override"就是这个含义）。
    """
    raw = "" if text is None else str(text)
    if not raw.strip():
        return _fmt_num(measurement)

    t = raw
    for code, sym in _DIA_CODES:
        t = t.replace(code, sym)

    if "<>" in t:
        t = t.replace("<>", _fmt_num(measurement))

    # 上下偏差叠写：\S+0.028^ +0.003;  →  +0.028/ +0.003
    t = re.sub(r"\\S([^;]*?)\^([^;]*?);", r"\1/\2", t)
    # 其余格式码：\A1;  \H0.71x;  \C2;  \P ...
    t = re.sub(r"\\[A-Za-z][^;\\{}]*;?", "", t)
    # 分组花括号
    t = t.replace("{", "").replace("}", "")
    # 折叠空白
    t = " ".join(t.split())
    return t


def has_diameter(s):
    """是否标注为直径（含 φ 或原始 %%c）。"""
    t = s or ""
    return ("φ" in t) or ("%%c" in t.lower()) or ("Ø" in t) or ("∅" in t)


def _nominal(t):
    m = re.search(r"(\d+(?:\.\d+)?)", t or "")
    return float(m.group(1)) if m else None


def parse_tolerance(s):
    """解析标注文本里的公差。

    返回 {"mode": sym|asym|one|range|plain|none, "nominal", "upper", "lower"}

    **单侧公差（one）的 lower 必为 None —— 不猜下偏差**（工程上多为叠写，
    下偏差常丢失；上几波因擅自补 ± 造过错数据）。
    """
    t = " ".join((s or "").split())
    nom = _nominal(t)

    m = re.search(r"±\s*([\d.]+)", t)
    if m:
        v = float(m.group(1))
        return {"mode": "sym", "nominal": nom, "upper": v, "lower": -v}

    m = re.search(r"\+\s*([\d.]+)\s*/\s*([+\-]?\s*[\d.]+)", t)
    if m:
        up = float(m.group(1))
        lo = float(m.group(2).replace(" ", ""))
        return {"mode": "asym", "nominal": nom, "upper": up, "lower": lo}

    m = re.search(r"\+\s*([\d.]+)\s*$", t)
    if m:
        return {"mode": "one", "nominal": nom, "upper": float(m.group(1)),
                "lower": None}

    if "-" in t and re.search(r"\d\s*-\s*\d", t) and nom is not None:
        return {"mode": "range", "nominal": nom, "upper": None, "lower": None}

    if nom is not None:
        return {"mode": "plain", "nominal": nom, "upper": None, "lower": None}
    return {"mode": "none", "nominal": None, "upper": None, "lower": None}

# ---------------- 标注值 vs 实测值一致性（单版可用的确定性判据） ----------------
#
# 实测依据（2026-11-26，全库普查）：
#   137 个 DIMENSION，62 个带 text override，其中**只有 2 处** override 数值
#   与 measurement 不符：
#       框架5（T01 错误版）meas=330.0，标注写 '90°'
#       框架6（T04 错误版）meas=300.0，标注写 '90°'
#   零误报 → 这是"图纸造假/笔误"的强判据，且**单版就能查**（不需要对比标准图）。

OVERRIDE_TOL = 0.01     # 相对容差 1%（吸收取整误差）


def parse_override_value(text):
    """从 override 文本里取"硬编码数值"。

    含 `<>` 表示"引用测量值"（格式修饰，如 `{%%c<>}`），**不算硬编码** → 返回 None。
    无数字（如 `A-A`）也返回 None。
    """
    if not text:
        return None
    t = str(text)
    if "<>" in t:
        return None
    t = t.replace("%%d", "").replace("%%D", "").replace("%%c", "").replace("%%C", "")
    t = re.sub(r"\\[A-Za-z][^;\\{}]*;?", "", t)
    t = t.replace("{", "").replace("}", "")
    t = " ".join(t.split())

    # 「N-值」里的 N 是**件数**，不是尺寸（GB 习惯写法：`4-8` = 4 处 8mm）。
    # 实测 2026-11-26 留出集：`4-8-0.1`、`2-6±0.1` 被当成"标注 4/2"，
    # 与实测 8/5.85 一比就报"相差 50%"——这类误报会直接摧毁报告可信度。
    m = re.match(r"^\s*(\d+)\s*-\s*(-?\d+(?:\.\d+)?)", t)
    if m:
        return float(m.group(2))

    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def check_override(measurement, text, tol=OVERRIDE_TOL):
    """检查"标注文字"与"实际测量值"是否相符。

    返回 None（相符/无法判断）或 {"measured","labeled","diff","rel","reason"}。

    只在**明确不符**时返回：无 override、含 `<>`、无数值、无测量值 → 一律 None（不猜）。
    """
    if measurement is None:
        return None
    v = parse_override_value(text)
    if v is None:
        return None
    try:
        meas = float(measurement)
    except (TypeError, ValueError):
        return None
    denom = max(abs(meas), 1e-9)
    diff = abs(v - meas)
    if diff / denom <= tol:
        return None
    return {
        "measured": round(meas, 4),
        "labeled": v,
        "diff": round(diff, 4),
        "rel": round(diff / denom, 4),
        "reason": "标注写 `%g`，但实际测量是 `%g`（相差 %.1f%%）——"
                  "标注值与几何不符" % (v, meas, diff / denom * 100),
    }


def scan_dimensions(entities, tol=OVERRIDE_TOL):
    """扫描一组实体里的 DIMENSION，找出"标注与实测不符"的项。

    返回 [{"x","y","measured","labeled","reason","raw_text"}]（按位置排序）。
    """
    out = []
    for e in entities:
        try:
            if e.dxftype() != "DIMENSION":
                continue
        except Exception:
            continue
        try:
            meas = e.get_measurement()
        except Exception:
            meas = None
        raw = e.dxf.get("text", None)
        c = check_override(meas, raw, tol)
        if not c:
            continue
        try:
            p = e.dxf.text_midpoint
            c["x"], c["y"] = round(p.x, 1), round(p.y, 1)
        except Exception:
            c["x"] = c["y"] = None
        c["raw_text"] = raw
        out.append(c)
    out.sort(key=lambda d: (-(d["y"] or 0), (d["x"] or 0)))
    return out
