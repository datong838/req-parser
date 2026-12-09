# -*- coding: utf-8 -*-
"""dxf_channel.py — M4 · DXF/DWG 图元通道（P2，复用⑥经验，只读 ezdxf）。

角色：**零误读的确定性来源**。
  DXF/DWG 里文字是实体（TEXT/MTEXT/dimension text），读出来就是原样——
  L0 直读命中时不需要任何 OCR/VLM（方案 §五C 分层短路）。

⑥的已验证判据（只读引用，不 import 其代码）：
- 计数发现法：图元数量本身即结构指纹
- 代理实体（ACAD_PROXY_ENTITY）需解码
- %%C/%%d/%%p → φ/°/±（CAD 特殊文本码）

输出契约（三引擎统一格式 + 矢量附加字段）：
  {"text","bbox":[x0,y0,x1,y1],"page":1,"engine":"dxf","entity":"TEXT|DIMENSION|MTEXT","layer"}
  另有 entities 统计与 dims（尺寸类 token 优先）。

用法：
  python src/dxf_channel.py <dxf>
"""
import re
import sys

# CAD 控制码 → 真实符号（⑥口径）
_CAD_CODES = [
    ("%%c", "φ"), ("%%C", "φ"),
    ("%%d", "°"), ("%%D", "°"),
    ("%%p", "±"), ("%%P", "±"),
    ("%%%", "%"),
]


def decode_cad_text(s):
    """处理 CAD 特殊文本码 + MTEXT 格式码（\\P 换行、{\\f...;} 字体等）。"""
    if not s:
        return ""
    t = s
    for k, v in _CAD_CODES:
        t = t.replace(k, v)
    # MTEXT 换行/段落
    t = t.replace("\\P", "\n").replace("\\p", "\n")
    # 去掉 {\fArial|b0|...; 这类字体/样式指令，保留内容
    t = re.sub(r"\{\\[A-Za-z][^;]*;", "", t)
    t = t.replace("}", "")
    # 去掉常见格式开关
    t = re.sub(r"\\[A-Za-z][0-9.]*;?", "", t)
    return t.strip()


def _bbox_of(entity, on_fail=None):
    """尽力取 bbox：DIMENSION 用 text_midpoint；TEXT/MTEXT 用 insert；否则几何范围。"""
    etype = entity.dxftype()
    try:
        if etype == "DIMENSION":
            # 尺寸文字的实际落点（数值+位置双锚点的"位置"锚）
            mp = entity.dxf.get("text_midpoint", None)
            if mp is None:
                # 退路：定义点 11（文字中点）或 13/14
                for k in ("defpoint", "text_midpoint"):
                    mp = entity.dxf.get(k, None)
                    if mp is not None:
                        break
            if mp is not None:
                h = 2.5
                return [round(mp.x, 2), round(mp.y, 2),
                        round(mp.x + h * 3, 2), round(mp.y + h, 2)]
        if etype in ("TEXT", "ATTRIB", "ATTDEF") and hasattr(entity.dxf, "insert"):
            p = entity.dxf.insert
            h = getattr(entity.dxf, "height", 2.5) or 2.5
            n = len(getattr(entity.dxf, "text", "") or "")
            return [round(p.x, 2), round(p.y, 2),
                    round(p.x + max(h, 2.5) * max(n, 1) * 0.6, 2), round(p.y + h, 2)]
        if etype == "MTEXT" and hasattr(entity.dxf, "insert"):
            p = entity.dxf.insert
            h = getattr(entity.dxf, "char_height", 2.5) or 2.5
            return [round(p.x, 2), round(p.y, 2),
                    round(p.x + h * 10, 2), round(p.y + h * 2, 2)]
    except Exception:                  # noqa: BLE001 —— 下面统一记账，不是静默
        if on_fail is not None:
            on_fail("dxf_attr")
    try:
        from ezdxf.bbox import extents
        box = extents([entity])
        if box.has_data:
            return [round(box.extmin.x, 2), round(box.extmin.y, 2),
                    round(box.extmax.x, 2), round(box.extmax.y, 2)]
    except Exception:                  # noqa: BLE001
        if on_fail is not None:
            on_fail("bbox_extents")
    # 哨兵值：零框 = "没有位置锚"。下游 crosscheck._has_pos 明确识别它并把该 token
    # 单独成簇（fail-closed），所以这不是"静默给错坐标"，而是显式约定。
    # 真正要防的是"没人知道有多少个走了这条路"——由 read() 的 bbox_fallback 计数负责。
    return [0.0, 0.0, 0.0, 0.0]


