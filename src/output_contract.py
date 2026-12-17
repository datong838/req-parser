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
import outcome as _outcome  # noqa: E402

# ---------------- 尺寸/公差解析（只认图上明确形式） ----------------

_RE_SYM = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*±\s*(\d+(?:\.\d+)?)\s*$")
_RE_ASYM_PAIR = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*\+(\d+(?:\.\d+)?)\s*/\s*-(\d+(?:\.\d+)?)\s*$")
_RE_ONE_SIDED = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*\+(\d+(?:\.\d+)?)\s*$")
_RE_RANGE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*$")
_RE_PLAIN = re.compile(r"^\s*([φR]?\d+(?:\.\d+)?)\s*$")


def parse_dimension(text):
    """尺寸解析入口 —— 先剥前导星标，再走原实现（轮次 34）。

    为什么加在**入口**而不是改内部 10 个 return：内部分支多（容器/序号框/前缀），
    逐条改 `raw=` 容易漏。这里只做一件事：剥掉开头连续的 `*`，解析完把 `raw`
    还原成原串 —— 星标（图面强调标记）不参与数值，但**证据必须留在 raw 里**。

    实测（Blanc 3 条，`pdf_text` L0 确定性直读、conf≈1.0）：
    `*9.2±0.15` / `*10.4±0.1` / `*10.2±0.1` —— 旧逻辑对整串给 mode=none，
    同页又没有同值 dimension 条目，等于**完全没收录**。
    只剥开头，中间的不动：`6.8±0.1*4.8±0.1` 归 `dim_split`（轮次 33）拆。
    """
    _orig = text
    _body = text
    if isinstance(text, str) and text:
        _s = text.lstrip()
        if _s.startswith("*"):
            _body = _s.lstrip("*").strip()
    r = _parse_dimension_raw(_body)
    if isinstance(r, dict) and _body is not text:
        r["raw"] = _orig
    return r


