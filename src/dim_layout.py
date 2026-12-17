# -*- coding: utf-8 -*-
"""dim_layout.py — ① 通道「位置语义明细」层（2026-12-17 升级试点）。

## 为什么需要这一层

① 通道（矢量+文字层直读）过去只产散 token：有 bbox 和粗粒度 pos_group，
但没有回答"这条尺寸在整图什么位置、量的是什么、依据什么、能不能指到边"。
结果就是：明细再准也拼不回原图、向上游讲不清。本层把每条明细补齐：

    band          带区（顶部标题/基准区 / 视图区 / 底部技术要求区 / 两侧说明区）
    region        区段（带区 × 左/中/右）
    orient        方位（横向/纵向/未知）——事实描述，来自 bbox 宽高比，不冒充尺寸线方向
    semantic_role 语义角色（外廓跨距/细部/标题栏字段/技术要求/…）
    role_cn       角色中文
    confidence    high/medium/low（规则命中 vs 启发）
    evidence      规则链（每条都可回查）
    gb_basis      国标依据（可查性分级，confirmed=false 需复核）
    edge_claim    指边能力等级（none/degraded/closed）——诚实，不伪造边 id
    needs_human   low 强制人工确认

## 纪律（对齐交付包《图文全矢量解析方法论》§6 能力边界）
  1. **不伪造指边**：主项目当前不提取尺寸界线/延伸线几何，edge_claim 只能是
     'degraded'（有位置角色）或 'none'（信息不足）；绝不写 target_edge id。
  2. **事实与猜测分离**：band/region/orient 是坐标事实；semantic_role 是可解释推断，
     用 confidence 与 evidence 明示，low 一律 needs_human。
  3. **纯函数、零 IO、确定性**：同一 item 必得同一结果，不读模型/不读文件。
  4. **不参与判定**：本层只加展示/解释字段，不改 status / review_required /
     dimension —— 是否与坐人工仍由既有链路决定（low 只是"建议人工"，不越权）。

## 规则来源
交付包 `semantic_result.json` / `semantic_layer.py`（R1 方位、R3 值、R10 非度量自证、
R12 关联原语完备性）的降级移植：去掉依赖尺寸线几何的部分，只保留能从
bbox/token/domain/dimension 稳健推出的部分。
"""
import re

# 带区：按 bbox 中心 y 落在页高的相对位置切分（坐标事实，不含语义假设）
_BAND_TOP = 0.20
_BAND_BOTTOM = 0.82

# 语义角色中文表
_ROLE_CN = {
    "overall_span": "外廓跨距",
    "major_section": "主断面尺寸",
    "cavity_span": "腔体跨距",
    "wall_run": "壁段/壁厚",
    "detail_small": "细部尺寸",
    "title_field": "标题栏字段",
    "tech_note": "技术要求/说明",
    "bom_item": "明细栏条目",
    "aux_mark": "辅助标注(序号/符号)",
    "unknown": "未归类",
}

# 国标依据（confirmed=false 一律需人工核对原文条款）
_GB = {
    "dimension": "GB/T 4458.4-2003 尺寸注法（待核,confirmed=false）",
    "tolerance": "GB/T 4458.5-2003 公差注法（待核,confirmed=false）",
    "title_field": "GB/T 14689 图纸幅面与标题栏（待核,confirmed=false）",
    "tech_note": "GB/T 10609 技术制图通用要求（待核,confirmed=false）",
}


def _center(bbox):
    try:
        return ((float(bbox[0]) + float(bbox[2])) / 2.0,
                (float(bbox[1]) + float(bbox[3])) / 2.0)
    except (TypeError, ValueError, IndexError):
        return None


def band_of(bbox, img_size):
    """带区：坐标事实。顶部/底部按比例切，中段为视图区。"""
    c = _center(bbox)
    if not c or not img_size or not img_size[1]:
        return "未知区"
    y = c[1] / float(img_size[1])
    if y < _BAND_TOP:
        return "顶部标题/基准区"
    if y > _BAND_BOTTOM:
        return "底部技术要求区"
    return "视图区"


def region_of(bbox, img_size):
    """区段：带区 × 左/中/右。"""
    c = _center(bbox)
    if not c or not img_size or not img_size[0]:
        return "未知"
    x = c[0] / float(img_size[0])
    seg = "左段" if x < 0.33 else ("中段" if x < 0.67 else "右段")
    return band_of(bbox, img_size) + "·" + seg


def orient_of(bbox):
    """方位：bbox 宽高比推横向/纵向——这是字的排布方向，不是尺寸线方向。"""
    if not bbox or len(bbox) < 4:
        return "未知"
    try:
        w = abs(float(bbox[2]) - float(bbox[0]))
        h = abs(float(bbox[3]) - float(bbox[1]))
    except (TypeError, ValueError):
        return "未知"
    if h <= 0 or w <= 0:
        return "未知"
    r = w / h
    if r >= 1.6:
        return "横向"
    if r <= 0.625:
        return "纵向"
    return "方域"


