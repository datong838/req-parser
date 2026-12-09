# -*- coding: utf-8 -*-
"""特征提取（D3 最小闭环）：先只做「孔」。

为什么从孔开始
--------------
孔是唯一能在 DXF 里两端都有硬证据的特征：
  - 文字侧：`φ62 f7` 这样的标注
  - 几何侧：半径 = 62/2 的 CIRCLE
两者独立，可以互相佐证——这正是 CGR（接地率）要的"换通道复核"。
其他特征（槽/花键/螺纹）要么缺几何、要么要语义，留到后面。

诚实边界
--------
39 条 φ 标注里只有 18 条能配上圆（46%）。
配不上的多由**剖视图两平行线**表达（T04 整张图没有圆），或标注引用的是螺纹大径。
这些**不丢**：作为 `status=unknown` 产出，附 reason。未知是一等公民（方案 §8.1）。
"""

import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dim_text
import evidence as evd
import lexicon
import title_block
import tol_compare as tc

# φ62 / Φ62 / Ø62 / %%c62，后面可跟公差（f7 / H10 / +0.028/+0.003 / ±0.1）
_DIA = re.compile(r"^[φΦØø]\s*([0-9]+(?:\.[0-9]+)?)\s*(.*)$")
CIRCLE_TOL = 0.35      # mm，标注直径与圆直径的匹配容差

# 缺口③：本版本明确不做、并在对外文档以「能力边界表」披露的能力（方案 §10）
DEFERRED = ["projection_inference", "shape_semantics"]

# 标题栏属性字段名（图上原文，换企业模板时改这里或 config/template.json）
_TB_NO = "图样代号"
_TB_NAME = "图样名称"
_TB_MAT = "产品名称或材料标记"
_TB_SCALE = "比例"
FRAME_HIT_TOL = 30.0   # mm，标题栏插入点落进图框的容差（块基点常压在框线附近）


# ---------------- 零件维度（v1.1.0）：一份 DXF 可含 N 张图纸 / M 个零件 ----------------

def _frame_of_point(pt, frames, tol=FRAME_HIT_TOL):
    """标题栏插入点归属哪个图框：框内（含容差）取面积最小者，都不在则取中心最近者。

    为什么"取面积最小"：图框可能重叠（装配图套零件图），标题栏属于最内层那张。
    """
    x, y = pt
    best, best_area = None, None
    for i, f in enumerate(frames, 1):
        x0, y0, x1, y1 = f["box"]
        if (x0 - tol <= x <= x1 + tol) and (y0 - tol <= y <= y1 + tol):
            area = (x1 - x0) * (y1 - y0)
            if best is None or area < best_area:
                best, best_area = i, area
    if best is not None:
        return best
    if not frames:
        return None
    cx, cy = x, y
    d = []
    for i, f in enumerate(frames, 1):
        x0, y0, x1, y1 = f["box"]
        d.append(((cx - (x0 + x1) / 2) ** 2 + (cy - (y0 + y1) / 2) ** 2, i))
    d.sort()
    return d[0][1]


def _attrib_prov(block, tag, activity="normalize", agent="feature_extract/1"):
    h = (block.get("attrib_refs") or {}).get(tag, "")
    return {"channel": "dxf", "ref": "dxf:attrib@%s#%s" % (h or block.get("handle", ""), tag),
            "activity": activity, "agent": agent}


def _field(values, provs, what):
    """一张图纸上同一字段可能读到 0/1/N 个值 → field_string。

    0 个：unknown（未知是一等公民，不给默认值）
    1 个：confirmed
    N 个且相同：confirmed（多框互证）
    N 个且不同：conflict（不许挑一个当真）
    """
    uniq = []
    for v in values:
        if v and v not in uniq:
            uniq.append(v)
    if not uniq:
        return {"value": None, "status": "unknown",
                "reason": "标题栏未读到「%s」" % what,
                "provenance": provs[:1] or [{"channel": "dxf", "ref": "dxf:title_block",
                                             "activity": "normalize",
                                             "agent": "feature_extract/1"}]}
    if len(uniq) == 1:
        return {"value": uniq[0], "status": "confirmed", "provenance": provs}
    return {"value": None, "status": "conflict",
            "reason": "多个图框的「%s」不一致：%s——不猜哪个对，交人裁决"
                      % (what, " / ".join(uniq)),
            "provenance": provs}



def _thresholds_echo():
    """把 assumed/measured 阈值回显进契约（方案 §6.3：静默的假设比错误的假设更贵）。

    只回显这两类：`geom`/`gb` 有外部依据，客户不需要知道我们用了哪个常数；
    `assumed` 是我们拍的、`measured` 是我们量的——**这两类必须让下游看得见**，
    否则客户拿到一个数，无法判断它是规范推出来的还是拍脑袋定的。
    """
    import settings
    vals = settings.thresholds()["values"]
    out = {}
    for k, m in sorted(settings.assumed_or_measured().items()):
        out[k] = {"value": vals.get(k), "source": (m or {}).get("source"),
                  "expires": (m or {}).get("expires")}
    return out


