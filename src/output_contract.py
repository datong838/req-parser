# -*- coding: utf-8 -*-
"""output_contract.py — M8 · ParsedRequirement 输出契约（P5 交付物）。

为什么需要：管线内部 items 是给程序用的，交付必须是一份**可审计、可机读**的
结构化结果——包含每个数字的出处（来源引擎/坐标/置信/裁决状态）与人工队列。

设计纪律（对应自检清单）：
  - **零丢弃**：所有读到的东西都在 items 里（哪怕状态是 OCR_NOISE），另给 review_queue
  - **可追溯**：每条带 sources/bbox/conf/note；整份带引擎指纹与时间戳
  - **语义不猜**：公差只解析**图上明确的形式**（±x / +x / +x-y / 范围 a-b），
    叠写单侧公差如实标 asym 且 lower=None，**绝不补一个下偏差**
  - 契约校验：validate() 违反即抛（review 项必须有 note 和 bbox）

用法：
  from output_contract import build, validate, parse_dimension
  doc = build(file=..., route=..., items=..., metrics=..., fingerprints=...)
  validate(doc)
"""
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import normalize  # noqa: E402


# ---------------- 尺寸/公差解析（只认图上明确形式） ----------------

_RE_SYM = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*±\s*(\d+(?:\.\d+)?)\s*$")
_RE_ASYM_PAIR = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*\+(\d+(?:\.\d+)?)\s*/\s*-(\d+(?:\.\d+)?)\s*$")
_RE_ONE_SIDED = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*\+(\d+(?:\.\d+)?)\s*$")
_RE_RANGE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*$")
_RE_PLAIN = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*$")


def parse_dimension(text):
    # U+2212（真负号 −）与 ASCII `-` 视觉相同，但下游正则/入库只认后者。
    # 进来先归一，避免"看着是上下偏差、判成 mode=none"（2026-12-08 M50 p2 实测）。
    if text:
        text = text.replace("\u2212", "-").replace("\uff0d", "-")
    """解析尺寸文本 → {nominal, mode, upper, lower, raw, count?, thread?, symbol?}。

    支持图纸最常见的三种**带前缀**写法（2026-12-07 补）：
      `6-5±0.15`       → 数量 6、名义 5、对称公差 ±0.15
      `3/8-∅5.8±0.2`   → 螺纹 3/8、直径 5.8、±0.2
      `4-5.8±0.1▼`     → 尾部装饰符号先剥掉
    之前这些全部返回 nominal=None，下游拿不到名义尺寸（全批次影响 ~62 条）。

    mode:
      "sym"   对称公差（±x）        → upper=x, lower=-x
      "asym"  非对称双值（+x/-y）   → upper=x, lower=-y
      "one"   仅上偏差（+x）        → upper=x, lower=None（**图上下偏差缺失，不猜**）
      "range" 范围（a-b）           → nominal=a, mode=range
      "plain" 无公差
      "none"  无法解析（交人工）
    """
    t = normalize.normalize_symbols(text or "")
    if not t:
        return {"nominal": None, "mode": "none", "upper": None, "lower": None, "raw": text}
    base = _parse_core(t, text)
    if base["nominal"] is not None:
        return base

    # --- 前缀/装饰剥离（只在直接解析失败时尝试，避免改变既有语义）---
    # 尾部装饰符号：`4-5.8±0.1▼`、`8x*`、`☆` 等
    core = re.sub(r"[▼▽☆★※*]+$", "", t).strip()

    # 数量前缀：`6-5±0.15`（6 处）、`2-φ2.4±0.08`
    m = re.match(r"^(\d{1,2})\s*[-×xX]\s*(?=[φ∅Rr]?\s*\d)", core)
    if m:
        r = _parse_core(core[m.end():].strip(), text)
        if r["nominal"] is not None:
            r["count"] = int(m.group(1))
            return r

    # 螺纹前缀：`3/8-∅5.8±0.2`、`M6-...`（`3/8` 是螺纹规格，不是尺寸）
    m = re.match(r"^([Mm]\d+(?:\.\d+)?|\d+/\d+)\s*-\s*(?=[φ∅]?\s*\d)", core)
    if m:
        r = _parse_core(core[m.end():].strip(), text)
        if r["nominal"] is not None:
            r["thread"] = m.group(1)
            return r

    # 前导 V/△（图纸的"孔"类标记）：`V2-5.7±0.2`、`△φ15.3±0.1`
    # 递归调用：剥掉标记后可能还要再剥数量前缀（`V2-5.7±0.2` → `2-5.7±0.2` → 5.7）
    m = re.match(r"^[V△▲]\s*", core)
    if m:
        r = parse_dimension(core[m.end():].strip())
        if r["nominal"] is not None:
            r["marked"] = core[:m.end()].strip()
            r["raw"] = text
            return r

    return {"nominal": None, "mode": "none", "upper": None, "lower": None, "raw": text}