def role_of(item, band, img_size):
    """语义角色：domain/status/位置 → 角色 + 置信 + 规则链。可解释推断。"""
    tok = (item.get("token") or "").strip()
    dom = item.get("domain") or ""
    dim = item.get("dimension") or {}
    nom = dim.get("nominal")
    ev = []
    role, conf = None, "low"

    # R-标题栏：顶部区 + 非尺寸域 且有 alphanumeric → 标题栏字段
    if band == "顶部标题/基准区" and dom in ("text", "kv", "drawing_no", "date",
                                              "scale", "material", "text_en"):
        role, conf = "title_field", "high"
        ev.append("R-TITLE:顶部区+非尺寸域→标题栏字段")
    # R-技术：底部区 + 文本 → 技术要求
    elif band == "底部技术要求区" and dom in ("text", "text_en", "other"):
        role, conf = "tech_note", "medium"
        ev.append("R-TECH:底部区+文本→技术要求")
    # R-BOM：明细栏域
    elif dom in ("bom", "seq_mark", "aux"):
        role, conf = "aux_mark", "medium"
        ev.append("R-AUX:辅助域(%s)→辅助标注" % dom)
    # R-DATUM：单字母基准符号（A/B/C…）——图上到处都是，非尺寸
    elif len(tok) <= 2 and re.fullmatch(r"[A-Za-zØ∅φΦ]", tok):
        role, conf = "aux_mark", "high"
        ev.append("R-DATUM:单字母基准符号→辅助标注(非尺寸)")
    # R-TEXT：视图区/其它区的自由文本（定位孔说明等）
    elif dom in ("text", "text_en", "other") and len(tok) > 1:
        role, conf = "tech_note", "low"
        ev.append("R-TEXT:自由文本→说明候选(就近推断,需确认)")
    # R1/R3：尺寸域，按值相对页宽分角色（降级版：无轮廓环，不指具体特征）
    elif dom == "dimension" and nom is not None:
        try:
            v = abs(float(nom))
        except (TypeError, ValueError):
            v = 0.0
        if v >= 200:
            role, conf = "overall_span", "medium"
            ev.append("R3:大值(≥200)→外廓跨距候选")
        elif v >= 60:
            role, conf = "major_section", "medium"
            ev.append("R3:中值(60~200)→主断面/腔体跨距候选")
        elif v > 0:
            role, conf = "detail_small", "low"
            ev.append("R3:小值(<60)→细部尺寸(就近推断,需确认)")
        ev.append("R1:方位=坐标事实,非尺寸线方向")
    elif dom == "tolerance" or (isinstance(tok, str) and ("±" in tok or re.search(r"[+\-]\s*\d", tok))):
        role, conf = "detail_small", "medium"
        ev.append("R-TOL:公差带残片→细部/公差")

    if role is None:
        role, conf = "unknown", "low"
        ev.append("R-NONE:信息不足,不推断")
    return role, conf, ev


def gb_of(dom, role):
    if role in ("title_field",):
        return _GB["title_field"]
    if role in ("tech_note",):
        return _GB["tech_note"]
    if dom in ("tolerance",):
        return _GB["tolerance"]
    if dom == "dimension":
        return _GB["dimension"]
    return None


def describe(item, img_size=None):
    """产出一条 position_semantics 明细（纯函数）。

    item: contract 内部 item dict（需 token/domain/dimension/bbox）
    img_size: (W, H) 页面像素尺寸
    返回 dict（可直接进契约字段出口）。
    """
    bbox = item.get("bbox")
    band = band_of(bbox, img_size)
    region = region_of(bbox, img_size)
    orient = orient_of(bbox)
    role, conf, ev = role_of(item, band, img_size)
    dom = item.get("domain") or ""

    # 指边能力：当前不产尺寸界线/延伸线几何 → 永不宣称 closed
    # 有尺寸域 + bbox 事实 → degraded（能给位置角色，不能给边 id）
    if dom in ("dimension", "tolerance") and bbox and any(bbox):
        edge_claim = "degraded"
    else:
        edge_claim = "none"
    ev.append("R12:无尺寸界线几何→edge_claim=%s(不伪造指边)" % edge_claim)

    return {
        "band": band,
        "region": region,
        "orient": orient,
        "semantic_role": role,
        "role_cn": _ROLE_CN.get(role, role),
        "confidence": conf,
        "evidence": ev,
        "gb_basis": gb_of(dom, role),
        "edge_claim": edge_claim,
        "needs_human": conf == "low",
    }


def describe_all(items, img_size=None):
    """批量：逐条 describe，返回 {item_id: detail}（id 缺省用索引）。"""
    out = {}
    for i, it in enumerate(items or []):
        key = it.get("id") or ("idx%d" % i)
        out[key] = describe(it, img_size)
    return out


def summary(details):
    """统计：给整页图解的置信/角色分布用。"""
    n = len(details)
    conf = {"high": 0, "medium": 0, "low": 0}
    roles = {}
    edges = {"none": 0, "degraded": 0, "closed": 0}
    for d in details.values():
        conf[d.get("confidence", "low")] = conf.get(d.get("confidence", "low"), 0) + 1
        r = d.get("semantic_role", "unknown")
        roles[r] = roles.get(r, 0) + 1
        edges[d.get("edge_claim", "none")] = edges.get(d.get("edge_claim", "none"), 0) + 1
    return {"n": n, "confidence": conf, "roles": roles, "edge_claim": edges}


if __name__ == "__main__":
    demo = {"token": "310.2", "domain": "dimension",
            "dimension": {"nominal": "310.2"},
            "bbox": [1166, 302, 1297, 345]}
    import json
    print(json.dumps(describe(demo, (3508, 2480)), ensure_ascii=False, indent=1))
