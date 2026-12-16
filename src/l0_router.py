# -*- coding: utf-8 -*-
"""l0_router.py — L0 分流闸门（req-parser M1，蓝图①的第一道闸）。

职责：判定输入文件走哪条解析路：
  DXF/DWG      → L0_VECTOR   矢量直读（文字是实体，零误读，毫秒级）
  PDF          → 四类判据见下（实现委托 `l0_textlayer`）
  STEP         → L0_STEP     几何元数据 + 转交声明（不解析图纸）
  图片         → L0_IMAGE    直接进 OCR/VLM 链

PDF 四类判据（v2 §十五 §5，实现唯一源 `src/l0_textlayer.py`）：

| cls | route | 含义 |
|---|---|---|
| `TEXT_RICH`    | `L0_TEXT`   | 标题栏区有足量文本 且 无图像块 → 纯文本直读，零 OCR |
| `TEXT_PARTIAL` | `L0_RENDER` | 有文本层但覆盖不全 → 渲染补缺口（文本层可复用） |
| `PSEUDO`       | `L0_RENDER` | 文本层存在但不可读（可读率/乱码）→ 文本层**不可信** |
| `RENDER_ONLY`  | `L0_RENDER` | 无文本层（扫描件/文字转曲线）→ 只能渲染 |

**判据换代的理由（2026-12-02）**：旧判据 `text_chars/drawings < 0.72` 已实测推翻——
工程图矢量对象动辄 2000~28000 个，文本量永远追不上，**21/21 真实样本全判 RENDER**，
有真实文本层的图也被送进 OCR（100 倍算力买更差结果）。
旧常量 `TEXT_LAYER_SANE_MIN` 保留仅为兼容引用，**不再参与判定**。

**唯一路由源**（2026-12-16 收敛）：
  - 所有入口（`m1b.admit` / `run_per_demand` / `build_semantic_units` / 未来新入口）
    一律调 `route()` 取路由结论，**不许在业务/编排代码里再写一套扩展名→route 映射**；
  - 本模块只依赖两个纯探针 `l0_textlayer`（PDF 文本层质量）与 `l0_vector`（DXF 文字实体），
    **不 import 任何读数/渲染/VLM/互证/仲裁的干活模块**，也不写任何文件；
  - 干活模块（OCR/VLM/矢量直读/渲染/互证/L4）不决定“该走哪条路”，只消费 route。

用法：
  from l0_router import route
  r = route(r"D:/x.pdf")   # → {"route", "meta", "detail"}；meta["cls"] 是四类之一
  命令行：python l0_router.py <文件> [文件...]
"""
import os
import sys

import l0_textlayer
import l0_vector

# ⚠ 已废弃：旧判据（text/drawings 比值）阈值。保留常量只为不破坏既有 import，
# 判定路径已切到 `l0_textlayer.classify()`。新代码**不要**引用它。
TEXT_LAYER_SANE_MIN = 0.72

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
VECTOR_EXT = {".dxf"}
# .dwg 是二进制封闭格式：ezdxf 读不了，交给 AutoCAD/ODA/go-cad 转换层（后续模块）