def _parse_dimension_raw(text):
    """解析尺寸文本 → {nominal, mode, upper, lower, raw, count?, thread?, symbol?,
                        anchor?, datum?, form_sym?}。

    支持图纸最常见的三种**带前缀**写法（2026-12-07 补）：
      `6-5±0.15`       → 数量 6、名义 5、对称公差 ±0.15
      `3/8-∅5.8±0.2`   → 螺纹 3/8、直径 5.8、±0.2
      `4-5.8±0.1▼`     → 尾部装饰符号先剥掉

    P0 整改（2026-12-09，M50/G68 演练实测）：
      P0-1 容器符号 ▽/⊕ **不再当装饰删掉**，切出来记 `anchor`（焊接三角+编号）/
           `form_sym`+`datum`（形位框），编号永不进 nominal；
      P0-2 名义值前导零归约（`02.4`→`2.4`），`0` 开头的「Ø 读成 0」在数量前缀后也还原；
      P0-3 上下偏差 `+a/-b`（含 `/-0`）先于 range 匹配，`/-0` 原样保留；
      P0-4 裸 `0` / `222` 类交给 repair.plausibility 判噪声，这里 mode=none 不硬造。

    mode:
      "sym"   对称公差（±x）        → upper=x, lower=-x
      "asym"  非对称双值（+x/-y）   → upper=x, lower=-y
      "one"   仅上偏差（+x）        → upper=x, lower=None（**图上下偏差缺失，不猜**）
      "range" 范围（a-b）           → nominal=a, mode=range
      "plain" 无公差
      "none"  无法解析（交人工）
    """
    # U+2212（真负号 −）与 ASCII `-` 视觉相同，但下游正则/入库只认后者。
    # 进来先归一，避免"看着是上下偏差、判成 mode=none"（2026-12-08 M50 p2 实测）。
    if text:
        text = text.replace("\u2212", "-").replace("\uff0d", "-")

    # ---- P0-1：先切容器，容器内容记进 anchor/form_sym，绝不让三角编号流进数值 ----
    _anchor = None
    _form_sym = None
    _datum = None
    try:
        import container_sym as _cs
    except Exception:
        _cs = None
    if _cs is not None:
        _head, _rest, _info = _cs.split_container(text)
        if _info.get("kind") == "form" and _info.get("symbol"):
            # 形位框：`⊕φ0.4 A B C` → 整体记 form_tol 线索，数值仍解析出来供对账，
            # 但 domain 由 annot_grammar.domain_of 按 form_sym 判走 form_tol，不污染 dimension。
            _form_sym = _info["symbol"]
            _datum = _info.get("datum")
            text_body = _rest
        elif _info.get("symbol") or _info.get("code"):
            _anchor = {"symbol": _info.get("symbol"), "code": _info.get("code")}
            text_body = _rest
        else:
            text_body = text
    else:
        text_body = text

    t = normalize.normalize_symbols(text_body or "")
    if not t:
        # 整串就只剩容器（极端情况）：不造数值，留证据交人工
        return {"nominal": None, "mode": "none", "upper": None, "lower": None,
                "raw": text, "anchor": _anchor, "form_sym": _form_sym, "datum": _datum}

    # ---- 轮次 35：倒角 `C1`（原本还有「括号代号」一条，探针阶段被既有单测否掉，见 ②）----
    # 要求**整串被吃掉**（不留尾巴），否则退回原逻辑 → 不造半截值。
    #
    # ① 倒角 `C1` / `C0.5` / `C10`：`annot_grammar.parse` 早已认成 kind=chamfer、
    #    nominal=1.0，但交付侧没这条分支 → 全批 12 条倒角在契约里 nominal=None，
    #    客户拿到「一条没有数值的尺寸」。倒角不带公差 → mode="plain"，另标 chamfer=True。
    _mch = re.match(r"^C(\d+(?:\.\d+)?)$", t)
    if _mch:
        return {"nominal": _strip_lead_zero(_mch.group(1)), "mode": "plain",
                "upper": None, "lower": None, "raw": text,
                "anchor": _anchor, "form_sym": _form_sym, "datum": _datum,
                "chamfer": True}
    # ② ~~括号公差代号 `96(h)`~~ —— **轮次 35 探针阶段就否掉了，不留代码**。
    #    原想法：括号内是公差代号，剥掉后名义值成立（5 条）。
    #    被既有单测 `test_output_contract`「时长(24(h)) 不当尺寸」当场拦下：
    #    `(h)` = **hours**（M50 技术要求里的盐雾/恒温恒湿试验时长 96h / 144h / 240h），
    #    把它当尺寸 = 把「试验 96 小时」交付成「尺寸 96mm」，是编造。
    #    这 4 条留在 §五：它们的问题不是「解析不出值」，而是**域判错**
    #    （技术要求时长落在 dimension 域），要按域重判处理，不能靠解析硬造值。

    # P0-1：`[1]Ø5.2±0.1` / `[12]6-Ø7` —— 引出序号框 `[n]` 是图面编号，不是数值的一部分。
    # 旧链路不剥它 → `105.2`、`176-07`。剥出来的 code 挂 anchor.code，永不进 nominal。
    _mcode = re.match(r"^\s*[\[〔（(]\s*([A-Za-z]?\d{1,3})\s*[\]〕）)]\s*", t)
    if _mcode and _parse_core(t[_mcode.end():].strip(), text)["nominal"] is not None \
            or (_mcode and re.match(r"^\s*[\[〔]\s*\d{1,3}\s*[\]〕]", t)):
        _code = _mcode.group(1)
        _inner = t[_mcode.end():].strip()
        _r = parse_dimension(_inner) if _inner is not text else _parse_core(_inner, text)
        _r["anchor"] = _r.get("anchor") or {"symbol": "[ ]", "code": _code}
        _r["anchor"]["code"] = _code
        _r.setdefault("repair", "")
        _r["repair"] = (_r["repair"] + "|R1c_序号框留存:%s" % _code).strip("|")
        return _attach_container(_r, _r.get("anchor"), _r.get("form_sym"), _r.get("datum"), text)

    # --- 前缀/装饰剥离（只在直接解析失败时尝试，避免改变既有语义）---
    # 尾部装饰符号：`4-5.8±0.1▼`、`8x*`、`☆` 等（▽ 已被 container_sym 切走，这里只剩残尾）
    core = re.sub(r"[▼▽☆★※*]+$", "", t).strip()

    # P0-2：`2-02.4` / `176-07±0.1` —— 数量前缀后面那个「Ø 读成的 0」在这里收掉。
    # 只在「短数量前缀 + 0 + 数字」这种确定形态下把 0 还原成 φ（留痕 R7_零补直径），
    # 不动 `2-0.5`（纯小数）、不动 `10-3.5`（0 前面是 1，不是前导）。
    m0 = re.match(r"^(\d{1,2})\s*[-×xX]\s*0+(?=\d)", core)
    if m0:
        _fixed = "%s-%s%s" % (m0.group(1), "φ", core[m0.end():])
        r = _parse_core(_fixed, text)
        if r["nominal"] is not None:
            r["count"] = int(m0.group(1))
            r["repair"] = "R7_零补直径"
            return _attach_container(r, _anchor, _form_sym, _datum, text)

    # P2-A6（2026-12-09）：`10-3.5` —— 裸整数 + 裸小数（无 Ø/公差/×）。
    # 图纸不会写「3.5 处」，判范围；nominal 取左端（与 _RE_RANGE 同口径）。
    # 左右颠倒（10 > 3.5）标 p2_a6_desc，供人工注意，不静默当正常范围。
    _mbr = re.match(r"^\s*(\d{1,3})\s*[-\uFF0D\u2212]\s*([1-9]\d{0,2}\.\d+)\s*$", core)
    if _mbr:
        _a, _b = _mbr.group(1), _mbr.group(2)
        _out = {"nominal": _strip_lead_zero(_a), "mode": "range",
                "upper": _b, "lower": _strip_lead_zero(_a), "raw": text,
                "p2_a6": "range_bare_decimal"}
        if float(_a) > float(_b):
            _out["p2_a6_desc"] = 1
        return _attach_container(_out, _anchor, _form_sym, _datum, text)

    # 数量前缀：`6-5±0.15`（6 处）、`2-φ2.4±0.08`
    m = re.match(r"^(\d{1,2})\s*[-×xX]\s*(?=[φ∅Rr]?\s*\d)", core)
    if m and re.match(r"^0+(?:\.0+)?$", core[m.end():].strip()):
        # P0-4：`8-0` 尾段是裸零（多为箭头/尺寸线端点被读成 0），别造出 nominal=0 的“尺寸”
        return _attach_container({"nominal": None, "mode": "none", "upper": None, "lower": None,
                                  "raw": text, "count": int(m.group(1)),
                                  "reject": "C023_OCR_NOISE_FRAGMENT:数量后裸零"},
                                 _anchor, _form_sym, _datum, text)
    if m:
        r = _parse_core(core[m.end():].strip(), text)
        if r["nominal"] is not None:
            r["count"] = int(m.group(1))
            return _attach_container(r, _anchor, _form_sym, _datum, text)

    # 螺纹前缀：`3/8-∅5.8±0.2`、`M6-...`（`3/8` 是螺纹规格，不是尺寸）
    m = re.match(r"^([Mm]\d+(?:\.\d+)?|\d+/\d+)\s*-\s*(?=[φ∅]?\s*\d)", core)
    if m:
        r = _parse_core(core[m.end():].strip(), text)
        if r["nominal"] is not None:
            r["thread"] = m.group(1)
            return _attach_container(r, _anchor, _form_sym, _datum, text)

    # P0-3：`855+0.6/-0`、`0.5 +0.3/-0.1` 整体形态（名义值**不能**被剥掉，
    # 必须排在 range 匹配前面，否则 `0.5-0.1` 会被当成范围）
    mas = re.match(r"^\s*([φR]?\d+(?:\.\d+)?)\s*[+＋]\s*(\d+(?:\.\d+)?)\s*[/／]\s*[-−－]\s*(\d+(?:\.\d+)?)\s*$", core)
    if mas:
        return _attach_container({"nominal": _strip_lead_zero(mas.group(1)), "mode": "asym",
                                  "upper": "+" + mas.group(2), "lower": "-" + mas.group(3),
                                  "raw": text}, _anchor, _form_sym, _datum, text)

    # ⚠ P0-1：前导 ▽/△ 容器已由 container_sym 在入口切走并记 anchor；
    # OCR 把 φ 读成裸 `V` 的残串（`V05.2`）不在这里瞎补 φ —— 交给 annot_grammar
    # 的 _WELD_OCR 容器通道（有几何/双票证据才认），避免造出 `φ05.2` 这种假名义值。

    # P0 补丁漏掉「直接解析」兜底：原代码有
    #   base = _parse_core(t, text); if base["nominal"] is not None: return base
    # 被删后 `15±0.3` / `105.2±0.1` 这类不匹配任何前缀的普通尺寸全部掉到 None。
    base = _parse_core(t, text)
    if base["nominal"] is not None:
        return _attach_container(base, _anchor, _form_sym, _datum, text)

    return {"nominal": None, "mode": "none", "upper": None, "lower": None,
            "raw": text, "anchor": _anchor, "form_sym": _form_sym, "datum": _datum}