def split_parts(msp, frames, blocks=None):
    """按图样代号把图框聚成零件。→ {"parts", "frame_part", "stats"}

    规则（全部来自实测，不认字面量）：
      - 同一「图样代号」出现在多个图框 = 同一零件的多张图（多视图/多页）→ 合并，
        frames 记录占用的图框号。**不拆成多个零件**，也不许因此产出两份契约。
      - 读不到代号 → 该图框独立成件，part_id 退化为 `frameNN`。不猜、不按"名字像"
        合并（治 C①：规则修复变成编造）。
      - 材料/比例等多图框字段走 _field：值不同即 conflict。
    """
    if not frames:
        return {"parts": [], "frame_part": {},
                "stats": {"title_blocks": 0, "parts": 0, "no_drawing_no": 0}}
    if blocks is None:
        blocks = title_block.read_title_blocks(msp)

    per_frame = {i: [] for i in range(1, len(frames) + 1)}
    for b in blocks:
        fi = _frame_of_point(b["insert"], frames)
        if fi:
            per_frame[fi].append(b)

    frame_no, frame_data = {}, {}
    no_cnt = 0
    for fi in sorted(per_frame):
        bs = per_frame[fi]
        no = ""
        for b in bs:
            no = (b["attribs"].get(_TB_NO) or "").strip()
            if no:
                break
        frame_no[fi] = no
        if not no and not bs:
            no_cnt += 1
        frame_data[fi] = {"blocks": bs, "no": no}

    # 代号 → 图框号集合（无代号的每帧独立）
    groups = {}
    for fi in sorted(frame_data):
        no = frame_data[fi]["no"]
        key = no if no else "frame%02d" % fi
        groups.setdefault(key, []).append(fi)

    parts, frame_part = [], {}
    for pid in sorted(groups, key=lambda k: (min(groups[k]), k)):
        fis = sorted(groups[pid])
        for fi in fis:
            frame_part[fi] = pid
        provs_no, provs_name, provs_mat, provs_scale = [], [], [], []
        vals = {"no": [], "name": [], "mat": [], "scale": []}
        for fi in fis:
            for b in frame_data[fi]["blocks"]:
                at = b["attribs"]
                for key, tag, bucket in (("no", _TB_NO, provs_no),
                                         ("name", _TB_NAME, provs_name),
                                         ("mat", _TB_MAT, provs_mat),
                                         ("scale", _TB_SCALE, provs_scale)):
                    v = (at.get(tag) or "").strip()
                    if v:
                        vals[key].append(v)
                        bucket.append(_attrib_prov(b, tag))
        box = [min(frames[fi - 1]["box"][0] for fi in fis),
               min(frames[fi - 1]["box"][1] for fi in fis),
               max(frames[fi - 1]["box"][2] for fi in fis),
               max(frames[fi - 1]["box"][3] for fi in fis)]
        parts.append({
            "part_id": pid,
            "drawing_no": _field(vals["no"], provs_no, _TB_NO),
            "name": _field(vals["name"], provs_name, _TB_NAME),
            "frames": fis,
            "bbox": [round(v, 2) for v in box],
            "material": _field(vals["mat"], provs_mat, _TB_MAT),
            "scale": _field(vals["scale"], provs_scale, _TB_SCALE),
        })

    return {"parts": parts, "frame_part": frame_part,
            "stats": {"title_blocks": len(blocks), "parts": len(parts),
                      "no_drawing_no": no_cnt}}


def _circle_bbox(cx, cy, r):
    return [round(cx - r, 2), round(cy - r, 2), round(cx + r, 2), round(cy + r, 2)]


def _text_bbox(pos, w=12.0, h=6.0):
    x, y = pos
    return [round(x, 2), round(y, 2), round(x + w, 2), round(y + h, 2)]


def _ent_bbox(entity):
    """实体的真实包围盒（WCS）。→ [x0,y0,x1,y1] 或 None。

    为什么需要它：没有匹配圆的特征，`anchor.bbox` 之前用 `_text_bbox(pos)`
    （按 12×6mm 估的固定框），与证据实体（DIMENSION）的真实包围盒对不上，
    HAR（伪造率）会正确地把它判成"坐标与证据不符"——实测 21/100。
    锚点必须指向**证据所在的真实位置**，不能自己估一个。
    """
    try:
        from ezdxf import bbox as _bb
        b = _bb.extents([entity])
        if b.has_data:
            return [round(b.extmin.x, 2), round(b.extmin.y, 2),
                    round(b.extmax.x, 2), round(b.extmax.y, 2)]
    except Exception:                  # noqa: BLE001 —— 算不出就说算不出，由调用方兜底
        pass
    return None