def _parse_core(t, raw):
    """在**已归一化**的串上做形态匹配。prefix 处理在 parse_dimension 里。"""
    m = _RE_SYM.match(t)
    if m:
        v = float(m.group(2))
        return {"nominal": m.group(1), "mode": "sym",
                "upper": "+%s" % m.group(2), "lower": "-%s" % m.group(2), "raw": raw}

    m = _RE_ASYM_PAIR.match(t)
    if m:
        return {"nominal": m.group(1), "mode": "asym",
                "upper": "+" + m.group(2), "lower": "-" + m.group(3), "raw": raw}

    m = _RE_ONE_SIDED.match(t)
    if m:
        # 单侧公差：下偏差在图上未读到 → lower 明确置 None，由人工补
        return {"nominal": m.group(1), "mode": "one",
                "upper": "+" + m.group(2), "lower": None, "raw": raw}

    m = _RE_RANGE.match(t)
    if m:
        return {"nominal": m.group(1), "mode": "range",
                "upper": m.group(2), "lower": m.group(1), "raw": raw}

    m = _RE_PLAIN.match(t)
    if m:
        return {"nominal": m.group(1), "mode": "plain", "upper": None, "lower": None, "raw": raw}

    return {"nominal": None, "mode": "none", "upper": None, "lower": None, "raw": raw}


# ---------------- 语义角色（供复核界面归组，不改裁决） ----------------

ROLE_LABEL = {
    "bom": "BOM/明细栏",
    "main": "主视图标注",
    "title_block": "标题栏",
    "tech_req": "技术要求",
    "notes_right": "说明/通用公差表",
    None: "其他",
}


def position_group(bbox, img_w, img_h):
    """按**位置**分组（3×3 网格）——永远成立的事实描述，不含语义假设。

    为什么不用固定比例的"语义区"：实测 T01 图纸的"技术要求"落在顶部区域，
    被 named_zones 的"BOM 在顶部"假设误标。**位置是事实，语义是猜测**，
    展示分组用事实，语义标签只作提示。
    """
    if not bbox or not img_w or not img_h:
        return "未知"
    cx = (float(bbox[0]) + float(bbox[2])) / 2.0
    cy = (float(bbox[1]) + float(bbox[3])) / 2.0
    v = "上部" if cy < img_h / 3 else ("中部" if cy < img_h * 2 / 3 else "下部")
    h = "左" if cx < img_w / 3 else ("中" if cx < img_w * 2 / 3 else "右")
    return v + "·" + h


POS_ORDER = ["上部·左", "上部·中", "上部·右", "中部·左", "中部·中", "中部·右",
             "下部·左", "下部·中", "下部·右", "未知"]


def classify_role(bbox, zones):
    """按语义区把 item 归类（只影响展示归组，**不影响是否需复核**）。

    zones: layout_split.named_zones() 的输出（含 bbox 与 name）
    """
    if not bbox or not zones:
        return None
    cx = (float(bbox[0]) + float(bbox[2])) / 2.0
    cy = (float(bbox[1]) + float(bbox[3])) / 2.0
    for z in zones:
        x0, y0, x1, y1 = z["bbox"]
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            return z["name"]
    return None


# ---------------- 契约构建 ----------------

SCHEMA_VERSION = "1.0"