_RE_LEAD_ZERO_DIM = re.compile(r"^([φRr]?)0+(?=\d)")


def _strip_lead_zero(nom):
    """名义值前导零归约：`02.4`→`2.4`、`φ08`→`φ8`；`0.5` / `φ0.5` 不动（P0-2）。"""
    if nom is None:
        return None
    return _RE_LEAD_ZERO_DIM.sub(lambda m: m.group(1), str(nom))


def _attach_container(r, anchor, form_sym, datum, raw):
    """把容器证据挂到解析结果上（不改数值，只加证据字段）。"""
    if anchor:
        r["anchor"] = anchor
    if form_sym:
        r["form_sym"] = form_sym
        if datum:
            r["datum"] = datum
    r["raw"] = raw
    return r


def _parse_core(t, raw):
    """在**已归一化**的串上做形态匹配。prefix 处理在 parse_dimension 里。"""
    m = _RE_SYM.match(t)
    if m:
        return {"nominal": _strip_lead_zero(m.group(1)), "mode": "sym",
                "upper": "+%s" % m.group(2), "lower": "-%s" % m.group(2), "raw": raw}

    m = _RE_ASYM_PAIR.match(t)
    if m:
        return {"nominal": _strip_lead_zero(m.group(1)), "mode": "asym",
                "upper": "+" + m.group(2), "lower": "-" + m.group(3), "raw": raw}

    m = _RE_ONE_SIDED.match(t)
    if m:
        # 单侧公差：下偏差在图上未读到 → lower 明确置 None，由人工补（**不猜**）
        return {"nominal": _strip_lead_zero(m.group(1)), "mode": "one",
                "upper": "+" + m.group(2), "lower": None, "raw": raw}

    # P0-3：上下偏差必须**先于** range 匹配。`8-0` 这类「数量前缀+单个 0」旧代码判成
    # range(nom=8, upper=0, lower=8) 是假范围；没有 `+` 就不认 asym，交下游判噪声。
    m = _RE_RANGE.match(t)
    if m:
        # 范围右端为裸 0（`8-0`）几乎必是 `8-Ø…` 被吃掉符号的残骸 → 不造范围，交人工/噪声
        if m.group(2) in ("0", "00"):
            return {"nominal": None, "mode": "none", "upper": None, "lower": None, "raw": raw}
        _rr = {"nominal": _strip_lead_zero(m.group(1)), "mode": "range",
               "upper": m.group(2), "lower": _strip_lead_zero(m.group(1)), "raw": raw}
        # P2-A6 同口径：左端 > 右端（`176-07`）的"递减范围"几乎必是读错/粘连，
        # 不静默当正常范围——保留 mode 但打标记，让人一眼看到可疑。
        try:
            if float(m.group(1)) > float(m.group(2)):
                _rr["p2_a6_desc"] = 1
        except (TypeError, ValueError):
            pass
        return _rr

    m = _RE_PLAIN.match(t)
    if m:
        return {"nominal": _strip_lead_zero(m.group(1)), "mode": "plain",
                "upper": None, "lower": None, "raw": raw}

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


