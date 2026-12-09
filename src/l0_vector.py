# -*- coding: utf-8 -*-
"""l0_vector.py — 矢量件（DXF/DWG→DXF）的 L0 探针：**文字还在不在**。

为什么需要它（A28，2026-12-03 实测）
------------------------------------
DWG 里「文字转曲线」是常见操作（字体丢失/加密交付/打印优化）。转过之后：
实体还在（线、圆、多段线），**TEXT/MTEXT 一个不剩**，字变成一堆 polyline。
此时仍走 `L0_VECTOR` 矢量直读，`dxf_channel` 只能读到 0 条文字，链路"成功返回空"，
这是最贵的一类失败——不报错、有产物、内容为空。

实测三件（`out/layers_batch2_fix/`）：

| 文件 | 体积 | 实体 | TEXT | MTEXT | 结论 |
|---|---|---|---|---|---|
| 10.9.外管L H66A三排…dxf | 38.2M | 5390 | **0** | **0** | 文字已转曲线 → 必须渲染+OCR |
| 13201-0152-A_页_1.dxf | 37.2M | 5389 | **0** | **0** | 同上 |
| DP13201-0137-A…dxf | 2.4M | 3412 | 245 | 157 | 正常矢量件 → L0_VECTOR |

代价：`ezdxf.readfile` 38MB 约 4.2~4.9s，2.4MB 约 0.4s（实测）。
因此大文件先做**字节级快扫**（找 `AcDbText`/`AcDbMText` 标记）：
有文字标记直接判"有文字"，不做全文解析；只有**扫描不到文字标记**时才真解析数实体，
确认是"实体多但无文字"还是"本来就是空图/简单图"。

纪律
----
- 探针**只给结论 + 证据**，不改文件、不决定下载/删除；
- 任何异常 → 返回 `error`，调用方**保持原路由**（fail-open 回 L0_VECTOR），
  绝不能因为探针挂了就把矢量件推进 OCR（那是把"没查清"当"没文字"）。
"""
import os

# 文字实体在 ASCII DXF 里**独占一行**的类型标记（上一行是组码 0）。
# ⚠ 不能用子串匹配：`AcDbTextStyleTableRecord`（Standard 文字样式表记录）里
# 就含 "AcDbText"，实测两个纯曲线件都因此被误判"有文字"（2026-12-03 首版踩过）。
_TEXT_LINES = (b"\nTEXT\n", b"\nMTEXT\n", b"\nATTDEF\n", b"\nATTRIB\n")

# 少于这个实体数的图不当"文字被转曲线"：简单图/空图本来就该走矢量通道。
MIN_ENTITIES = 500
# 超过这个体积才值得先快扫（小文件全文解析更准，且便宜）
FAST_SCAN_BYTES = 8 * 1024 * 1024


def _has_text_marker(path):
    """字节级快扫：DXF 里是否存在**文字实体**（按行精确匹配，见 _TEXT_LINES 注释）。"""
    with open(path, "rb") as f:
        raw = f.read()
    data = raw.replace(b"\r\n", b"\n")
    return any(m in data for m in _TEXT_LINES)


def probe(path, min_entities=MIN_ENTITIES, fast_scan_bytes=FAST_SCAN_BYTES):
    """判断矢量件是否"文字已转曲线"。

    返回 dict：
      outlined=True  → 实体够多但一条文字都没有，必须渲染+OCR
      outlined=False → 有文字（或图太简单），走 L0_VECTOR
      checked        → "fast"（只快扫）/ "full"（ezdxf 全解）/ "none"
      error          → 探针失败原因（调用方保持原路由）
    """
    out = {"outlined": False, "entities": None, "texts": None,
           "checked": "none", "size": os.path.getsize(path), "error": None}

    if out["size"] >= fast_scan_bytes:
        try:
            if _has_text_marker(path):
                out["checked"] = "fast"
                out["texts"] = ">=1"
                return out
        except OSError as e:
            out["error"] = "快扫失败: %s" % e
            return out

    try:
        import ezdxf
        doc = ezdxf.readfile(path)
        types = {}
        for e in doc.modelspace():
            t = e.dxftype()
            types[t] = types.get(t, 0) + 1
    except Exception as e:                       # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, e)
        return out

    entities = sum(types.values())
    texts = types.get("TEXT", 0) + types.get("MTEXT", 0)
    out.update({"entities": entities, "texts": texts, "checked": "full",
                "outlined": entities >= min_entities and texts == 0})
    return out