def _item_out(it, index, zones=None, img_size=None):
    d = parse_dimension(it.get("token", ""))
    # 关键：ASYM_TOLERANCE 项的 token 可能已被引擎压平成 ±x，
    # 必须在契约里显式标记"符号不可信"，否则下游会把 ±x 当真。
    if str(it.get("status")) == "ASYM_TOLERANCE":
        d = dict(d)
        d["asym_suspected"] = True
        d["symbol_reliable"] = False
        d["note"] = "疑为上下叠写的非对称公差；上偏差 %s 可参考，下偏差需人工确认" % (
            d.get("upper") or "?")
    return {
        "id": "I%04d" % index,
        "token": it.get("token", ""),
        "dimension": d,
        "kind": it.get("kind"),
        # 分域随条目下发：下游（互证/L4/KB）不必再各自猜一遍"这是尺寸还是数量"
        "domain": it.get("domain"),
        "status": it.get("status"),
        "review_required": bool(it.get("review_required")),
        "bbox": [round(float(v), 2) for v in (it.get("bbox") or [0, 0, 0, 0])],
        "page": it.get("page", 1),
        "sources": list(it.get("sources") or []),
        "votes": dict(it.get("votes") or {}),
        "conf": it.get("conf"),
        "note": it.get("note", ""),
        # 坐标来源（单一坐标系契约，见 coord.py）：space/src/flags。
        # 落进契约是硬要求——下游要能判断"这个框是原生量的还是借 L1 锚的"。
        "coord": it.get("coord"),
        # 位置第二档：无逐条框时的分区框（L3）。不下发就无法判断"这条在哪"。
        "region": it.get("region"),
        # 同引擎复读的原始读数（同一处同一个值的重复输出）：值不丢、计数可溯
        "repeats": it.get("repeats") or [],
        # L4 有界仲裁结论（预裁决，KB 侧可推翻）。裁决不留痕 = 依据丢失。
        "l4": it.get("l4"),
        # 谁把这条人工项消掉的：结构证据佐证（C016）/ L4 裁决（C0xx）。
        # 不下发就无法回答"这条为什么不需要人看"（2026-12-07 实测：21 条被佐证消掉却查不到依据）。
        "struct_support": it.get("struct_support"),
        # 与哪条投票项同值同位置（结构侧副本）：下游可据此去重，避免同一尺寸列两行
        "dup_of": it.get("dup_of"),
        # 按格组装：本条是哪家引擎把哪些碎片拼起来的（格内拼装，不跨格）
        "cell": it.get("cell"),
        "assembled_by": it.get("assembled_by"),
        "assembled_from": it.get("assembled_from"),
        "resolved_by": it.get("resolved_by"),
        # L4 把 chosen 落地时改了 token，原文必须留着——否则没法复盘"改了什么"
        "superseded_token": it.get("superseded_token"),
        # 聚焦符号补读（C021 双票互证 / C022 单票待人工）：两路 VLM 原文 + 触发证据。
        # 只留 note 会让"补了什么、凭什么补"退化成字符串，审计与汇总都拿不到结构化依据。
        "symbol_refill": it.get("symbol_refill"),
        "symbol_refill_single": it.get("symbol_refill_single"),
        "zoom_text": it.get("zoom_text"),
        "crop": it.get("crop"),
        "role": classify_role(it.get("bbox"), zones),
        "role_label": ROLE_LABEL.get(classify_role(it.get("bbox"), zones), "其他"),
        # 位置分组：事实描述，永远可信（展示分组用它）
        "noise_cluster": it.get("noise_cluster"),
        "pos_group": position_group(it.get("bbox"),
                                    (img_size or (0, 0))[0], (img_size or (0, 0))[1]),
    }


class ContractViolation(Exception):
    pass


class ParseIncomplete(ContractViolation):
    """推理没跑完（截断/空输出）—— **绝不产出半份契约**（方案 §7.5 第三层）。

    历史上 ctx=4096 时输出只有 13 字符、finish_reason=length，
    旧代码照样 build 出一份"看起来正常"的契约，下游完全不知道内容被截断。
    """


# 这些 finish_reason 一律视为"没跑完"。None 也在里面：
# 通道没拿到 finish_reason 就等于"无法证明跑完了"。
BAD_FINISH = frozenset({"length", "max_tokens", "eos_token", "abort", None})
_UNSET = object()


