# -*- coding: utf-8 -*-
"""字段覆盖度自检（方案 §8.3）：拦的是「该有的没有」，不是「没提取到多少」。

文件名为什么叫 cov_check 而不是 coverage
--------------------------------------
`coverage` 是 pytest-cov 依赖的第三方包名。本项目 `sys.path` 把 `src/` 放在最前，
一旦同名，任何 `import coverage`（包括工具链自己的）都会拿到本文件，
症状是 pytest 报一堆莫名其妙的属性缺失。改名是最省事的避坑方式，别改回去。

为什么必须有这一层
------------------
`build_contract(only_confirmed=True)` 会把 21 条 unknown 剔到 needs_review，
交付契约里只剩 18 条 confirmed，于是 cgr=1.0、"全部接地"——**这是裁剪出来的漂亮数字**。
方案 §8.3 的原话是「覆盖度不看提取到多少，看该有的有没有、有的敢不敢认」，
所以本模块**一律看全量**（`all_features` 含 unknown），不看裁剪后的交付内容。

四类判定
--------
- `pass`：达到期望
- `fail`：CS 项有 unknown/conflict，或 BS 项缺口率超阈值 → BLOCKED
- `n/a`：图上本来就没有这个字段（期望基数 0），不算缺失
- `not_checked`：本版本没有独立通道能判，**显式承认没查**（不许假装查过）

关于「期望基数」的纪律
----------------------
期望基数必须来自**独立于提取器的第二个通道**（数 DXF 实体、数条款），
否则就是自己给自己出题（B③ 判据没有区分度、Goodhart）。
凡做不到独立通道的行，只有两种出路：标 `n/a`，或标 `not_checked` 并写清原因。
绝不允许「提取器读到 5 个就期望 5 个」这种自证。

等级定义（本项目自定义，见方案 §8.3）
CS=直接决定加工尺寸，错即废品；BS=影响工艺与检验，错可返工；AS=呈现与追溯。
CI 门槛：CS 类 unknown+conflict=0；BS 类缺口率 ≤2%；AS 类不设限但必须记。
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lexicon

BS_MAX_GAP = 0.02          # 方案 §8.3：BS 类 unknown+conflict ≤2%
CGR_MIN = 0.99             # 方案 §8.3 / §8.2

# 形位公差符号 / 热处理词 / Ra 形态一律来自 config/lexicon.json（经 lexicon.py 编译），
# 与 feature_extract 用同一份——判据与实现不同源，报告会出现"明明有却报漏"。
GT_SYMBOLS = lexicon.GT_SYMBOLS
HEAT_RE = lexicon.HEAT_RE
RA_RE = lexicon.RA_RE


def probe_dxf(path):
    """独立通道：直接数 DXF 实体，回答「图上有没有这个字段」。

    与 feature_extract 的区别：那边走「DIMENSION 文本 + CIRCLE 半径匹配」的提取逻辑，
    这边只数实体类型/文字形态，不参与任何匹配——所以它能当裁判。
    """
    import ezdxf
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    out = {"gt_frames": 0, "surface_marks": 0, "heat_texts": 0,
           "dims": 0, "entities": 0}
    for e in msp:
        t = e.dxftype()
        out["entities"] += 1
        if t == "TOLERANCE":
            out["gt_frames"] += 1
        elif t == "DIMENSION":
            out["dims"] += 1
        elif t in ("TEXT", "MTEXT"):
            try:
                txt = e.plain_text() if t == "MTEXT" else (e.dxf.get("text", "") or "")
            except Exception:              # noqa: BLE001
                txt = ""
            if any(s in txt for s in GT_SYMBOLS):
                out["gt_frames"] += 1
            if RA_RE.search(txt):
                out["surface_marks"] += 1
            if HEAT_RE.search(txt):
                out["heat_texts"] += 1
    return out


def _row(name, level, expected, found, unknown=0, conflict=0, rule="", detail="",
         status=None):
    """判据只有一条：**unknown + conflict > 0 即 fail**（方案 §8.3 原话）。

    2026-11-26 收口：原实现有第二条 fail 路径 `found < expected`，它不把缺口计入
    unknown，于是报告里会出现"unknown=0 却判 fail"——读者无法解释，而且和方案的
    唯一判据不一致（两套逻辑迟早各算一套，D③）。
    现在把缺口显式补成 unknown（多一个 `missing` 字段便于追溯是"漏取"还是"声明为未知"）。
    """
    if status is None:
        missing = max(0, int(expected) - int(found) - int(unknown) - int(conflict))
        if missing:
            unknown = int(unknown) + missing
        # 先判"有东西但不对"，再判"本来就没有"：反过来的话 expected=0 的兜底行
        # （多源冲突项）会把 conflict 吞成 n/a。
        if unknown or conflict:
            status = "fail"
        elif expected == 0:
            status = "n/a"
        else:
            status = "pass"
    else:
        missing = 0
    return {"row": name, "level": level, "expected": expected, "found": found,
            "unknown": unknown, "conflict": conflict, "missing": missing,
            "rule": rule, "detail": detail, "status": status}


def _count_conflicts(node, path=""):
    """递归数 status=conflict 的叶子（含 tolerance/fit/material 等嵌套字段）。"""
    n = 0
    if isinstance(node, dict):
        if node.get("status") == "conflict":
            n += 1
        for k, v in node.items():
            n += _count_conflicts(v, "%s/%s" % (path, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            n += _count_conflicts(v, "%s/%d" % (path, i))
    return n


def _tech_gaps(tech_reqs):
    """条款编号连续性：按 (零件, 图框) 分组，1..max 缺号即 conflict。"""
    groups = {}
    for t in tech_reqs or []:
        groups.setdefault((t.get("part_id"), t.get("frame")), []).append(t.get("idx"))
    gaps = []
    for key in sorted(groups, key=lambda k: (str(k[0]), k[1] or 0)):
        got = sorted(x for x in groups[key] if isinstance(x, int))
        if not got:
            continue
        want = set(range(1, max(got) + 1))
        miss = sorted(want - set(got))
        if miss:
            gaps.append({"part_id": key[0], "frame": key[1], "missing": miss})
    return gaps


def build(doc, all_features=None, probe=None):
    """→ {"rows", "verdict", "blocking", "stats"}

    `all_features` 必传全量（含 unknown）；传 None 时退回 doc["features"]，
    但会在 stats 里标明 `scope: "delivered_only"`——那种情况的 cgr 不可信，要看得见。
    """
    feats = all_features if all_features is not None else (doc.get("features") or [])
    scope = "full" if all_features is not None else "delivered_only"
    probe = probe or {}
    rows = []

    # R1 特征 kind 与计数（CS）—— 看 field_status["kind"]，不看整条 status
    # 2026-11-26 改：整条 status 会把"数值确定、类型未定"算成 0，
    # 这两件事可信度不同，必须分开数（否则 39 个可用直径被 21 条类型未定一起拖下水）
    n_all = len(feats)
    kind_ok = [f for f in feats
               if (f.get("field_status") or {}).get("kind") == "confirmed"]
    kind_inf = [f for f in feats
                if (f.get("field_status") or {}).get("kind") == "inferred"]
    kind_unk = [f for f in feats
                if (f.get("field_status") or {}).get("kind") == "unknown"]
    kind_bad = [f for f in feats
                if (f.get("field_status") or {}).get("kind") == "conflict"]
    rows.append(_row(
        "特征kind与计数", "CS", n_all, len(kind_ok),
        unknown=len(kind_unk) + len(kind_inf), conflict=len(kind_bad),
        rule="按 field_status.kind 计：confirmed 才算 found；"
             "inferred（单源推断）与 unknown（无证据）都算缺口——"
             "CS 级字段不许拿推断交付。zoom_verify 抽检计数未接入，以声明数为期望（下界）",
        detail="%d 条声明：确认 %d ｜ 推断 %d（有同直径圆但不足以确认）｜ "
               "无证据 %d ｜ 冲突 %d"
               % (n_all, len(kind_ok), len(kind_inf), len(kind_unk), len(kind_bad))))

    # R2 尺寸数值 + 单位（CS）—— 看 field_status["dia"]
    # 证据是 DIMENSION 的 measurement（CAD 按真实几何算出来的），不是"有没有圆"
    dia_ok = [f for f in feats
              if (f.get("field_status") or {}).get("dia") == "confirmed"]
    dia_unk = [f for f in feats
               if (f.get("field_status") or {}).get("dia") == "unknown"]
    dia_cf = [f for f in feats
              if (f.get("field_status") or {}).get("dia") == "conflict"]
    rows.append(_row(
        "直径/宽度/深度数值", "CS", len(feats), len(dia_ok),
        unknown=len(dia_unk), conflict=len(dia_cf),
        rule="按 field_status.dia 计：DIMENSION.measurement 与标注文本一致才算确认；"
             "不一致即 text override（假尺寸），标 conflict 交人判",
        detail="已确认 %d 条；未取到 measurement %d 条；文本≠测量 %d 条%s"
               % (len(dia_ok), len(dia_unk), len(dia_cf),
                  ("（%s）" % ",".join(f.get("fid") for f in dia_cf[:5])) if dia_cf else "")))

    # R3 公差（CS）：tol 或 fit 二选一且带 status
    no_tol = [f.get("fid") for f in feats
              if not f.get("tolerance") and not f.get("fit")]
    def _tol_st(f):
        return (f.get("field_status") or {}).get(
            "tol", (f.get("tolerance") or {}).get("status"))
    tol_ok = [f for f in feats if _tol_st(f) == "confirmed"]
    tol_inf = [f for f in feats if _tol_st(f) == "inferred"]
    tol_unknown = [f.get("fid") for f in feats if _tol_st(f) == "unknown"]
    rows.append(_row(
        "公差（tol/fit）", "CS", len(feats), len(tol_ok),
        unknown=len(tol_inf) + len(tol_unknown) + len(no_tol),
        rule="confirmed 才算 found（公差只有标注文本一条来源，按 L3 纪律单源最多 inferred）；"
             "asymmetric 必须原样（tol_compare 把关）",
        detail="确认 %d ｜ 单源推断 %d（图上读到但无法互证）｜ 无记录 %d"
               % (len(tol_ok), len(tol_inf),
                  len(tol_unknown) + len(no_tol))))

    # R4 几何公差框格（CS）：期望来自 DXF 实体计数，不是提取结果
    gt_expected = int(probe.get("gt_frames") or 0)
    gt_found = sum(len(f.get("geom_tol") or []) for f in feats)
    rows.append(_row(
        "几何公差框格与基准", "CS", gt_expected, gt_found,
        rule="期望基数 = DXF 里 TOLERANCE 实体数 + 含形位公差符号的文字数（独立通道）",
        detail="图上 %d 处、契约 %d 处" % (gt_expected, gt_found)))

    # R5 表面结构 Ra（BS）
    ra_expected = int(probe.get("surface_marks") or 0)
    ra_found = len([f for f in feats if (f.get("surface") or {}).get("value")])
    rows.append(_row(
        "表面结构Ra", "BS", ra_expected, ra_found,
        rule="期望基数 = 含 Ra 数值的文字数（独立通道）；GB/T 131 文法校验",
        detail="图上 %d 处、契约 %d 处" % (ra_expected, ra_found)))

    # R6 材料牌号（CS）：按零件判，不看顶层聚合。
    # 2026-11-26 材料进 L3 投票后：inferred（单源）也算缺口——CS 级字段
    # 不许拿单源推断交付（与 kind 的口径一致）。两源一致才算 found。
    parts = doc.get("parts") or []
    mat_conf = [p["part_id"] for p in parts
                if (p.get("material") or {}).get("status") == "conflict"]
    mat_unk = [p["part_id"] for p in parts
               if (p.get("material") or {}).get("status") in (None, "unknown")]
    mat_inf = [p["part_id"] for p in parts
               if (p.get("material") or {}).get("status") == "inferred"]
    mat_ok = [p["part_id"] for p in parts
              if (p.get("material") or {}).get("status") == "confirmed"]
    rows.append(_row(
        "材料牌号", "CS", len(parts), len(mat_ok),
        unknown=len(mat_unk) + len(mat_inf), conflict=len(mat_conf),
        rule="每零件一份材料且**两源确认**（标题栏+PDF 互证）；单源 inferred 与 "
             "conflict 都算缺口——CS 不许拿单源交付",
        detail="两源确认 %d ｜ 单源 %s ｜ conflict %s ｜ unknown %s"
               % (len(mat_ok), ",".join(mat_inf) or "-",
                  ",".join(mat_conf) or "-", ",".join(mat_unk) or "-")))

    # R6b 材料互证（顶层票型，CS）：契约 material 字段的证据等级
    # 这是 40.2 的对账行：单源 inferred / 冲突 conflict 都必须在这里看得见，
    # 不许"投票升级了但覆盖度表不知道"。
    m = doc.get("material") or {}
    m_st = m.get("status") or "unknown"
    m_srcs = sorted({p.get("channel") for p in (m.get("provenance") or [])})
    rows.append(_row(
        "材料互证(顶层)", "CS", 1, 1 if m_st == "confirmed" else 0,
        unknown=1 if m_st in ("unknown", "inferred") else 0,
        conflict=1 if m_st == "conflict" else 0,
        rule="顶层 material 的 L3 票型：两源（标题栏+PDF）一致才 confirmed",
        detail="status=%s ｜ 证据通道：%s%s" % (
            m_st, "、".join(m_srcs) or "无",
            (" ｜ %s" % (m.get("reason") or "")[:40]) if m_st != "confirmed" else "")))

    # R7 热处理（BS）：条款反查
    # 期望用「去重后的独特要求」而不是条款条数：同一零件的两版图写同一句热处理要求
    # 是图纸事实（实测 T01/T04/T05 各一对），按条数算会让这一行永远红。
    heat_in_reqs = [t for t in (doc.get("tech_reqs") or [])
                    if HEAT_RE.search(t.get("text") or "")]
    uniq = {(t.get("part_id"), re.sub(r"\s+", "", t.get("text") or ""))
            for t in heat_in_reqs}
    heat_found = len(doc.get("heat_treatment") or [])
    rows.append(_row(
        "热处理", "BS", len(uniq), heat_found,
        rule="条款按 (零件,文本) 去重后计数；同一来源，只能验证『该填的填了』，"
             "不能验证『条款本身全不全』",
        detail="条款命中 %d 条→去重 %d 条要求；heat_treatment %d 条；图上热处理文字 %s 处"
               % (len(heat_in_reqs), len(uniq), heat_found,
                  probe.get("heat_texts", "?"))))

    # R8 条款完整性（CS）
    gaps = _tech_gaps(doc.get("tech_reqs"))
    rows.append(_row(
        "技术要求条款", "CS", len(doc.get("tech_reqs") or []),
        len(doc.get("tech_reqs") or []), conflict=len(gaps),
        rule="编号连续（按零件+图框分组），缺号即 conflict——缺号说明解析跳行",
        detail=("缺号：%s" % gaps[:3]) if gaps else ""))

    # R9 anchor 与接地率（CS）
    # 除"有没有 anchor"，还查 anchor **内部是否自洽**：bbox 中心必须落在 view_id
    # 那张视图的范围内。2026-11-26 实测发现 18/18 条 confirmed 的 view_id（标注所在）
    # 与 bbox（圆所在）各指一处——契约能过校验，但语义上"这个孔在两个地方"。
    no_anchor = [f.get("fid") for f in feats if not (f.get("anchor") or {}).get("view_id")]
    vmap = {v.get("view_id"): v.get("bbox") for v in (doc.get("views") or [])
            if isinstance(v.get("bbox"), list) and len(v["bbox"]) == 4}
    mismatch = []
    for f in feats:
        a = f.get("anchor") or {}
        vb = vmap.get(a.get("view_id"))
        bb = a.get("bbox") or []
        if not vb or len(bb) != 4:
            continue
        cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
        if not (vb[0] - 5 <= cx <= vb[2] + 5 and vb[1] - 5 <= cy <= vb[3] + 5):
            mismatch.append(f.get("fid"))
    # 字段级 cgr（dia/kind/tol 三叶子），与契约 quality.cgr 同口径
    leaves = sum(len((f.get("field_status") or {})) or 3 for f in feats)
    ok_leaves = sum(1 for f in feats
                    for k in ("dia", "kind", "tol")
                    if (f.get("field_status") or {}).get(k) == "confirmed")
    cgr = (ok_leaves / float(leaves)) if leaves else 0.0
    # found 只数"已接地**且** anchor 自洽"的；缺口（含未接地）统一由 _row 补成 unknown。
    # 原实现 found=39 同时 unknown=21，一个行里总数和缺数打架。
    grounded_ok = max(0, n_all - len(no_anchor) - len(mismatch))
    rows.append(_row(
        "anchor.bbox与view_id", "CS", n_all, grounded_ok,
        rule="每个叶子有 anchor；anchor.bbox 必须落在 anchor.view_id 范围内；"
             "全量 CGR≥0.99（不是裁剪后的 1.0）",
        detail="全量 cgr=%.4f；anchor 自相矛盾 %d 条%s"
               % (cgr, len(mismatch),
                  ("（%s）" % ",".join(str(x) for x in mismatch[:5])) if mismatch else "")))

    # R10 冲突项（CS）
    n_conflict = _count_conflicts(doc)
    rows.append(_row(
        "多源冲突项", "CS", 0, 0, conflict=n_conflict,
        rule="契约里任何 status=conflict 都必须为 0 才放行",
        detail="conflict 叶子 %d 个" % n_conflict))

    # R11 视图 role 与 bbox（AS）
    # 2026-11-26 加 bbox 退化检查：`_views_for` 曾因读错键名（bbox vs box）把每个
    # 图框退化成 [0,0,1,1]，契约照样通过校验、报告照样出——假坐标比缺字段更危险。
    views = doc.get("views") or []
    bad_role = [v.get("view_id") for v in views if v.get("role") != "display_only"]
    degenerate = []
    for v in views:
        bb = v.get("bbox") or []
        if len(bb) != 4 or (abs(bb[2] - bb[0]) <= 1.0 and abs(bb[3] - bb[1]) <= 1.0):
            degenerate.append(v.get("view_id"))
    rows.append(_row(
        "视图role与bbox", "AS", len(views), len(views) - len(bad_role) - len(degenerate),
        unknown=len(degenerate),
        rule="本版本恒 display_only（缺口④）；bbox 宽高 >1mm——退化包围盒是假坐标，"
             "AS 类不设阈值但必须记",
        detail="非 display_only：%s；退化 bbox：%s"
               % (bad_role or "-", degenerate or "-")))

    cs_fail = [r for r in rows if r["level"] == "CS" and r["status"] == "fail"]
    # BS 缺口率按**条目**算（方案：BS 类 unknown+conflict ≤2%），不按行数。
    # 按行算的话，一行 fail 就是 100%，多一行 pass 才降到 50%——口径随行数跳，
    # 跟"字段缺口占多少"没关系。
    bs_rows = [r for r in rows if r["level"] == "BS" and r["status"] != "n/a"]
    bs_fail = [r for r in bs_rows if r["status"] == "fail"]
    bs_expected = sum(int(r["expected"]) for r in bs_rows)
    bs_gap_n = sum(int(r["unknown"]) + int(r["conflict"]) for r in bs_rows)
    bs_gap = (bs_gap_n / float(bs_expected)) if bs_expected else 0.0

    blocking = []
    for r in cs_fail:
        blocking.append("CS/%s：expected %s / found %s（unknown %s, conflict %s）"
                        % (r["row"], r["expected"], r["found"],
                           r["unknown"], r["conflict"]))
    if bs_gap > BS_MAX_GAP:
        blocking.append("BS 缺口 %d/%d = %.1f%% > %.0f%%：%s"
                        % (bs_gap_n, bs_expected, bs_gap * 100, BS_MAX_GAP * 100,
                           ",".join(r["row"] for r in bs_fail)))

    return {
        "rows": rows,
        "verdict": "BLOCKED" if blocking else "PASS",
        "blocking": blocking,
        "stats": {"scope": scope, "cgr_full": round(cgr, 4),
                  "cs_fail": len(cs_fail), "bs_gap_rate": round(bs_gap, 4),
                  "bs_gap_n": bs_gap_n, "bs_expected": bs_expected,
                  "n/a": len([r for r in rows if r["status"] == "n/a"]),
                  "checked": len(rows)},
    }


def render_text(report):
    """人读版（进日志/报告，不进机器契约）。"""
    lines = ["字段覆盖度自检  结论：%s" % report["verdict"],
             "%-22s %-3s %8s %8s %8s  %s"
             % ("字段组", "级", "期望", "已有", "状态", "说明")]
    for r in report["rows"]:
        lines.append("%-22s %-3s %8s %8s %8s  %s"
                     % (r["row"], r["level"], r["expected"], r["found"],
                        r["status"], (r["detail"] or r["rule"])[:60]))
    if report["blocking"]:
        lines.append("阻断理由：")
        lines.extend("  - %s" % b for b in report["blocking"])
    return "\n".join(lines)
