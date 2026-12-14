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

# ---------------------------------------------------------------- 单位
# $INSUNITS → (单位名, 1 个图形单位等于多少 mm)
# 只登记图纸里真实会出现的；**未登记的码一律 unit_unknown**，不猜。
_UNITS = {
    1: ("in", 25.4),
    2: ("ft", 304.8),
    4: ("mm", 1.0),
    5: ("cm", 10.0),
    6: ("m", 1000.0),
    7: ("km", 1000000.0),
    8: ("uin", 25.4e-6),      # microinch
    9: ("mil", 0.0254),
    10: ("yd", 914.4),
    14: ("dm", 100.0),
}


def read_units(doc):
    """读 $INSUNITS。**只读不换算** —— 下游 bbox 一律 page_px@300，改坐标语义会连锁破坏坐标契约。

    $INSUNITS=0（未指定，本批 557 的真实值）必须报 unit_unknown，
    不许默认 mm —— 否则英制图会静默错 25.4 倍。
    """
    try:
        raw = int(doc.header.get("$INSUNITS", 0) or 0)
    except Exception:                   # noqa: BLE001 —— header 坏掉按"未指定"处理并留痕
        raw = 0
    info = _UNITS.get(raw)
    if info is None:
        return {"insunits": raw, "unit": None, "unit_mm": None, "unit_unknown": True}
    return {"insunits": raw, "unit": info[0], "unit_mm": info[1], "unit_unknown": False}


# ---------------------------------------------------------------- 块展开
MAX_BLOCK_DEPTH = 8          # 嵌套上限：正常标题栏 ≤3 层，8 层已是病态
MAX_EXPANDED = 200000        # 展开后实体硬顶，防自引用块爆炸