def read(path, max_entities=None):
    """读取 DXF：返回 {tokens, stats, layers, errors}。

    tokens: 统一格式（TEXT/MTEXT/DIMENSION 的文字部分）
    stats:  图元类型计数（⑥计数发现法）
    """
    import ezdxf
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()

    tokens = []
    stats = {}
    layers = {}
    errors = []
    bbox_fallback = {"dxf_attr": 0, "bbox_extents": 0}

    def _bump(reason):
        bbox_fallback[reason] = bbox_fallback.get(reason, 0) + 1
    n = 0
    for e in msp:
        n += 1
        if max_entities and n > max_entities:
            break
        etype = e.dxftype()
        stats[etype] = stats.get(etype, 0) + 1
        layer = getattr(e.dxf, "layer", "0")
        layers[layer] = layers.get(layer, 0) + 1

        text = None
        if etype == "TEXT":
            text = e.dxf.text
        elif etype == "MTEXT":
            text = e.text
        elif etype == "DIMENSION":
            # 尺寸实体的测量值 + 覆盖文字
            try:
                text = e.dxf.get("text", None)
                if not text or text in ("<>", ""):
                    m = e.get_measurement()
                    if isinstance(m, (int, float)):
                        text = "%.2f" % m
            except Exception as ex:
                errors.append("DIMENSION测量失败: %s" % ex)
        elif etype in ("ATTRIB", "ATTDEF"):
            text = getattr(e.dxf, "text", None)
        elif etype == "ACAD_PROXY_ENTITY":
            # 代理实体：⑥已验证需专门解码，这里只计数不解析
            errors.append("代理实体(未解码): layer=%s" % layer)
            continue

        if text:
            decoded = decode_cad_text(str(text))
            if decoded:
                _bb = _bbox_of(e, _bump)
                tokens.append({
                    "text": decoded,
                    "bbox": _bb,
                    # 显式标记"有没有位置锚"，别让下游靠零框去猜（方案 §7.5 silent degradation）
                    "has_pos": _bb != [0.0, 0.0, 0.0, 0.0],
                    "page": 1,
                    "engine": "dxf",
                    "entity": etype,
                    "layer": layer,
                })
    n_no_pos = sum(1 for t in tokens if not t.get("has_pos"))
    return {"tokens": tokens, "stats": stats, "layers": layers,
            "errors": errors[:20], "n_entities": n,
            # 吞掉的异常必须留数（方案 §5.6：except-pass 加计数器，manifest 写 skipped）
            "bbox_fallback": dict(bbox_fallback,
                                  total=bbox_fallback["dxf_attr"] + bbox_fallback["bbox_extents"]),
            "n_tokens_without_pos": n_no_pos}


def split_dims(tokens):
    """把 token 分成"尺寸类"与"文字类"（尺寸类=含数字或公差符号）。"""
    dims, texts = [], []
    for t in tokens:
        s = t["text"]
        if re.search(r"\d", s):
            dims.append(t)
        else:
            texts.append(t)
    return dims, texts


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    out = read(args[0])
    print("[dxf] 图元 %d 个, token %d 条" % (out["n_entities"], len(out["tokens"])))
    print("[dxf] 类型:", dict(sorted(out["stats"].items(), key=lambda x: -x[1])[:6]))
    print("[dxf] 图层:", dict(sorted(out["layers"].items(), key=lambda x: -x[1])[:5]))
    if out["errors"]:
        print("[dxf] 告警:", out["errors"][:3])
    dims, texts = split_dims(out["tokens"])
    print("[dxf] 尺寸类 %d 条 / 文字类 %d 条" % (len(dims), len(texts)))
    for t in dims[:8]:
        print("   dim %-16r bbox=%s layer=%s" % (t["text"][:14], t["bbox"], t["layer"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