def assert_finish_reason(finish_reason, out_len=None, meta=None):
    """通道侧强制调用：不通过就抛，不许 return 半份契约。"""
    import decode_lock
    req = decode_lock.require_finish_reason()
    if finish_reason is _UNSET:
        raise ParseIncomplete("通道没有上报 finish_reason（无法证明推理已正常结束）")
    if finish_reason in BAD_FINISH or finish_reason not in req:
        raise ParseIncomplete(
            "finish_reason=%r 不在允许集合 %s 内（out_len=%s, %s）"
            % (finish_reason, req, out_len, meta or "ctx/图像 token 可能不足"))
    return True


def group_review(review):
    """把复核项按「同域 + 同值」聚成组（**只改计数方式，不删项**）。

    为什么需要它（2026-12-02 实测）：Blanc 页1 的 127 个待人工里，
    `±0.2` 单值就占 36 条、`X = ...` 坐标占 15 条——同一页同一读数出现多次，
    人工看的是"这个值对不对"，不是"这个值在第 3 处对不对"。
    分组后：`items` 一条不少（逐处可追溯），`review_groups` 给出"真正要人看的判断数"。

    组内保留 occurrences（bbox + page），谁想核到具体位置仍能核。
    """
    groups = {}
    for it in review:
        key = (it.get("domain"), (it.get("token") or "").strip())
        g = groups.setdefault(key, {"token": it.get("token"), "domain": it.get("domain"),
                                    "status": it.get("status"), "count": 0,
                                    "occurrences": []})
        g["count"] += 1
        g["occurrences"].append({"id": it.get("id"), "bbox": it.get("bbox"),
                                 "page": it.get("page"), "sources": it.get("sources")})
        # 组内状态取"最需要人看的"：CONFLICT > SYMBOL_SUSPECT > SINGLE
        rank = {"CONFLICT": 3, "ASYM_TOLERANCE": 3, "SYMBOL_SUSPECT": 2, "SINGLE": 1}
        if rank.get(it.get("status"), 0) > rank.get(g["status"], 0):
            g["status"] = it.get("status")
    out = []
    for g in groups.values():
        out.append(g)
    out.sort(key=lambda x: (-x["count"], x["token"] or ""))
    return out


def _mark_struct_dups(outs):
    """给"与某条投票项同值同位置"的结构证据标 `dup_of`。

    为什么需要：L3 的结构输出与投票项常常是**同一条内容的两份**（全批次 367 对）。
    两份都进契约 → R5 的明细行里同一个尺寸出现两次，人得判两遍，
    BOM 侧还可能重复计数。标 `dup_of` 而不是丢弃：读数不丢（用户铁律），
    但下游能一眼看出"这行是另一行的结构侧副本"。
    """
    if not outs:
        return
    for i, b in enumerate(outs):
        if b.get("status") != "STRUCT_EVIDENCE":
            continue
        tb = b.get("bbox") or [0.0, 0.0, 0.0, 0.0]
        if tb == [0.0, 0.0, 0.0, 0.0]:
            continue
        tok = re.sub(r"\s+", "", b.get("token") or "")
        for a in outs[:i]:
            if a.get("page") != b.get("page"):
                continue
            if re.sub(r"\s+", "", a.get("token") or "") != tok:
                continue
            ab = a.get("bbox") or [0.0, 0.0, 0.0, 0.0]
            if ab == [0.0, 0.0, 0.0, 0.0]:
                continue
            ix = min(ab[2], tb[2]) - max(ab[0], tb[0])
            iy = min(ab[3], tb[3]) - max(ab[1], tb[1])
            if ix <= 0 or iy <= 0:
                continue
            inter = ix * iy
            uni = (ab[2] - ab[0]) * (ab[3] - ab[1]) + (tb[2] - tb[0]) * (tb[3] - tb[1]) - inter
            if uni > 0 and inter / uni >= 0.8:
                b["dup_of"] = a.get("id")
                break