def _walk(entities, depth=0, stack=(), block_name=None, errors=None, budget=None):
    """递归遍历实体，遇 INSERT 用 virtual_entities() 展开（ezdxf 会做完 insert/rotation/scale 变换）。

    yield (entity, depth, block_name)。
    · stack 记录祖先块名，防自引用/循环
    · depth 超上限或循环 → 记 errors 并跳过该块（**不静默**）
    """
    if errors is None:
        errors = []
    if budget is None:
        budget = [MAX_EXPANDED]
    for e in entities:
        budget[0] -= 1
        if budget[0] < 0:
            errors.append("展开实体超上限 %d，截断" % MAX_EXPANDED)
            return
        yield e, depth, block_name
        if e.dxftype() != "INSERT":
            continue
        name = getattr(e.dxf, "name", "") or ""
        if depth + 1 > MAX_BLOCK_DEPTH:
            errors.append("块嵌套深度超上限 %d（%s）" % (MAX_BLOCK_DEPTH, name))
            continue
        if name in stack:
            errors.append("块自引用/循环（%s）" % name)
            continue
        try:
            subs = list(e.virtual_entities())
        except Exception as ex:         # noqa: BLE001 —— 展开失败要记账，不许当没这块
            errors.append("块展开失败 %s: %s" % (name, ex))
            continue
        for item in _walk(subs, depth + 1, stack + (name,), name, errors, budget):
            yield item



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
    """读取 DXF：返回 {tokens, stats, layers, errors, unit...}。

    tokens: 统一格式（TEXT/MTEXT/DIMENSION/ATTRIB 的文字部分，**含块内**）
    stats:  图元类型计数（⑥计数发现法，含展开后的块内实体）
    单位:   unit / unit_mm / unit_unknown / insunits —— **只读不换算**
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
    n = 0                 # 顶层实体数（保持原语义：run_per_demand 用它判 outlined）
    n_expanded = 0        # 展开后实体总数（含块内）
    for e, depth, bname in _walk(msp, errors=errors):
        n_expanded += 1
        if depth == 0:
            n += 1
            if max_entities and n > max_entities:
                break
        etype = e.dxftype()
        stats[etype] = stats.get(etype, 0) + 1
        layer = getattr(e.dxf, "layer", "0")
        layers[layer] = layers.get(layer, 0) + 1

        text = None
        attrs = []
        # DIMENSION 的原始文字与「是否用测量值填过 <>」要一起带出去：
        # `4-<>` 填成 `4-3.5` 后，下游 `parse_dimension` 会按 P2-A6 判成**范围**
        # （4 到 3.5），而真实语义是「4 处 3.5」。不带原始标记就无法纠正。
        _dmeta = {}
        if etype == "TEXT":
            text = e.dxf.text
        elif etype == "MTEXT":
            text = e.text
        elif etype == "DIMENSION":
            # 尺寸实体的测量值 + 覆盖文字。
            # `<>` 是 AutoCAD 的**测量值占位符**："这个数值由几何决定，图上不写字"。
            # 8 557 实测 40 个 DIMENSION 带 `<>`（`<>%%P0.3`、`6-<>%%P0.2`、`4-<>`）。
            # 旧实现只处理 `text == "<>"` 完全相等的情况，`<>%%P0.3` 这种**部分含**
            # 的一个都不认，全部返回 None → 契约里 44 条"空尺寸"混在 DIRECT 里。
            # 现在：按 dimdec（图纸规定的小数位）把测量值填回 `<>` 位置。
            try:
                text = e.dxf.get("text", None)
            except Exception:
                text = None
            _dmeta["dim_text_raw"] = str(text) if text else ""
            try:
                m = e.get_measurement()
            except Exception as ex:
                m = None
                errors.append("DIMENSION测量失败: %s" % ex)
            if isinstance(m, (int, float)):
                dec = 1
                try:
                    _st = doc.dimstyles.get(e.dxf.dimstyle)
                    dec = int(_st.dxf.get("dimdec", 1))
                except Exception:
                    pass
                dec = max(0, min(dec, 6))
                val = ("%." + str(dec) + "f") % m
                if not text or text in ("<>", ""):
                    text = val
                    _dmeta["dim_filled"] = True
                elif "<>" in text:
                    # 记录替换前的原值，便于复核（`6.5234375` → `6.5`）
                    text = text.replace("<>", val)
                    _dmeta["dim_filled"] = True
        elif etype in ("ATTRIB", "ATTDEF"):
            text = getattr(e.dxf, "text", None)
        elif etype == "INSERT":
            # 块属性值不在 virtual_entities 里，要单独收（标题栏件号/材料常走 ATTRIB）
            try:
                attrs = list(getattr(e, "attribs", []) or [])
            except Exception as ex:
                errors.append("块属性读取失败: %s" % ex)
        elif etype == "ACAD_PROXY_ENTITY":
            # 代理实体：⑥已验证需专门解码，这里只计数不解析（本批 3 份 DWG 实测 0 个）
            errors.append("代理实体(未解码): layer=%s" % layer)
            continue

        if text:
            decoded = decode_cad_text(str(text))
            if decoded:
                _bb = _bbox_of(e, _bump)
                tok = {
                    "text": decoded,
                    "bbox": _bb,
                    # 显式标记"有没有位置锚"，别让下游靠零框去猜（方案 §7.5 silent degradation）
                    "has_pos": _bb != [0.0, 0.0, 0.0, 0.0],
                    "page": 1,
                    "engine": "dxf",
                    "entity": etype,
                    "layer": layer,
                }
                if depth > 0:
                    tok["from_block"] = True
                    tok["block_name"] = bname
                    tok["depth"] = depth
                if _dmeta:
                    tok.update(_dmeta)
                tokens.append(tok)
        for a in attrs:
            at = getattr(a.dxf, "text", None)
            if not at:
                continue
            decoded = decode_cad_text(str(at))
            if not decoded:
                continue
            _bb = _bbox_of(a, _bump)
            tok = {"text": decoded, "bbox": _bb,
                   "has_pos": _bb != [0.0, 0.0, 0.0, 0.0],
                   "page": 1, "engine": "dxf", "entity": "ATTRIB", "layer": layer,
                   "from_block": True, "block_name": bname, "depth": depth + 1,
                   "attrib_tag": getattr(a.dxf, "tag", None)}
            tokens.append(tok)

    n_no_pos = sum(1 for t in tokens if not t.get("has_pos"))
    out = {"tokens": tokens, "stats": stats, "layers": layers,
           "errors": errors[:20], "n_entities": n, "n_entities_expanded": n_expanded,
           # 吞掉的异常必须留数（方案 §5.6：except-pass 加计数器，manifest 写 skipped）
           "bbox_fallback": dict(bbox_fallback,
                                 total=bbox_fallback["dxf_attr"] + bbox_fallback["bbox_extents"]),
           "n_tokens_without_pos": n_no_pos,
           "n_from_block": sum(1 for t in tokens if t.get("from_block"))}
    out.update(read_units(doc))
    return out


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