_SEM_CACHE = {}


def _semantics_of(it):
    """把 token 交给知识库「看懂」：这是什么、各成分是什么、依据哪条国标。

    用户 2026-12-14：「VLM 只管看清，他看不懂意思的。知识库有但没接进链路的后果，
    就是没有看懂的语义往往会导致看错。看清 + 看懂 结合起来就是看准确。」

    · 结果按 token 缓存（同一 token 在契约里反复出现，0.04ms/次 × 3000 条不必重复算）
    · 失败不影响契约生成** —— 知识库缺文件/语法异常都只记 error，
      绝不让整份契约生不出来（宁可少一个解释字段，也不能交付中断）
    · **优先复用链路上游挂好的那份**（chain 在 fuse 之后统一挂过一次）：
      同一条 token 在不同环节必须得到同一个解释，重算会引入不一致。
    """
    pre = it.get("semantics")
    if isinstance(pre, dict) and (pre.get("kind") or pre.get("error")):
        return pre
    tok = (it.get("token") or "").strip()
    if not tok:
        return None
    if tok in _SEM_CACHE:
        return _SEM_CACHE[tok]
    try:
        import sys as _sys
        _src = os.path.dirname(os.path.abspath(__file__))
        if _src not in _sys.path:
            _sys.path.insert(0, _src)
        from kb import get_kb
        _kb = get_kb()
        r = _kb.explain(tok, item=it)
        _tgt = it.get("target")
        _dtok = it.get("manual_read") or tok
        out = {
            "kind": r.get("kind"),
            "explain": r.get("explain"),
            "desc": _kb.describe(_dtok, target=_tgt),
            "target": _tgt,
            "frame": r.get("frame"),
            "parts": r.get("parts"),
            "unknown": r.get("unknown") or [],
            "basis": r.get("basis"),
        }
    except Exception as ex:
        out = {"error": "%s: %s" % (type(ex).__name__, ex)}
    _SEM_CACHE[tok] = out
    return out