def build(file, route, items, metrics, fingerprints=None, page=1,
          quality=None, extra=None, zones=None, img_size=None,
          finish_reason=_UNSET):
    """构建 ParsedRequirement 文档。

    zones:    named_zones() 结果——**语义提示，可能与本图纸不符**（见 position_group 注释）
    img_size: (w, h)——用于 position_group 位置分组（事实）
    finish_reason: 推理结束原因。**通道必须传**；传了就在此硬校验（方案 §7.5 第三层）。
                   不传（哨兵）时在 quality 里记 `finish_reason_missing`，
                   使"没上报"这件事至少可见，而不是无声通过。
    """
    # fail-fast：有 items 却没给图尺寸 → position_group 会静默变"未知"，
    # 这种"参数链断裂的静默降级"比报错危险（实测踩过：全部项都是"未知"）
    if items and not img_size:
        raise ContractViolation("build() 缺 img_size：位置分组会静默降级为'未知'，"
                                "请传入 (width, height)")
    outs = [_item_out(it, i, zones, img_size) for i, it in enumerate(items)]
    # ---- 双队列（2026-12-09 用户定调：待人工必须只代表"待确认的标注"）----
    # 旧实现把技术要求文字（`本色`）、表头（`CM`/`BM`）、噪声碎片（`质`/`Φ`/`☆`）
    # 和真尺寸（`5.5±0.15`）塞进同一个 review_queue，M50 因此虚高到 91 条，
    # 其中 57 条根本不是"标注"。拆开：
    #   review_queue = 交付标注的可疑项（尺寸/形位/公差/基准/范围）→ 必须人看
    #   aux_queue    = 参考文字/碎片的可疑项（技术要求/表头/噪声）→ 低优先核对
    # 零丢弃不变：两队列并集 == 所有 review_required 项。
    ANNOT_DOMAINS = {"dimension", "form_tol", "tolerance", "datum", "range"}
    review_all = [o for o in outs if o["review_required"]]
    review = [o for o in review_all if (o.get("domain") or "") in ANNOT_DOMAINS]
    aux = [o for o in review_all if (o.get("domain") or "") not in ANNOT_DOMAINS]
    _mark_struct_dups(outs)

    quality = dict(quality or {})
    if finish_reason is not _UNSET:
        assert_finish_reason(finish_reason, out_len=len(outs))
        quality["finish_reason"] = finish_reason
    else:
        warns = list(quality.get("warnings") or [])
        warns.append("finish_reason_missing")
        quality["warnings"] = warns
    doc = {
        "schema": "ParsedRequirement",
        "schema_version": SCHEMA_VERSION,
        "source": {"file": os.path.basename(file), "path": os.path.abspath(file),
                   "page": page, "route": route},
        "items": outs,
        "review_queue": review,
        "aux_queue": aux,
        "metrics": dict(metrics),
        "engines": fingerprints or {},
        "quality": quality,
        "review_groups": group_review(review),
        "counts": {
            "items": len(outs),
            # review 保持**全量**（兼容旧消费者）；细分口径看下面两项
            "review": len(review_all),
            "review_annotation": len(review),   # 交付标注：真正要人判断的
            "review_aux": len(aux),             # 参考文字/碎片：低优先核对
            # 真正要人做判断的"组"数：同页同值只算一次（明细仍在 review 里）
            "review_groups": len(group_review(review)),
            "by_status": _count_by(outs, "status"),
        },
    }
    if extra:
        doc["extra"] = extra
    return doc


def _count_by(items, key):
    out = {}
    for it in items:
        k = str(it.get(key))
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def _coord_reports(doc):
    """取出本契约里所有坐标审计报告（单页 quality.coord / 多页 pages[].quality.coord）。"""
    out = []
    q = doc.get("quality") or {}
    if isinstance(q.get("coord"), dict):
        out.append(q["coord"])
    for pg in q.get("pages") or []:
        c = (pg.get("quality") or {}).get("coord")
        if isinstance(c, dict):
            out.append(c)
    return out