def route(path):
    """分流主入口。返回 dict(route, meta, detail)；永不抛异常（fail-closed 返回 L0_UNKNOWN）。"""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        return {"route": "L0_UNKNOWN", "meta": {}, "detail": "文件不存在: %s" % path}
    ext = os.path.splitext(path)[1].lower()
    meta = {"file": path, "ext": ext, "size": os.path.getsize(path)}

    try:
        if ext in IMAGE_EXT:
            meta["kind"] = "image"
            return {"route": "L0_IMAGE", "meta": meta, "detail": "图片直进 OCR/VLM 三引擎链"}

        if ext in VECTOR_EXT:
            meta["kind"] = "dxf"
            # A28：文字转曲线（实体多但 TEXT/MTEXT=0）走矢量通道只能读到空。
            # 探针失败时**保持原路由**（fail-open），不能把"没查清"当"没文字"。
            vp = l0_vector.probe(path)
            meta["vector"] = vp
            if vp.get("outlined"):
                meta["cls"] = "RENDER_ONLY"
                meta["cls_why"] = ("矢量通道无文字：%d 实体 / %d 文字（文字已转曲线）"
                                   % (vp["entities"], vp["texts"]))
                return {"route": "L0_RENDER", "meta": meta,
                        "reasons": ["A013_VECTOR_TEXT_OUTLINED"],
                        "primary": "A013_VECTOR_TEXT_OUTLINED",
                        "detail": "%s → 强制渲染 + OCR" % meta["cls_why"]}
            return {"route": "L0_VECTOR", "meta": meta,
                    "detail": "DXF 矢量直读（ezdxf）；文字实体 %s（探针 %s）"
                              % (vp.get("texts"), vp.get("checked"))}

        if ext == ".dwg":
            meta["kind"] = "dwg"
            return {"route": "L0_DWG_CONVERT", "meta": meta,
                    "detail": "DWG 需转换（AutoCAD/go-cad/ODA）→ DXF 后走 L0_VECTOR"}

        if ext == ".step" or ext == ".stp":
            meta["kind"] = "step"
            return {"route": "L0_STEP", "meta": meta,
                    "detail": "STEP 几何元数据+转交⑥（不解析图纸）"}

        if ext == ".pdf":
            # with_drawings=False：判据不需要矢量对象数，get_drawings 实测
            # 68.9ms/页（比渲染 31.5ms/页还贵），只有 L3 两级指纹才值得算。
            pr = l0_textlayer.probe_doc(path)
            if pr.get("error"):
                # 打不开 / 加密 / 零页：进不了解析链，fail-closed
                # 入口拦截（m1b）要据此判 REJECT 并给出可读原因，这里一并带回 meta。
                meta.update({"cls": pr.get("cls"), "cls_why": pr.get("why"),
                             "probe_error": pr.get("error")})
                return {"route": "L0_UNKNOWN", "meta": meta,
                        "reasons": pr["reasons"], "primary": pr["primary"],
                        "detail": "分流异常(fail-closed): %s（%s）"
                                  % (pr["why"], pr["primary"])}

            agg = pr["agg"]
            meta["pages"] = pr.get("n_pages", 0)
            meta["page_stats"] = [
                {"text": p["plain_len"], "images": p["imgs"],
                 "drawings": p["drawings"], "cls": p["cls"]}
                for p in pr["pages"]]
            meta["page_cls"] = pr["page_cls"]     # 页级分布：件级结论掩盖不了坏页
            meta["text_chars"] = agg["text_chars"]
            # ⚠ 比值判据已废弃：drawings 未测（-1），text_draw_ratio 恒为 None。
            # 保留键名只为不打断旧调用；新代码请读 meta["cls"]。
            meta["drawings"] = agg["drawings"]
            meta["text_draw_ratio"] = None
            # 四类判定 + 证据
            meta["cls"] = pr["cls"]
            meta["cls_why"] = pr["why"]
            meta["read_ratio"] = agg["read_ratio"]
            meta["fffd"] = agg["fffd"]
            meta["pua"] = agg["pua"]
            meta["rb"] = agg["rb"]
            meta["imgs"] = agg["imgs"]
            meta["img_area_pct"] = agg["img_area_pct"]
            return {"route": pr["route"], "meta": meta,
                    "reasons": pr["reasons"], "primary": pr["primary"],
                    "detail": "%s → %s（%s）" % (pr["cls"], pr["route"], pr["why"])}

        return {"route": "L0_UNKNOWN", "meta": meta,
                "reasons": ["A011_FORMAT_UNSUPPORTED"],
                "primary": "A011_FORMAT_UNSUPPORTED",
                "detail": "不认识的扩展名: %s" % ext}
    except Exception as e:
        return {"route": "L0_UNKNOWN", "meta": meta,
                "reasons": ["A001_FILE_UNREADABLE"],
                "primary": "A001_FILE_UNREADABLE",
                "detail": "分流异常(fail-closed): %s: %s" % (type(e).__name__, e)}


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 0
    rc = 0
    for a in args:
        r = route(a)
        print("[%s] %s" % (r["route"], os.path.basename(a)))
        print("   %s" % r["detail"])
        m = r["meta"]
        if "pages" in m:
            print("   页数=%d 文本=%d字符 矢量=%d对象"
                  % (m["pages"], m["text_chars"], m["drawings"]))
            print("   标题栏区=%d字符 可读率=%.3f 图像=%d张/占%.2f%%"
                  % (m.get("rb", 0), m.get("read_ratio", 0.0),
                     m.get("imgs", 0), m.get("img_area_pct", 0.0)))
        if r["route"] == "L0_UNKNOWN":
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