def _position_semantics_of(it, img_size=None):
    """位置语义明细（① 通道升级）。dim_layout 是纯函数、零 IO，失败只留 None，
    绝不让契约生不出来。只投影给有有效 bbox 的条目。"""
    bbox = it.get("bbox")
    if not bbox or len(bbox) < 4:
        return None
    try:
        if not any(float(v) for v in bbox):
            return None
    except (TypeError, ValueError):
        return None
    try:
        import dim_layout
        return dim_layout.describe(it, img_size)
    except Exception:
        return None


def _item_out(it, index, zones=None, img_size=None):
    # `dimension_override` 供通道在**明确知道解析会错**时直接给出正确解析。
    # 目前唯一使用者是 DWG 通道：`4-<>` 的 `<>` 按测量值填成 `4-3.5` 后，
    # parse_dimension 会按 P2-A6 判成范围（4 到 3.5），而真实语义是「4 处 3.5」。
    # 不传这个字段的通道（PDF 全部）行为完全不变。
    _ov = it.get("dimension_override")
    d = dict(_ov) if isinstance(_ov, dict) else parse_dimension(it.get("token", ""))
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
        # 四态出口（D-20/D-21）：extracted / need_confirm / conflict / aux。
        # 与 review_required 是两个维度 —— 前者说"裁决性质"，后者说"要不要人看"。
        # 映射权威是 reason_codes 注册表的 disposition（见 src/outcome.py）。
        "outcome": _outcome.classify(it),
        # 连续单数字带的序列证据（轮次 9 补）：归因中性化之后（轮次 5），
        # note 里只有"连续单数字带"一句，查不到"哪个轴、哪些值、多长"。
        # 这份结构证据是 seq_mark 唯一可回查的依据，不投影就等于没有。
        "seq_run": it.get("seq_run"),
        # 语义解释（看懂层）：这条到底是什么、各成分是什么、依据哪条国标。
        # 只解释不决策 —— 采信与否仍看 status / review_required。
        "semantics": _semantics_of(it),
        # 位置语义明细（2026-12-17 ① 通道升级）：这条尺寸/文字在整图的带区/区段、
        # 语义角色、置信分级、规则链、国标依据、指边能力。解决"散明细拼不回原图、
        # 讲不清、没法向上游交付"。与 semantics 不冲突：semantics 解释 token 内部结构
        # （公差/符号），position_semantics 解释"这条在整图的位置与角色"。
        # edge_claim 永不伪造 closed（当前不产尺寸界线几何），low 强制 needs_human。
        "position_semantics": _position_semantics_of(it, img_size),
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

    # 2026-12-09：datum 基准字母不进标注队列（见文件头 DU 注释）。
    # 判据窄：只认 datum 域 + `A` / `AB` / `A5` 这种基准记号形态。
    _RE_DATUM_GLYPH = re.compile(r"^[A-Z]{1,2}\d?$")

    def _is_datum_glyph(o):
        if (o.get("domain") or "") != "datum":
            return False
        return bool(_RE_DATUM_GLYPH.match((o.get("token") or "").strip()))

    # ---- 解析 `_dup_idx` → `dup_of`（2026-12-12 轮次 25）----
    # `link_same_place` 只存内部索引（此时还没有 id，且 crosscheck 之后会 sort）。
    # 到这里 id 已分配、顺序已定，才解析成稳定 id。指向自己或越界 → 视为无效 dup。
    _by_obj = {id(it): outs[_k] for _k, it in enumerate(items)}
    for _i, _o in enumerate(outs):
        _oid = (items[_i] or {}).get("_dup_objid")
        if _oid is None:
            continue
        _tgt = _by_obj.get(_oid)
        if _tgt is not None and _tgt.get("id") != _o.get("id"):
            _o["dup_of"] = _tgt.get("id")
        else:
            _o["dup_of"] = None          # 自指/找不到目标：不许当成"已被代表"而放行

    # ---- 兜底：`dup_of` 指向自己 → 清空并恢复占队列（2026-12-12 轮次 25）----
    # 这是**字符串比较**，不依赖索引/对象 id，绝对可靠。
    # 前面两种"稳定标识"都试过并失败：
    #   ① `"#%d" % best`（索引）—— crosscheck 末尾有 items.sort()，索引全变
    #   ② `id(items[best])`（对象 id）—— 链路里 items 会被重建，会话内 id 失效
    # 所以不追求"完美还原 dup 关系"，只保证一条铁律：**不许因为一条假的 dup 被静默放行**。
    _fixed = 0
    for _o in outs:
        _d, _i = _o.get("dup_of"), _o.get("id")
        if _d and _i and _d == _i:
            _o["dup_of"] = None
            if not _o["review_required"]:
                _o["review_required"] = True
                _fixed += 1
    if _fixed:
        quality = dict(quality or {})
        _w = list(quality.get("warnings") or [])
        _w.append("dup_of_self_reference_fixed:%d" % _fixed)
        quality["warnings"] = _w

    review_all = [o for o in outs if o["review_required"]]
    review = [o for o in review_all
              if (o.get("domain") or "") in ANNOT_DOMAINS and not _is_datum_glyph(o)]
    aux = [o for o in review_all if o not in review]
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

    # ---- 最后一道闸：`dup_of` 自指（2026-12-12 轮次 25 二次修）----
    # 上面 528 行那道兜底在单测里生效、在真实链路里却不生效 —— 说明中间还有代码
    # 重新写了 dup_of。与其一层层追，不如在**返回前**再判一次：
    # 字符串比较不依赖任何索引/对象身份，是唯一可靠的判据。
    _fixed2 = 0
    for _it in doc.get("items") or []:
        _d, _i = _it.get("dup_of"), _it.get("id")
        if _d and _i and _d == _i:
            _it["dup_of"] = None
            if not _it.get("review_required"):
                _it["review_required"] = True
                _fixed2 += 1
    if _fixed2:
        _q = doc.setdefault("quality", {})
        _w2 = list(_q.get("warnings") or [])
        _w2.append("dup_of_self_reference_fixed_final:%d" % _fixed2)
        _q["warnings"] = _w2
        # 队列是按改动前的 review_required 算的，这里必须同步重建
        _ra = [o for o in doc["items"] if o.get("review_required")]
        doc["review_queue"] = [o for o in _ra
                               if (o.get("domain") or "") in ANNOT_DOMAINS
                               and not _is_datum_glyph(o)]
        _rq = {id(o) for o in doc["review_queue"]}
        doc["aux_queue"] = [o for o in _ra if id(o) not in _rq]
        doc.setdefault("metrics", {})
        doc["metrics"]["review_annotation"] = len(doc["review_queue"])
        doc["metrics"]["review_aux"] = len(doc["aux_queue"])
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