def _check_coord(doc):
    """单一坐标系契约的**硬校验**（coord.py 是唯一事实源）。

    这不是"打标了事"：未解决的坐标违规必须拒绝交付。
    依据（2026-12-07 用户定调）：一个坐标系定下来，全体系都要遵从；
    某个引擎自成一套，互证按位置聚簇就必然失效（I0047 即此）。
    """
    reports = _coord_reports(doc)
    if not reports:
        return
    for r in reports:
        bad = [v for v in (r.get("violations") or []) if not v.get("resolved")]
        if bad:
            raise ContractViolation(
                "坐标违规未解决（%s）：%s" % (
                    r.get("space"),
                    "; ".join("%s/%s×%d" % (v.get("engine"), v.get("kind"), v.get("count", 1))
                              for v in bad)))
    spaces = {r.get("space") for r in reports if r.get("space")}
    if len(spaces) > 1:
        raise ContractViolation("同一件契约里出现多个坐标空间：%s" % sorted(spaces))
    space = next(iter(spaces), None)
    for it in doc.get("items") or []:
        cm = it.get("coord")
        if not cm:
            continue
        if space and cm.get("space") and cm["space"] != space:
            raise ContractViolation("%s 的坐标空间 %s ≠ 全页 %s"
                                    % (it.get("id"), cm["space"], space))
        # 档位与事实必须自洽：有框=item，无框有分区=region，都没有=unlocated
        want = ("item" if it.get("bbox") and [float(v) for v in it["bbox"]] != [0.0, 0.0, 0.0, 0.0]
                else ("region" if (it.get("region") or {}).get("bbox") else "unlocated"))
        if cm.get("level") and cm["level"] != want:
            raise ContractViolation("%s 位置档位 %s 与 bbox/region 实况（%s）不符"
                                   % (it.get("id"), cm["level"], want))


def validate(doc):
    """契约校验：结构完整、零丢弃、复核项可执行。违反抛异常。"""
    for k in ("schema", "schema_version", "source", "items", "review_queue",
              "metrics", "counts"):
        if k not in doc:
            raise ContractViolation("缺字段 %s" % k)

    ids = set()
    for it in doc["items"]:
        if it["id"] in ids:
            raise ContractViolation("重复 id %s" % it["id"])
        ids.add(it["id"])
        for f in ("token", "status", "bbox", "sources", "review_required"):
            if f not in it:
                raise ContractViolation("%s 缺字段 %s" % (it["id"], f))
        if it["review_required"]:
            if not it.get("note"):
                raise ContractViolation("%s 需复核但无 note（人工无从判断）" % it["id"])
            if it["bbox"] == [0.0, 0.0, 0.0, 0.0]:
                # 2026-12-07 换代：坐标是独立维度。UNKNOWN 项明确表达
                # "值原样保留但坐标未知"，零框是诚实标注而非缺陷，允许复核。
                # 其余状态仍需坐标（旧纪律：人工要能定位到图上的位置）。
                if it.get("status") != "UNKNOWN":
                    raise ContractViolation("%s 需复核但无坐标（找不到在哪）" % it["id"])

    # 零丢弃：review_queue ∪ aux_queue 必须与 items 中 review 项一致
    # （2026-12-09 拆双队列：标注进 review_queue、文字/碎片进 aux_queue，
    #  并集仍是全部可疑项 → 没有"静默放行"，G1 的语义不变）
    expect = {it["id"] for it in doc["items"] if it["review_required"]}
    got = ({it["id"] for it in doc["review_queue"]}
           | {it["id"] for it in (doc.get("aux_queue") or [])})
    if expect != got:
        raise ContractViolation("review_queue/aux_queue 与 items 不一致（差集 %s）" % (expect ^ got))

    # 单一坐标系：全体系只认 coord.py 定义的空间，违规不放行
    _check_coord(doc)

    # 双口径必须并列（G4）
    m = doc["metrics"]
    if "capture_rate" not in m or "unattended_rate" not in m:
        raise ContractViolation("metrics 必须同时给 capture_rate 与 unattended_rate")

    # 计数自洽
    if doc["counts"]["items"] != len(doc["items"]):
        raise ContractViolation("counts.items 与 items 数量不符")
    if doc["counts"]["review"] != len(doc["review_queue"]) + len(doc.get("aux_queue") or []):
        raise ContractViolation("counts.review 与两队列总数不符")
    if "review_annotation" in doc["counts"] \
            and doc["counts"]["review_annotation"] != len(doc["review_queue"]):
        raise ContractViolation("counts.review_annotation 与 review_queue 数量不符")
    if "review_aux" in doc["counts"] \
            and doc["counts"]["review_aux"] != len(doc.get("aux_queue") or []):
        raise ContractViolation("counts.review_aux 与 aux_queue 数量不符")
    return True


def dump(doc, path):
    """写盘（UTF-8，缩进 2）。返回路径。"""
    validate(doc)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    return path