def _views_for(entities, origin, frame_box=None):
    """给本图框切视图，产出 v2 的 view 对象（type 未知就 unknown，不猜）。

    2026-11-26 修：`view_split.split_views` 返回的键是 `box`，这里一直读 `bbox`，
    于是每个图框都被判成"切不出视图"，退化成一个 `[0,0,1,1]` 的假视图——
    契约里 6 个视图全是假 bbox，anchor 归属也全落到 V1。
    这是"判据与实现字段名不同源"的典型（D⑤ 坐标基准不统一）：
    校验能过、报告能出、数字全错。现在兼容两种键名，并拒绝退化包围盒。
    """
    import view_split as vs
    out = []
    try:
        r = vs.split_views(entities)
    except Exception:                    # noqa: BLE001
        r = {"views": []}
    for v in r.get("views") or []:
        bb = v.get("bbox") or v.get("box")
        if not bb or len(bb) != 4:
            continue
        x0, y0, x1, y1 = [float(x) for x in bb]
        if (x1 - x0) <= 1.0 and (y1 - y0) <= 1.0:
            continue                       # 宽高都不到 1mm 的"视图"是噪声，不是视图
        out.append({"view_id": "V%d" % (len(out) + 1), "type": "unknown", "page": 1,
                    "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                    "role": "display_only"})
    if not out:
        # Schema 要求 minItems=1。退化视图的 bbox 用**图框真实范围**，
        # 绝不用 [0,0,1,1]：假坐标比没有更糟，它会让人以为视图在那个位置。
        bb = list(frame_box) if frame_box else [_union_box(entities)]
        bb = bb[0] if isinstance(bb[0], list) else bb
        out.append({"view_id": "V1", "type": "unknown", "page": 1,
                    "bbox": [round(float(x), 2) for x in bb], "role": "display_only"})
    return out


def _union_box(entities):
    """实体并集包围盒（退化视图用）。算不出来就返回 0 尺寸，交给 lint 拦。"""
    boxes = []
    try:
        from ezdxf import bbox as _bb
        for e in entities:
            try:
                b = _bb.extents([e])
                if b.has_data:
                    boxes.append([b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y])
            except Exception:            # noqa: BLE001
                continue
    except Exception:                    # noqa: BLE001
        pass
    if not boxes:
        return [0.0, 0.0, 0.0, 0.0]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _view_of(pos, views):
    x, y = pos
    for v in views:
        x0, y0, x1, y1 = v["bbox"]
        if x0 - 5 <= x <= x1 + 5 and y0 - 5 <= y <= y1 + 5:
            return v["view_id"]
    return views[0]["view_id"]


def field_cgr_detail(feats):
    """→ {field: {confirmed, inferred, unknown, conflict, total}}。

    为什么要分字段：CGR 汇总成一个小数会掩盖"哪一项能交付"。
    实测这张图 dia 39/39 全确认、kind 18/39 只有推断——汇总 0.33 会让人以为全废，
    实际上数值部分完全可以拿去报价。
    """
    out = {}
    for k in ("dia", "kind", "tol"):
        c = {"confirmed": 0, "inferred": 0, "unknown": 0, "conflict": 0, "total": 0}
        for f in feats or []:
            c["total"] += 1
            v = (f.get("field_status") or {}).get(k)
            if v in c:
                c[v] += 1
        out[k] = c
    return out


def field_cgr(feats, include_inferred=False):
    """字段级接地率 = 已确认字段 / 全部字段（dia/kind/tol 三个叶子）。

    为什么不按 feature 算：一条 φ 标注的数值来自 CAD measurement（硬数据），
    类型却要几何佐证。按整条算会把"数值确定、类型未知"算成 0，
    把已经能交付的 39 个直径一起丢掉（实测：整条 16/39=0.41，字段 94/117=0.80）。
    """
    ok_set = ("confirmed", "inferred") if include_inferred else ("confirmed",)
    leaves = ok = 0
    for f in feats or []:
        fs = f.get("field_status") or {}
        for k in ("dia", "kind", "tol"):
            leaves += 1
            if fs.get(k) in ok_set:
                ok += 1
    return (ok / float(leaves)) if leaves else 0.0


def extract(dxf_path, doc=None):
    """→ {"features", "views", "stats", "doc_id"}"""
    import ezdxf
    from frames import split_by_frames

    if doc is None:
        doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    frames = split_by_frames(msp)
    part_info = split_parts(msp, frames)
    frame_part = part_info["frame_part"]

    feats, all_views, stats = [], [], {
        "frames": len(frames), "phi_dims": 0,
        "confirmed": 0, "unknown": 0, "conflict": 0, "dia_override": 0,
        "no_circle": 0, "circle_mismatch": 0,
        "parts": len(part_info["parts"]),
    }

    fi = 0
    for f in frames:
        xi = max(1, min(len(frames), frames.index(f) + 1))
        views = _views_for(f["entities"], f["origin"], f.get("box"))
        for v in views:
            vv = dict(v)
            vv["view_id"] = "F%d-%s" % (xi, v["view_id"])
            all_views.append(vv)
        vmap = {"V%d" % (i + 1): "F%d-V%d" % (xi, i + 1) for i in range(len(views))}

        circles = []
        for e in f["entities"]:
            if e.dxftype() != "CIRCLE":
                continue
            c = e.dxf.center
            circles.append({"dia": round(e.dxf.radius * 2, 3), "cx": c.x, "cy": c.y,
                            "r": e.dxf.radius, "handle": e.dxf.handle})

        # ---- 通道可用性：本图框的 φ 标注是否使用 dimtype 直径位 ----
        # 开发集 T01–T05 实测：39 条 φ 里 37 条 dimtype=线性（用 %%c 前缀表达直径），
        # 该通道在此类图上不可用——强行投反对票会制造 37 条假 CONFLICT。
        # 留出集 5 组实测：60%+ 带直径位 → 可用。
        # 阈值取 0.5：一半以上 φ 标注带直径位，才认为这张图"用这个位"。
        _n_phi = _n_dia_bit = 0
        for e in f["entities"]:
            if e.dxftype() != "DIMENSION":
                continue
            _raw = e.dxf.get("text", None)
            _plain = dim_text.plain(_raw, None) if _raw else None
            if _plain and _DIA.match(_plain.strip()):
                _n_phi += 1
                if getattr(e.dxf, "dimtype", 0) & 0x80:
                    _n_dia_bit += 1
        dimtype_usable = _n_phi > 0 and (_n_dia_bit / float(_n_phi)) >= 0.5
        if _n_phi:
            stats["dimtype_dia_ratio"] = round(_n_dia_bit / float(_n_phi), 3)

        for e in f["entities"]:
            if e.dxftype() != "DIMENSION":
                continue
            raw = e.dxf.get("text", None)
            plain = dim_text.plain(raw, e.get_measurement())
            if not plain:
                continue
            m = _DIA.match(plain.strip())
            if not m:
                continue
            fi += 1
            stats["phi_dims"] += 1
            dia = float(m.group(1))
            rest = (m.group(2) or "").strip()
            tol = tc.parse(rest) if rest else tc.Tol("none")

            try:
                mp = e.dxf.text_midpoint
                pos = (mp.x, mp.y)
            except Exception:              # noqa: BLE001
                pos = (0.0, 0.0)

            hit = None
            for c in circles:
                if abs(c["dia"] - dia) <= CIRCLE_TOL:
                    hit = c
                    break
            if hit is None:
                near = [c for c in circles]
                stats["no_circle"] += 1
                if near:
                    stats["circle_mismatch"] += 1

            # ---- 直径数值的证据：DIMENSION 的 measurement 是 CAD 按真实几何算的 ----
            # 2026-11-26 修正一处判据错误：之前"找不到匹配圆 → 整条 unknown"，
            # 等于把 CAD 已经算好的硬数据降级成猜测。
            # 实测这张图 39 条 φ 全部是 DIMENSION，且文本直径与 measurement 39/39 一致。
            # 现在把"数值可信度"与"特征类型可信度"分开：
            #   dia  ← measurement（文本与它一致则 confirmed；不一致即 text override，
            #          说明有人在图上改了数，必须人看 → conflict）
            #   kind ← 有匹配圆才是 hole（否则可能是轴径/剖视表达 → unknown）
            try:
                meas = e.get_measurement()
            except Exception:              # noqa: BLE001 —— 取不到就得说"未取到"，不能当 0
                meas = None
            if meas is None:
                dia_status = "unknown"
                dia_why = "DIMENSION 未给出 measurement，数值无 CAD 佐证"
            elif abs(float(meas) - dia) <= 0.01:
                dia_status = "confirmed"
                dia_why = ""
            else:
                dia_status = "conflict"
                dia_why = ("标注文本 φ%g 与 CAD 测量值 %.4f 不一致（疑似 text override / 假尺寸），"
                           "不替客户改数" % (dia, float(meas)))
                stats["dia_override"] = stats.get("dia_override", 0) + 1

            fid = "F%03d" % fi
            base_prov = {
                "channel": "dxf",
                "ref": "dxf:dim@%s" % (e.dxf.handle,),
                "activity": "normalize",
                "agent": "feature_extract/1",
            }
            # anchor 指向**几何证据所在视图**（方案 §8.4 的原话：「输出单条
            # hole{fid:F001, anchor:剖视图, provenance双视图}」）。
            # 2026-11-26 实测：18/18 条 confirmed 的"标注视图"与"圆所在视图"都不同
            # ——尺寸常标在主视图、几何只在剖视图。旧代码把 anchor 绑在标注视图，
            # 于是 anchor.view_id 与 anchor.bbox 各指一处，自相矛盾。
            dim_view = vmap.get(_view_of(pos, views), "F%d-V1" % xi)
            geom_view = vmap.get(_view_of((hit["cx"], hit["cy"]), views)) if hit else None
            feat = {
                "fid": fid,
                "part_id": frame_part.get(xi, "frame%02d" % xi),
                # 不知道就写 unknown，不拿 hole 兜底（39 条里只有 18 条有圆佐证）
                "kind": "hole" if hit else "unknown",
                # 字段证据等级**由 L3 票型派生**（单一来源，不手写第二套规则）。
                # 手写规则 + evidence 各判一次，迟早漂移（D③）。
                "field_status": {},
                "params": {"dia": dia},
                "tolerance": {
                    "kind": tol.kind if tol.kind else "unknown",
                    "up": float(tol.up) if tol.up not in (None, "") else None,
                    "low": float(tol.low) if tol.low not in (None, "") else None,
                    "code": tol.code,
                    "gb_clause": tol.gb_clause,
                    "status": "confirmed" if tol.kind not in ("unknown",) else "unknown",
                    "provenance": [dict(base_prov)],
                },
                "anchor": {
                    "view_id": geom_view or dim_view,
                    "page": 1,
                    # 锚点 = 证据所在位置：有圆用圆的框，否则用 DIMENSION 实体的真框，
                    # 最后才退回文本估算（并留 _bbox_src 便于事后核对来源）
                    "bbox": (_circle_bbox(hit["cx"], hit["cy"], hit["r"])
                             if hit else (_ent_bbox(e) or _text_bbox(pos))),
                },
            }
            # ---- L3：把各通道读数交给 evidence 投票 ----
            feat["_evidence"] = {
                "measurement": meas,
                "text_dia": dia,
                "dim_ref": base_prov["ref"],
                "circle_dia": hit["dia"] if hit else None,
                "circle_ref": ("dxf:circle@%s" % hit["handle"]) if hit else None,
                # kind 第二通道（2026-11-26 发现）：DXF dimtype 的 0x80 位
                # 是 CAD 写文件时落的"直径标注"声明——不用圆、不用 L4。
                # 与"图内圆"独立：一个看类型位、一个看几何，可互证也可互斥。
                "dimtype_dia": bool(getattr(e.dxf, "dimtype", 0) & 0x80),
                "dimtype_usable": dimtype_usable,
                # Tol("none") 也是一条读数（"标注里没有公差"），不能当"没读到"。
                # 二者区别很大：前者按未注公差处理（要 GB/T 1804），后者要回看原文。
                "tol_raw": tol,
            }
            _MAP = {"AUTO_PASS": "confirmed", "ACCEPT": "confirmed",
                    "SINGLE": "inferred", "CONFLICT": "conflict",
                    "NO_EVIDENCE": "unknown"}
            _votes = evd.feature_votes(feat)
            feat["field_status"] = {k: _MAP[v["verdict"]] for k, v in _votes.items()}
            # 整体状态：有冲突即冲突；三叶子全确认才确认；有推断无未知即推断；否则未知
            _fs = feat["field_status"]
            if "conflict" in _fs.values():
                feat["status"] = "conflict"
            elif all(v == "confirmed" for v in _fs.values()):
                feat["status"] = "confirmed"
            elif "unknown" not in _fs.values():
                feat["status"] = "inferred"
            else:
                feat["status"] = "unknown"

            if hit and geom_view != dim_view:
                # 跨视图归属必须写出来（§8.4 措辞要求），不许让读者从两个 bbox 里猜
                feat["reason"] = ("标注在 %s、几何证据在 %s（跨视图归属）——"
                                  "anchor 取几何所在视图，几何一律按 fid 在 WCS 求解"
                                  % (dim_view, geom_view))
            if rest:
                feat["fit"] = {
                    "value": rest if tol.kind == "letter" else None,
                    "status": "confirmed" if tol.kind == "letter" else "unknown",
                    "provenance": [dict(base_prov)],
                }
            provs = [dict(base_prov)]
            if hit:
                provs.append({"channel": "dxf",
                              "ref": "dxf:circle@%s" % hit["handle"],
                              "activity": "crosscheck",
                              "agent": "feature_extract/1"})
            feat["provenance"] = provs

            # reason 要说清"哪一部分可信、哪一部分待定"，不许只写"未接地"
            why = []
            if dia_why:
                why.append(dia_why)
            if not hit:
                why.append("未找到直径匹配的圆——类型可能是轴径或剖视表达（直径数值已由 "
                           "CAD measurement 确认，仍可用），不猜")
            if why:
                feat["reason"] = "；".join(why)

            stats[feat["status"]] = stats.get(feat["status"], 0) + 1
            feats.append(feat)

    # fid 重排：按 anchor 位置（上到下、左到右）保证确定性（治 C⑨）
    feats.sort(key=lambda x: (-(x["anchor"]["bbox"][3] or 0), x["anchor"]["bbox"][0] or 0))
    for i, ft in enumerate(feats, 1):
        ft["fid"] = "F%03d" % i

    # CGR：**字段级**（dia/kind/tol 三个叶子），不是 feature 级
    stats["cgr"] = round(field_cgr(feats), 4)
    stats["cgr_incl"] = round(field_cgr(feats, include_inferred=True), 4)
    stats["field_detail"] = field_cgr_detail(feats)
    stats["cgr_feature"] = (round(sum(1 for f in feats if f["status"] == "confirmed")
                                  / float(len(feats)), 4) if feats else 0.0)
    doc_id = None
    try:
        import hashlib
        h = hashlib.sha256(open(dxf_path, "rb").read()).hexdigest()[:16]
        doc_id = "%s-p1" % h
    except Exception:                      # noqa: BLE001
        doc_id = "unknown-p1"
    return {"features": feats, "views": all_views, "stats": stats, "doc_id": doc_id,
            "parts": part_info["parts"], "frame_part": frame_part}


def build_contract(dxf_path, only_confirmed=True, parser_version="0.10.0-d5",
                   check_coverage=True, pdf_path=None):
    """组装 v2 契约（含覆盖度自检）。

    `only_confirmed=True`（默认，产品形态）：只交付有几何佐证的特征，
    unknown 的进 `needs_review` 旁挂——方案 §7.5 第四层：「降级只允许一种形态：
    把字段标成 unknown 并阻塞下游」，不是"给个默认值继续跑"。

    `only_confirmed=False`（仅用于演示/评测）：全量产出，此时 cgr<0.99，
    Schema 会拒绝——这不是 bug，是设计（尺子不能因为量不够就改短）。

    **注意 `only_confirmed` 只是"交付内容裁剪"，不是"合格判定"。**
    合格与否由 `cov_check.build(doc, all_features=全量)` 判——它看全量。
    用裁剪后的 18 条算出 cgr=1.0 就宣布通过，是 Goodhart（方案 §8.3）。
    """
    import datetime

    r = extract(dxf_path)
    all_feats = r["features"]
    # ---- L3 → L4 工单：L3 定不了的字段（SINGLE/CONFLICT/NO_EVIDENCE）排进队列 ----
    # 这一步必须在裁剪之前：裁剪会丢掉待定条目，L4 就永远收不到工单。
    l4 = evd.l4_queue(all_feats)
    l4_stats = evd.stats(l4, all_feats)

    def _clean(f):
        """剥离内部键（`_evidence` 是投票用的原始读数，不属于契约）。"""
        return {k: v for k, v in f.items() if not k.startswith("_")}

    # 交付裁剪的口径：**dia 有 CAD 佐证即可交付**，其余字段按各自状态标明。
    # 为什么不用"整条三项全确认"：kind 只有一条证据通道（图内圆），按 L3 纪律
    # 单源上限 0.5 → 永远是 inferred，于是整条永远 confirmed 不了，
    # 39 条数值已确认的孔会被一起丢掉。而 dia 是下游报价/加工直接要用的。
    # 「能给的给、不能给的不给」正是字段级证据的初衷；整条取舍是旧模型的毛病。
    def _deliverable(f):
        return (f.get("field_status") or {}).get("dia") == "confirmed"

    kept = [_clean(f) for f in all_feats if _deliverable(f)] if only_confirmed \
        else [_clean(f) for f in all_feats]
    review = [_clean(f) for f in all_feats if not _deliverable(f)]

    # 只保留被引用到的视图（Schema 要求 views 非空，且 anchor 不许悬空）
    used = {f["anchor"]["view_id"] for f in kept}
    views = [v for v in r["views"] if v["view_id"] in used] or r["views"][:1]

    import decode_lock
    try:
        cfg_hash = decode_lock.cfg_hash()
    except Exception:                      # noqa: BLE001
        cfg_hash = "unknown"
    now = datetime.datetime.now().isoformat(timespec="seconds")
    meta = {"parser_version": parser_version, "cfg_hash": cfg_hash, "ts": now}

    tech, tech_stats = extract_tech_reqs(dxf_path, frame_part=r.get("frame_part"))
    tech = [{k: v for k, v in t.items() if not k.startswith("_")} |
            ({"bbox": t["_bbox"]} if t.get("_bbox") else {})
            for t in tech]

    # 零件只保留"有可交付内容"的：空零件是解析失败的信号，不进交付契约
    feat_parts = {f["part_id"] for f in kept}
    req_parts = {t["part_id"] for t in tech}
    live = feat_parts | req_parts
    parts = [p for p in (r.get("parts") or []) if p["part_id"] in live]
    dropped = [{"part_id": p["part_id"], "frames": p["frames"],
                "reason": "该零件没有 confirmed 特征，也没有可解析的技术要求——"
                          "进 needs_review，不进交付契约（空零件不许静默消失）"}
               for p in (r.get("parts") or []) if p["part_id"] not in live]

    # 两个数并列，谁都骗不了谁：
    #   cgr            ← 全量字段级（这张图 0.8034，真实水平）
    #   cgr_delivered  ← 交付内容字段级（裁剪后必然 1.0）
    # 只报后者就是「把不会做的题划掉之后算的正确率」（18.1 的自我更正）。
    cgr = round(field_cgr(all_feats), 4)
    cgr_delivered = round(field_cgr(kept), 4)

    doc = {
        "schema_version": "1.1.0",
        "doc_id": r["doc_id"],
        "unit": "mm",
        "frame_policy": "WCS",
        "parts": parts,
        "features": kept,
        # 材料走 L3 投票（2026-11-26）：标题栏（DXF 属性/明文）与 PDF 文本层两源。
        # 单源 → inferred（此前 DXF-only 直接标 confirmed，等于把单源当定论）；
        # 两源一致 → confirmed；不一致 → conflict（组4 实测：PDF=AL6063-T5 vs DXF=AL6063）。
        # 没有 PDF 时保持原 _top_material 聚合，但状态降为 inferred——单源不该自称确认。
        "material": _material_vote(parts, parser_version, pdf_path, dxf_path),
        "heat_treatment": extract_heat_treatment(tech, parser_version),
        "tech_reqs": tech,
        "views": views,
        "deferred": list(DEFERRED),
        "relations": [],
        "provenance_meta": meta,
        "quality": {
            "blocked": False,
            "cgr": cgr,
            "cgr_delivered": cgr_delivered,
            "channels": ["dxf"],
            "decode": meta,
            "thresholds_used": dict(_thresholds_echo(),
                                    CIRCLE_TOL={"value": CIRCLE_TOL, "source": "measured",
                                                "expires": "2026-12-10"},
                                    FRAME_HIT_TOL={"value": FRAME_HIT_TOL, "source": "assumed",
                                                   "expires": "2026-12-10"}),
        },
    }
    cov_rep = None
    if check_coverage:
        import cov_check
        cov_rep = cov_check.build(doc, all_features=all_feats,
                                  probe=cov_check.probe_dxf(dxf_path))
    return {"doc": doc, "all_features": all_feats, "review": review,
            "l4_queue": l4, "l4_stats": l4_stats,
            "dropped_parts": dropped, "coverage": cov_rep,
            "stats": dict(r["stats"], tech=tech_stats,
                          parts_kept=len(parts), parts_dropped=len(dropped))}


def _material_vote(parts, parser_version="feature_extract/1", pdf_path=None,
                   dxf_path=None):
    """材料字段的 L3 投票：标题栏（DXF）+ PDF 文本层。

    两票独立的含义：标题栏是 CAD 属性/明文（内部版怎么写的），
    PDF 文本是需求版的声明（客户怎么要的）。两者可以合法地不同——
    不同本身就是发现（组4 实测：PDF=AL6063-T5，DXF=AL6063 无状态）。

    单源纪律：只有 DXF 一票时 inferred（不自称 confirmed）——
    与 feature 级 field_status 同一规矩。
    """
    base = _top_material(parts, parser_version)
    if not pdf_path or not os.path.exists(pdf_path):
        # 无 PDF：保持聚合值，但单源最多 inferred
        if (base or {}).get("status") == "confirmed":
            base = dict(base)
            base["status"] = "inferred"
            base.setdefault("reason", "")
            base["reason"] = (str(base.get("reason") or "") +
                              "；单源（仅 DXF 标题栏），按 L3 纪律最多 inferred").lstrip("；")
        return base
    # 有 PDF：spec_evidence 投票
    import spec_evidence as se
    try:
        fields = se.agree_fields(pdf_path, [dxf_path])
    except Exception:                  # noqa: BLE001 —— 互证失败回退单源，不装查过
        return base
    m = fields.get("material") or {}
    provs = list(base.get("provenance") or []) + (m.get("provenance") or [])
    if m["verdict"] in ("ACCEPT", "AUTO_PASS"):
        # 两源一致：取交集值（PDF 侧的写法更完整，如 AL6063-T6 带 T6 态）
        return {"value": m["value"][0] if isinstance(m.get("value"), list) and m["value"]
                else m.get("value"),
                "status": "confirmed",
                "reason": m.get("why", ""),
                "provenance": provs}
    if m["verdict"] == "CONFLICT":
        return {"value": None, "status": "conflict",
                "reason": m.get("why", ""),
                "provenance": provs}
    # SINGLE（PDF 无材料声明）等：维持 DXF 侧但降 inferred
    if (base or {}).get("status") == "confirmed":
        base = dict(base)
        base["status"] = "inferred"
    return base


def _top_material(parts, parser_version="feature_extract/1"):
    """顶层 material = 零件级材料的聚合口径（图样级）。

    规则：全 confirmed 且同值 → confirmed；出现 conflict 或多值 → conflict；
    有零件未读到 → unknown（一条没读到就不许说整张图是 45）。
    顶层与零件级两个口径必须一致，否则 contract_v2 的 lint 会报。
    """
    vals, seen, conflict = [], [], False
    for p in parts:
        m = p.get("material") or {}
        if m.get("status") == "conflict":
            conflict = True
        v = m.get("value")
        if isinstance(v, str) and v:
            if v not in seen:
                seen.append(v)
            vals.extend(m.get("provenance") or [])
    if not parts:
        return {"value": None, "status": "unknown",
                "reason": "无零件（未识别到图框/标题栏）",
                "provenance": [{"channel": "dxf", "ref": "dxf:title_block",
                                "activity": "normalize", "agent": parser_version}]}
    if conflict or len(seen) > 1:
        return {"value": None, "status": "conflict",
                "reason": "零件材料不一致（%s）——图样级材料无从唯一确定，不猜"
                          % (" / ".join(seen) or "存在单零件内部冲突"),
                "provenance": vals[:4] or [{"channel": "dxf", "ref": "dxf:title_block",
                                            "activity": "normalize",
                                            "agent": parser_version}]}
    unknown = [p["part_id"] for p in parts if (p.get("material") or {}).get("status") != "confirmed"]
    if unknown:
        return {"value": None, "status": "unknown",
                "reason": "零件 %s 的材料未从标题栏读到——整张图的材料不许凭部分证据断言"
                          % ",".join(sorted(unknown)[:5]),
                "provenance": vals[:1] or [{"channel": "dxf", "ref": "dxf:title_block",
                                            "activity": "normalize",
                                            "agent": parser_version}]}
    return {"value": seen[0], "status": "confirmed", "provenance": vals[:4]}


# ---------------- 技术要求（方案 §7.6：按编号行切条款） ----------------
# 编号点后不许紧跟数字：0.940 的 '.' 是小数点不是条款分隔
# （g03 实测：'0.940kg/m' 被拆成"第 0 条 940kg/m"，还顺带把日期 2026.03.03
#   和 348.21mm2 当条款。2026.03.03 仍可能是真日期不是条款——由长度与内容挡。）
_NUM_ITEM = re.compile(r"^\s*(\d+)\s*[.、．)]\s*(?!\d)(.+)$")


def _judge_of(text):
    """裁决方式必须显式（方案 §8.1 第三条 / F①）。

    - 引用了标准（"未注…按 GB/T 1804"）→ rule：有条款可查，机器可判
    - 其余（"铸件不得有气孔"）→ human：需要工艺/质检人员看
    """
    t = text or ""
    if "未注" in t or "GB/T" in t or "GB/" in t:
        return "rule"
    return "human"


def extract_heat_treatment(tech_reqs, parser_version="feature_extract/1"):
    """从技术要求条款里抽热处理要求 → `heat_treatment` 数组（field_string）。

    只做「照抄 + 归类」，**不做换算也不做判断**：
      - value 保留图上原文（含错别字）
      - 不把 190~230HBW 折算成 HRC，不判"这个硬度是否合理"——那是推理，属 inferred
    同一零件的两版图写同一句（实测 T01/T04/T05 各有一对）→ 按 (零件, 归一化文本)
    去重，provenance 合并成多条证据，而不是产出两条"看起来重复"的记录。

    为什么 value 不纠正错别字：实测图上写的是「调制处理后硬度…」（规范术语是「调质」）。
    E⑨ 的教训就是模型"顺手改正"牌号/术语。这里按原文存，把差异写进 reason，
    让人看见"图和规范不一致"，而不是替客户改图。
    """
    out, index = [], {}
    for t in tech_reqs or []:
        text = (t.get("text") or "").strip()
        if not text or not lexicon.HEAT_RE.search(text):
            continue
        key = (t.get("part_id"), re.sub(r"\s+", "", text))
        prov = dict((t.get("provenance") or [{}])[0])
        prov["ref"] = "%s#idx%s" % (prov.get("ref", "dxf:mtext"), t.get("idx"))
        if key in index:
            index[key]["provenance"].append(prov)
            continue
        item = {"value": text, "status": "confirmed", "provenance": [prov]}
        hint = lexicon.typo_hint(text)
        if hint:
            item["reason"] = hint
        index[key] = item
        out.append(item)
    return out


def extract_tech_reqs(dxf_path=None, doc=None, frame_part=None):
    """→ (tech_reqs[], stats)。每框找"技术要求"标题后的多行 MTEXT。

    `frame_part` 由图框号映射到 part_id；不传时自己按标题栏代号重算
    （独立调用也能给出正确归属，不依赖调用顺序）。
    """
    import ezdxf
    from frames import split_by_frames

    if doc is None:
        doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    frames = split_by_frames(msp)
    if frame_part is None:
        frame_part = split_parts(msp, frames)["frame_part"]

    out, stats = [], {"blocks": 0, "items": 0, "by_judge": {}}
    for xi, f in enumerate(frames, 1):
        blocks = []
        for e in f["entities"]:
            if e.dxftype() == "MTEXT":
                blocks.append({"text": e.plain_text() or "", "e": e})
        for b in blocks:
            lines = (b["text"] or "").splitlines()
            if not any(_NUM_ITEM.match(l) for l in lines):
                continue
            stats["blocks"] += 1
            try:
                p = b["e"].dxf.insert
                h = float(b["e"].dxf.get("char_height", 3.5) or 3.5)
                pos = (p.x, p.y)
            except Exception:              # noqa: BLE001
                pos = (0.0, 0.0)
                h = 3.5
            cur = None
            items = []
            for ln in lines:
                m = _NUM_ITEM.match(ln)
                if m:
                    if cur:
                        items.append(cur)
                    cur = {"idx": int(m.group(1)), "text": m.group(2).strip()}
                elif cur is not None and ln.strip():
                    cur["text"] += " " + ln.strip()
            if cur:
                items.append(cur)

            for it in items:
                judge = _judge_of(it["text"])
                stats["by_judge"][judge] = stats["by_judge"].get(judge, 0) + 1
                out.append({
                    "idx": it["idx"],
                    "part_id": frame_part.get(xi, "frame%02d" % xi),
                    "frame": xi,
                    "text": it["text"],
                    "judge": judge,
                    "status": "confirmed",
                    "provenance": [{
                        "channel": "dxf",
                        "ref": "dxf:mtext@%s#f%d" % (b["e"].dxf.handle, xi),
                        "activity": "normalize",
                        "agent": "feature_extract/1",
                    }],
                    "_bbox": _text_bbox(pos, w=max(40.0, len(it["text"]) * h * 0.6), h=h * 1.5),
                    "_frame": xi,
                })
                stats["items"] += 1
    # 同图框内重复条款去重（2026-11-26 g03 实测：排样图在同一大图框里放三份
    # 相同技术要求，横向间隔 ~200mm——那是多布局，不是三条不同要求）。
    # 去重必须**显式**：provenance 合并保留全部出处（三处坐标都留着），
    # 不许静默丢。键 = (part, frame, idx, 归一化文本)。
    _seen = {}
    for t in out:
        key = (t.get("part_id"), t.get("_frame"), t["idx"],
               re.sub(r"\s+", "", t["text"]))
        if key in _seen:
            _seen[key]["provenance"].extend(t["provenance"])
            continue
        _seen[key] = t
    out = list(_seen.values())
    stats["dedup_same_frame"] = len(_seen) != stats.get("items", len(out))

    # 按图框顺序、框内按条款编号——与图纸的阅读顺序一致（治 C⑨：顺序不许由遍历巧合决定）
    out.sort(key=lambda x: (x["_frame"], x["idx"]))
    return out, stats
