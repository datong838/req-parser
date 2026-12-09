# -*- coding: utf-8 -*-
"""统一图纸审核入口：一份输入 → 一份可交付报告。

把已有的两类能力整合成一个产品化出口：
    文本/标注类  →  dim_text（标注 vs 实测）、selfcheck（图内自洽）
    属性/结构类  →  title_block（材料-工艺、剖面样式）、dxf_diff（双版差分）
    符号几何类   →  symbol_probe（粗糙度/锥度符号朝向，代理实体解码）

用法：
    python scripts/run_audit.py <dxf> [--outdir DIR] [--truth 真值.json]

产出（默认 out/audit_<dxf名>/）：
    audit.html    自包含报告（结论 + 逐零件发现 + **能力边界表**）
    audit.json    结构化结果
    audit.txt     纯文本版（便于 grep / 贴邮件）

设计原则（对应自检清单）：
- **能力边界必须写在报告里**：查了什么、查不了什么、为什么。
  不写的话，客户会把"没报"当成"没问题"（盲区 19）。
- **确定性结论与提示性结论分开标注**（盲区 29）：
  确定 = "不符"；依赖语义假设 = "疑似/需确认"。
- 报告不隐藏任何发现，也不夸大：无发现时明写"未发现"并列出已检查项。
"""
import html
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import dxf_diff as xd            # noqa: E402
import dim_text                  # noqa: E402
import selfcheck                 # noqa: E402
import title_block as tb         # noqa: E402
import proxy_content as pc       # noqa: E402
import report_check as rc        # noqa: E402
import view_split as vs          # noqa: E402
import export_csv as ec          # noqa: E402
import svg_render as sr          # noqa: E402
import guards                    # noqa: E402

# ---------------- 审计侧退役（方案 §8.5，2026-11-26） ----------------
# 四个探针已归档到 archive/audit-v1/src/：其检查能力被 crosscheck + quality.cgr 覆盖，
# 且在留出集上与 VAL 指标变化相关性为零（R16 实测，见 tests/validate/r16_baseline.json）。
#
# 注意这里是**显式退役**，不是静默降级：模块不在时 RETIRED 会记名字，
# 报告末尾会列出"哪几类检查已退役"，不许出现"没报=没问题"的错觉（治 D②）。
RETIRED = []
try:
    import symbol_probe as sp
except ImportError:
    sp = None
    RETIRED.append("符号朝向自洽 / 双版符号差分（symbol_probe → archive/audit-v1）")
try:
    import thread_probe as tp
except ImportError:
    tp = None
    RETIRED.append("螺纹画法转换（thread_probe → archive/audit-v1）")
try:
    import tolerance_probe as tol
except ImportError:
    tol = None
    RETIRED.append("公差带大小写一致性（tolerance_probe → archive/audit-v1）")
try:
    import section_probe as sec
except ImportError:
    sec = None
    RETIRED.append("剖切符号投影方向（section_probe → archive/audit-v1）")

# 检查清单（报告里逐项列出"查了/没查"，避免"没报=没问题"的误解）
CHECKS = [
    ("标注值 vs 实测值", "✅ 已查", "确定性",
     "尺寸标注文字覆盖值与实际测量不符（如标注 90° 实测 330°）"),
    ("公差带大小写一致性", "✅ 已查", "提示性",
     "孔的公差带用大写、轴用小写（GB/T 1800.1）；同图大小写混用且数量差≥2 时提示少数派"),
    ("剖面线方向一致性", "✅ 已查", "提示性",
     "同一图框内剖面线出现多种方向（相邻零件方向相反属正常，需确认）"),
    ("材料—工艺相容性", "✅ 已查", "确定性",
     "塑料×金属热处理 / 铸铁×渗碳 / 金属×注塑 等材料学上不可能的组合"),
    ("剖面图案 × 材料", "✅ 已查", "提示性",
     "金属件用非金属交叉网格(ANSI37) 或反之"),
    ("双版矢量差分", "✅ 已查（需两版）", "确定性",
     "线型/线宽/图层/几何/文字/图元增删/整体位移"),
    ("标题栏字段差异", "✅ 已查（需两版）", "确定性",
     "材料、图样代号、比例等属性逐字段比对"),
    ("视图识别", "✅ 已查（仅呈现）", "—",
     "按包围盒空白间隙聚类出主视图/剖视/局部放大；**不参与判定**——跨视图推断实测无区分度"),
    ("尺寸链完整性", "❌ 未实现", "—",
     "判断标注是否构成封闭尺寸链，需尺寸关联关系"),
    ("图形封闭性（断面图）", "❌ 不可用", "—",
     "实测：HATCH 边界本应与轮廓线重合（否则填充溢出），重合率不能判错"),
    ("符号朝向（粗糙度/锥度）", "✅ 已查", "提示性",
     "同一图框内同类符号的朝向应一致；对不一致项报\"需确认\"（实测检出 T02-4、T04-4）"),
    ("剖切符号投影方向", "✅ 已查（需两版）", "差异",
     "剖切符号的实心箭头+端线构成；一侧有、另一侧无 → 未给出投影方向（实测 T04-6）"),
    ("画法语义（整圆 / 3/4 弧）", "✅ 已查（需两版）", "差异",
     "同一特征由整圆变 3/4 弧（螺纹画法）或反向；单版不可判——实测正确图上也有 3/4 弧"),
    ("代理内容差分（公差框/花键/倒角/基准）", "✅ 已查（需两版）", "差异",
     "解码 proxy_graphic 的文本与图元并逐项对比；符号以字库码位表示（i/j/r/m），"
     "码位→含义仍需字库映射 → 只报\"码位变了\"，不解释变成什么"),
    ("主孔/关键尺寸语义", "❌ 不可用", "—",
     "判断'哪个是主孔'属语义，需零件类别知识"),
]

# 退役的检查不许还挂着"✅ 已查"——那正是"没报=没问题"的错觉来源（治 D②）。
# 这里按模块可用性把状态改写成"⛔ 已退役"，并写清去哪找。
_RETIRED_BY_MODULE = {
    "tol": ("公差带大小写一致性",),
    "sp": ("符号朝向（粗糙度/锥度）",),
    "tp": ("画法语义（整圆 / 3/4 弧）",),
    "sec": ("剖切符号投影方向",),
}
_RETIRED_LABEL = "⛔ 已退役（archive/audit-v1）"
_RET_MAP = {}
for _mod, _names in _RETIRED_BY_MODULE.items():
    if globals().get(_mod) is None:
        for _n in _names:
            _RET_MAP[_n] = _RETIRED_LABEL
CHECKS = [(_n, _RET_MAP.get(_n, _st), _k, _d) for (_n, _st, _k, _d) in CHECKS]


def _sev_badge(level):
    # 三级措辞（避免把"数据有差异"说成"确定是错误"）：
    #   high   确定性判据（代数/属性相等性），可直言"不符"
    #   diff   数据层面确凿的差异 —— 但"是否错误"仍需人工判断
    #   medium 依赖语义假设，需确认
    m = {"high": ("确定", "#b93a3a"), "diff": ("差异", "#4a6fa5"),
         "medium": ("需确认", "#b07d1f"), "info": ("提示", "#8a8a8a")}
    txt, color = m.get(level, ("—", "#888"))
    return "<span class='badge' style='background:%s'>%s</span>" % (color, txt)


def _world(pos, origin):
    """把"相对图框"的坐标换成绝对坐标；origin=None 表示 pos 已是绝对坐标。"""
    if not pos:
        return None
    if origin is None:
        return (round(pos[0], 1), round(pos[1], 1))
    return (round(pos[0] + origin[0], 1), round(pos[1] + origin[1], 1))


def _collect(dxf_path):
    """跑完整审查，返回结构化结果 + 文本行。"""
    import ezdxf
    doc = ezdxf.readfile(dxf_path)
    ok_u, msg_u = guards.check_units(doc)
    if not ok_u:
        raise RuntimeError("单位检查未通过：%s" % msg_u)
    msp = doc.modelspace()
    frames = xd.split_by_frames(msp)
    # 图框切不出就停：否则会产出"图框 0 / 零件 0 / 发现 0"的空报告（silent degradation）
    guards.require_frames(frames, doc)
    blocks = tb.read_title_blocks(msp)

    # 标题栏属性挂到图框
    for f in frames:
        x0, y0, x1, y1 = f["box"]
        f["attribs"] = {}
        for b in blocks:
            bx, by = b["insert"]
            if x0 - 10 <= bx <= x1 + 10 and y0 - 10 <= by <= y1 + 10:
                f["attribs"] = b["attribs"]
                break

    groups = {}
    for i, f in enumerate(frames, 1):
        no = (f["attribs"].get("图样代号", "") or "").strip()
        if not no:
            # 读不到图样代号 → **不能假设"这些图框是同一零件的不同版本"**。
            # 实测（2026-11-26 留出集组2）：一张 DXF 里两张不同图纸都读不到代号，
            # 旧逻辑把它们塞进同一个 "" 组当双版差分 → 761 条误报。
            # 现在每框独立成件（单版），宁可少做差分，不做错差分。
            no = "__frame%03d" % i
            f["_no_unread"] = True
        groups.setdefault(no, []).append((i, f))

    parts, lines = [], []
    for no in sorted(groups):
        items = groups[no]
        f0 = items[0][1]
        att = f0["attribs"]
        findings = []
        dim_cov = {"total": 0, "mismatch": 0}

        # 1) 标注 vs 实测
        for i, f in items:
            dim_cov["total"] += sum(1 for e in f["entities"]
                                    if e.dxftype() == "DIMENSION")
            for c in dim_text.scan_dimensions(f["entities"]):
                dim_cov["mismatch"] += 1
                findings.append({
                    "check": "标注值 vs 实测值", "level": "high", "frame": i,
                    "pos": ((round(c["x"], 1), round(c["y"], 1))
                            if c.get("x") is not None else None),
                    "text": c["reason"],
                    "detail": {"measured": c.get("measured"),
                               "labeled": c.get("labeled"),
                               "raw_text": c.get("raw_text")},
                })
        # 1b) 公差带大小写（单版可查：孔大写/轴小写）
        for i, f in items:
            _dims = []
            for e in f["entities"]:
                if e.dxftype() != "DIMENSION":
                    continue
                _t = dim_text.plain(e.dxf.get("text"), e.get_measurement())
                if _t:
                    _dims.append((_t, (e.dxf.defpoint.x, e.dxf.defpoint.y)))
            for fd in (tol.check_case_consistency(tol.collect(_dims)) if tol else []):
                # 用"标注原文"回找它的 defpoint（同数值可能有多条，取第一条即可，
                # 定位图只需要"大致在这里"）
                _p = None
                for _t2, _p2 in _dims:
                    _parsed = tol.parse_diameter(_t2)
                    if _parsed and abs(_parsed[0] - fd["detail"]["value"]) < 1e-6:
                        _p = (round(_p2[0], 1), round(_p2[1], 1))
                        break
                findings.append({"check": "公差带大小写一致性",
                                 "level": fd["level"], "frame": i, "pos": _p,
                                 "text": fd["text"], "detail": fd["detail"]})

        # 2) 剖面方向自洽
        for i, f in items:
            c = selfcheck.check_hatch_consistency(f["entities"])
            if c:
                findings.append({"check": "剖面线方向一致性", "level": "medium",
                                 "frame": i, "text": c["reason"],
                                 "detail": {"angles": c.get("angles")}})
        # 3) 材料-工艺
        seen = set()
        for i, f in items:
            m = f["attribs"].get("产品名称或材料标记", "")
            for issue in tb.check_material_process(m, _spec_text(f)):
                key = (issue["process"], issue["material"])
                if key in seen:
                    continue
                seen.add(key)
                findings.append({"check": "材料—工艺相容性",
                                 "level": "high" if issue["severity"] == "high" else "medium",
                                 "frame": i, "text": issue["reason"],
                                 "detail": {"material": issue["material"],
                                            "process": issue["process"]}})
        # 4) 剖面图案 × 材料（逐帧各自的 pattern）
        for i, f in items:
            pats = {e.dxf.get("pattern_name") for e in f["entities"]
                    if e.dxftype() == "HATCH" and e.dxf.get("pattern_name")}
            m = f["attribs"].get("产品名称或材料标记", "")
            for issue in tb.check_hatch_material(m, pats):
                findings.append({"check": "剖面图案 × 材料", "level": "medium",
                                 "frame": i, "text": issue["reason"],
                                 "detail": {"pattern": issue["pattern"],
                                            "material": issue["material"]}})

        # 5) 符号朝向自洽（单版可用）：同一图框内同类符号的局部形状应一致
        sym_stat = {"n": 0, "by_kind": {}, "skipped": {}, "judged": False,
                    "reason": "", "findings": 0}
        sym_flagged = []   # 已被"图内自洽"报过的符号位置，避免差分重复报同一条
        for i, f in (items if sp else []):
            syms, skipped = sp.extract_symbols(f["entities"], doc)
            r = sp.check_consistency(syms)
            sym_stat["n"] += len(syms)
            if r.get("n_excluded"):
                sym_stat["skipped"]["no_body_shape"] = (
                    sym_stat["skipped"].get("no_body_shape", 0) + r["n_excluded"])
            sym_stat["judged"] = sym_stat["judged"] or r["judged"]
            for k, v in (r.get("by_kind") or {}).items():
                if isinstance(v, int):
                    sym_stat["by_kind"][k] = sym_stat["by_kind"].get(k, 0) + v
            for k, v in (skipped or {}).items():
                sym_stat["skipped"][k] = sym_stat["skipped"].get(k, 0) + v
            if r.get("reason"):
                sym_stat["reason"] = r["reason"]
            for fd in r["findings"]:
                sym_stat["findings"] += 1
                sym_flagged.append(fd.get("handle"))
                findings.append({"check": "符号方向自洽", "level": fd["level"],
                                 "frame": i, "pos": fd.get("pos"),
                                 "text": fd["text"],
                                 "detail": {"symbol": fd["symbol"],
                                            "variant": fd["variant"],
                                            "dist": fd["dist"],
                                            "handle": fd["handle"]}})

        # 5a) 视图数（只呈现，不判定）
        view_counts = {}
        for i, f in items:
            view_counts[i] = [v["n"] for v in vs.split_views(f["entities"])["views"]]

        # 5b) 代理内容覆盖（写进报告：解码了多少、跳过多少）
        prox_stat = {"n": 0, "by_kind": {}, "skipped": {}}
        for i, f in items:
            _recs, _sk = pc.extract(f["entities"], doc)
            prox_stat["n"] += len(_recs)
            for k, v in pc.summarize(_recs)["by_kind"].items():
                prox_stat["by_kind"][k] = prox_stat["by_kind"].get(k, 0) + v
            for k, v in (_sk or {}).items():
                prox_stat["skipped"][k] = prox_stat["skipped"].get(k, 0) + v

        # 6) 双版差分
        diff_info = None
        if len(items) == 2:
            (ia, fa), (ib, fb) = items
            r = xd.diff_entities(fa["entities"], fb["entities"],
                                 fa["origin"], fb["origin"])
            gs = xd.merge_move_groups(xd.summarize_moves(r["moved"]))
            diff_info = {"a": ia, "b": ib, "stats": r["stats"],
                         "changed": r["changed"], "moved_groups": gs,
                         "missing_in_b": r["missing"], "extra_in_b": r["extra"]}

            # 代理内容差分先算：它解码出的"仅某版有"会与 dxf_diff 的
            # "仅某版有 ACAD_PROXY_ENTITY"重复，用归一坐标把后者吃掉（盲区 32）。
            pa_recs, _ = pc.extract(fa["entities"], doc)
            pb_recs, _ = pc.extract(fb["entities"], doc)
            pd = pc.diff_proxies(pa_recs, pb_recs, fa["origin"], fb["origin"],
                                 kinds=PROXY_KINDS)
            a_only_pts = {(round(r["center"][0] - fa["origin"][0], 1),
                           round(r["center"][1] - fa["origin"][1], 1))
                          for r in pd["only_a"]}
            b_only_pts = {(round(r["center"][0] - fb["origin"][0], 1),
                           round(r["center"][1] - fb["origin"][1], 1))
                          for r in pd["only_b"]}

            # 画法语义：整圆 ↔ 3/4 弧（螺纹牙底线），同时吃掉 dxf_diff 的重复行
            # 探针已退役时 tconv/arrows 置空结构（下游只做"是否重复"判断，不做断言）
            tconv = (tp.find_conversions(fa["entities"], fb["entities"],
                                         fa["origin"], fb["origin"], doc)
                     if tp else {"conversions": [], "consumed_a": [], "consumed_b": [],
                                 "findings": []})
            # 剖切符号的投影方向箭头（实心箭头组）
            arrows = (sec.compare(fa["entities"], fb["entities"],
                                  fa["origin"], fb["origin"], doc)
                      if sec else {"consumed_a": [], "consumed_b": [], "findings": []})

            def _arrow_dup(item, consumed):
                return any(item.get("type") == t
                           and abs(item["x"] - x) < 1.5 and abs(item["y"] - y) < 1.5
                           for t, (x, y) in consumed)

            def _conv_dup(item, consumed):
                return any(item.get("type") == t
                           and abs(item["x"] - x) < 1.5 and abs(item["y"] - y) < 1.5
                           for t, (x, y) in consumed)

            def _proxy_dup(item, pts):
                if item.get("type") != "ACAD_PROXY_ENTITY":
                    return False
                return any(abs(item["x"] - x) < 1.5 and abs(item["y"] - y) < 1.5
                           for x, y in pts)
            for c in r["changed"]:
                findings.append({
                    "check": "双版矢量差分", "level": "diff", "frame": ib,
                    "pos": (round(c["x"] + fb["origin"][0], 1),
                            round(c["y"] + fb["origin"][1], 1)),
                    "text": "%s @(%.0f,%.0f)：%s" % (
                        c["type"], c["x"], c["y"],
                        "; ".join("%s %r→%r" % (fd["field"], fd["ok"], fd["ng"])
                                  for fd in c["detail"])),
                    "detail": {"fields": c["fields"]},
                })
            for g in gs:
                if g.get("is_region"):
                    txt = ("区域整体变形/位移：%d 个图元，dx %+.1f~%+.1f、"
                           "dy %+.1f~%+.1f mm（同一区域被缩放+平移），范围 %s"
                           % (g["n"], g["dx_range"][0], g["dx_range"][1],
                              g["dy_range"][0], g["dy_range"][1],
                              [round(v) for v in g["bbox"]]))
                else:
                    txt = ("区域整体偏移 (%+.1f,%+.1f) mm，%d 个图元，范围 %s"
                           % (g["dx"], g["dy"], g["n"],
                              [round(v) for v in g["bbox"]]))
                findings.append({"check": "双版矢量差分", "level": "info",
                                 "frame": ib, "text": txt,
                                 "detail": {"n": g["n"]}})
            for m in r["missing"]:
                if (_proxy_dup(m, a_only_pts) or _conv_dup(m, tconv["consumed_a"])
                        or _arrow_dup(m, arrows["consumed_a"])):
                    continue
                findings.append({
                    "check": "双版矢量差分", "level": "diff", "frame": ia,
                    "pos": (round(m["x"] + fa["origin"][0], 1),
                            round(m["y"] + fa["origin"][1], 1)),
                    "text": "仅框架%d有 %s @(%.0f,%.0f) %s" % (
                        ia, m["type"], m["x"], m["y"],
                        {k: v for k, v in list(m["geom"].items())[:2]}),
                    "detail": dict({"type": m["type"]},
                                   **{k: v for k, v in (m.get("geom") or {}).items()
                                      if k in ("measurement", "radius")}),
                })
            for e2 in r["extra"]:
                if (_proxy_dup(e2, b_only_pts) or _conv_dup(e2, tconv["consumed_b"])
                        or _arrow_dup(e2, arrows["consumed_b"])):
                    continue
                findings.append({
                    "check": "双版矢量差分", "level": "diff", "frame": ib,
                    "pos": (round(e2["x"] + fb["origin"][0], 1),
                            round(e2["y"] + fb["origin"][1], 1)),
                    "text": "仅框架%d有 %s @(%.0f,%.0f) %s" % (
                        ib, e2["type"], e2["x"], e2["y"],
                        {k: v for k, v in list(e2["geom"].items())[:2]}),
                    "detail": dict({"type": e2["type"]},
                                   **{k: v for k, v in (e2.get("geom") or {}).items()
                                      if k in ("measurement", "radius")}),
                })
            # 符号差分（朝向/构成/增删）
            sa_syms, sb_syms = [], []
            sd = {"findings": []}
            if sp:
                sa_syms, _ = sp.extract_symbols(fa["entities"], doc)
                sb_syms, _ = sp.extract_symbols(fb["entities"], doc)
                sd = sp.diff_symbols(sa_syms, sb_syms, fa["origin"], fb["origin"])
            for fd in sd["findings"]:
                # 同一个符号若已被"图内自洽"报出（同上一条问题的两个视角），
                # 不重复占一行（盲区 32：同一次改动不许拆成多条）。
                # 用实体 handle 判同一性：同一符号在两版的位置不同，按坐标去重会漏。
                if any(h and h in sym_flagged for h in (fd.get("handles") or ())):
                    continue
                findings.append({"check": "双版符号差分", "level": "diff",
                                 "frame": ib,
                                 "pos": _world(fd.get("pos"), fb["origin"]),
                                 "text": fd["text"],
                                 "detail": {"symbol": fd["symbol"],
                                            "kind": fd["kind"]}})
            for fd in arrows["findings"]:
                findings.append({"check": "剖切符号投影方向", "level": "diff",
                                 "frame": ib,
                                 "pos": _world(fd.get("pos"), fb["origin"]),
                                 "text": fd["text"],
                                 "detail": {"n_a": fd["n_a"], "n_b": fd["n_b"]}})

            for fd in tconv["findings"]:
                findings.append({"check": "画法语义（整圆/3/4 弧）", "level": "diff",
                                 "frame": ib,
                                 "pos": _world(fd.get("pos"), fb["origin"]),
                                 "text": fd["text"],
                                 "detail": {"sweep": fd["sweep"]}})

            # 代理对象内容差分（公差框/花键/倒角/基准）
            for fd in pd["findings"]:
                findings.append({"check": "代理内容差分", "level": "diff",
                                 "frame": ib,
                                 "pos": _world(fd.get("pos"), None),
                                 "text": fd["text"],
                                 "detail": {"kind": fd["kind"],
                                            "removed": fd.get("removed"),
                                            "added": fd.get("added")}})
            # 标题栏字段差异
            for d in tb.diff_attribs(fa["attribs"], fb["attribs"]):
                findings.append({
                    "check": "标题栏字段差异", "level": "diff", "frame": ib,
                    "text": "%s：%r → %r" % (d["field"], d["ok"], d["ng"]),
                    "detail": d,
                })

        parts.append({
            "drawing_no": ("(无代号)" if str(no).startswith("__frame")
                           else (no or "(无代号)")),
            "name": att.get("图样名称", ""),
            "material": att.get("产品名称或材料标记", ""),
            "n_versions": len(items),
            "frames": [i for i, _f in items],
            "findings": findings,
            "symbols": sym_stat,
            "proxies": prox_stat,
            "view_counts": view_counts,
            "dims": dim_cov,
            "diff": diff_info,
        })

    counts = {"total": 0}
    for lv in rc.LEVELS:
        counts[lv] = 0
    for p in parts:
        for f in p["findings"]:
            counts["total"] += 1
            if f.get("level") in counts:
                counts[f["level"]] += 1
    return {"n_frames": len(frames), "n_parts": len(parts),
            "parts": parts, "counts": counts}


# ---------------- 公开接口（2026-11-26 解耦） ----------------
# score_val / check_truth 真正需要的是"跑一次审查，拿到结构化结果"，
# 不是 CLI 的私有实现。之前它们直接调 `_collect`，等于把**私有名变成跨模块契约**：
# 哪天给 _collect 加个参数或改个名字，两个验收脚本一起断，而且断在很晚才发现。
#
# 现在固定两个公开入口：
#   collect(dxf_path)              → {"parts", "counts", ...}（不看文本、不留文件）
#   run(dxf_path, outdir, truth)   → 出完整报告（CLI 用）
collect = _collect

__all__ = ["collect", "run", "render_html", "render_text", "CHECKS", "RETIRED"]


def _spec_text(frame):
    out = []
    for e in frame["entities"]:
        if e.dxftype() == "MTEXT":
            try:
                t = (e.plain_text() or "").strip()
            except Exception:
                t = ""
            if t:
                out.append(t)
        elif e.dxftype() == "TEXT":
            t = (e.dxf.text or "").strip()
            if t:
                out.append(t)
    return " ".join(out)


# 代理内容差分只覆盖"符号类"对象；粗糙度/锥度由 symbol_probe 判方向，避免两套判据打架
PROXY_KINDS = ("gdt_frame", "datum", "chamfer", "spline")


def _view_line(vc):
    """"视图 4/4"（两个版本）或 "视图 4"（单版）。"""
    if not vc:
        return ""
    seq = [vc[k] for k in sorted(vc)]
    if len(seq) == 1:
        return "视图 %d" % len(seq[0])
    return "视图 " + "/".join(str(len(x)) for x in seq)


def _proxy_line(px):
    kinds = "、".join("%s %d" % (k, v) for k, v in sorted((px.get("by_kind") or {}).items())
                     if v)
    sk = "、".join("%s %d" % (k, v) for k, v in sorted((px.get("skipped") or {}).items()))
    return "代理对象：%d 个%s；未纳入：%s" % (px.get("n", 0),
                                       "（%s）" % kinds if kinds else "", sk or "无")


_STATUS_CN = {"detected": "✅ 已报出", "missed": "⚠ 未检出", "unreachable": "— 不可达"}


def _truth_rows(truth):
    """把真值文件规范成渲染用的行。

    真值文件是 `{"schema":..., "items":[...]}`，**不是** list；
    旧代码直接 `for t in truth` 会遍历出键名（str），一跑 --truth 就 AttributeError。
    （踩点：之前用 `>/dev/null` 跑，异常被吞掉，属盲区 4「只看能跑就算成功」。）
    """
    if not truth:
        return []
    items = truth.get("items") if isinstance(truth, dict) else truth
    rows = []
    for t in items or []:
        if not isinstance(t, dict):
            continue
        rows.append({
            "drawing": t.get("drawing", ""),
            "no": t.get("no", ""),
            "desc": t.get("desc", ""),
            "status": _STATUS_CN.get(t.get("status"), "—"),
            "evidence": t.get("evidence", ""),
        })
    return rows


def _sym_line(sy):
    """符号解码覆盖情况（写进报告：没报 ≠ 没问题）。"""
    kinds = "、".join("%s %d" % (k, v) for k, v in sorted((sy.get("by_kind") or {}).items()))
    sk = "、".join("%s %d" % (k, v) for k, v in sorted((sy.get("skipped") or {}).items()))
    txt = "符号解码：%d 个%s；未纳入：%s" % (
        sy.get("n", 0), "（%s）" % kinds if kinds else "",
        sk or "无")
    if not sy.get("judged"):
        txt += "；一致性判定：%s" % (sy.get("reason") or "未判定")
    return txt


def _esc(s):
    return html.escape(str(s if s is not None else ""))


def render_html(result, truth=None):
    c = result.get("counts") or {}
    n_find = c.get("total", sum(len(p["findings"]) for p in result["parts"]))
    n_high = c.get("high", 0)
    n_diff = c.get("diff", 0)
    n_mid = c.get("medium", 0)
    n_ver = sum(1 for p in result["parts"] if p["n_versions"] == 2)

    P = []
    P.append("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
             "<title>图纸审核报告</title><style>"
             "body{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;"
             "margin:0;padding:28px 32px;color:#1f2328;background:#f6f8fa;line-height:1.6}"
             "h1{font-size:22px;margin:0 0 4px}"
             "h2{font-size:16px;margin:26px 0 10px;padding-left:9px;"
             "border-left:4px solid #4a6fa5}"
             "h3{font-size:14px;margin:18px 0 8px;color:#30363d}"
             ".sub{color:#656d76;font-size:13px;margin-bottom:18px}"
             "table{border-collapse:collapse;width:100%;background:#fff;"
             "box-shadow:0 1px 3px rgba(0,0,0,.07);margin-bottom:14px}"
             "th,td{border:1px solid #d8dee4;padding:8px 10px;font-size:13px;"
             "vertical-align:top;text-align:left}"
             "th{background:#eef2f6;font-weight:600;color:#30363d}"
             "code{background:#eff1f3;padding:1px 5px;border-radius:3px;"
             "font-family:Consolas,monospace;font-size:12.5px}"
             ".cards{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0 6px}"
             ".card{background:#fff;border:1px solid #d8dee4;border-radius:6px;"
             "padding:12px 18px;min-width:120px}"
             ".card b{display:block;font-size:22px;color:#1f2328}"
             ".card span{font-size:12px;color:#656d76}"
             ".badge{display:inline-block;padding:1px 7px;border-radius:3px;"
             "color:#fff;font-size:11.5px;white-space:nowrap}"
             ".none{color:#57606a;font-size:13px;padding:6px 0}"
             ".fig{background:#fff;border:1px solid #d8dee4;border-radius:6px;"
             "padding:10px 12px 6px;margin:6px 0 16px;overflow:auto}"
             ".fig svg{max-width:100%;height:auto;display:block}"
             ".cap{font-size:12px;color:#656d76;margin-bottom:6px}"
             ".note{background:#fff8e6;border:1px solid #f0dca8;padding:12px 14px;"
             "border-radius:6px;font-size:13px;color:#7a5c00;margin:14px 0}"
             ".ok{background:#eefaf0;border:1px solid #b7e0c0;padding:12px 14px;"
             "border-radius:6px;font-size:13px;color:#1a7f37;margin:14px 0}"
             "footer{margin-top:30px;padding-top:14px;border-top:1px solid #d8dee4;"
             "color:#656d76;font-size:12px}"
             "</style></head><body>")

    P.append("<h1>图纸审核报告</h1>")
    P.append("<div class='sub'>自动审查结果 · 仅覆盖下表所列检查项 · "
             "确定性结论与提示性结论已分别标注</div>")

    P.append("<div class='cards'>"
             "<div class='card'><b>%d</b><span>图框</span></div>"
             "<div class='card'><b>%d</b><span>零件</span></div>"
             "<div class='card'><b>%d</b><span>双版可比</span></div>"
             "<div class='card'><b>%d</b><span>发现合计</span></div>"
             "<div class='card'><b>%d</b><span>确定</span></div>"
             "<div class='card'><b>%d</b><span>差异</span></div>"
             "<div class='card'><b>%d</b><span>需确认</span></div>"
             "</div>" % (result["n_frames"], result["n_parts"], n_ver,
                         n_find, n_high, n_diff, n_mid))

    # 逐零件
    P.append("<h2>逐零件发现</h2>")
    for p in result["parts"]:
        title = "%s %s" % (p["drawing_no"], p["name"] or "")
        vtxt = _view_line(p.get("view_counts"))
        P.append("<h3>%s ｜ %d 个版本 ｜ 材料 %s%s</h3>"
                 % (_esc(title.strip()), p["n_versions"], _esc(p["material"] or "—"),
                    " ｜ " + _esc(vtxt) if vtxt else ""))
        sy = p.get("symbols") or {}
        if sy:
            P.append("<div class='sub'>%s</div>" % _esc(_sym_line(sy)))
        px = p.get("proxies") or {}
        if px:
            P.append("<div class='sub'>%s</div>" % _esc(_proxy_line(px)))
        dm = p.get("dims") or {}
        if dm.get("total"):
            P.append("<div class='sub'>标注检查：%d/%d 个（不符 %d）</div>"
                     % (dm["total"] - dm.get("mismatch", 0), dm["total"],
                        dm.get("mismatch", 0)))
        if not p["findings"]:
            P.append("<div class='none'>未发现上述检查项范围内的问题"
                     "（不代表图纸完全正确，见下方能力边界）。</div>")
            continue
        P.append("<table><tr><th style='width:40px'>#</th><th style='width:88px'>等级</th>"
                 "<th style='width:150px'>检查项</th><th style='width:60px'>图框</th>"
                 "<th>发现</th></tr>")
        for f in p["findings"]:
            P.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%s</td></tr>"
                     % (_esc(f.get("_n") or "—"), _sev_badge(f["level"]),
                        _esc(f["check"]), f["frame"], _esc(f["text"])))
        P.append("</table>")
        if p.get("_svg"):
            P.append("<div class='fig'><div class='cap'>定位图（编号与上表 # 对应；"
                     "只标出落在本图框内且有坐标的结论）· 视图 %s</div>%s</div>"
                     % (_esc(_view_line(p.get("view_counts"))), p["_svg"]))

    # 能力边界（必写）
    P.append("<h2>能力边界（查了什么、查不了什么）</h2>")
    P.append("<div class='note'>下表是<b>本次审查的完整范围</b>。"
             "标记为“未实现/不可用”的项<b>不代表图纸没问题</b>，"
             "而是当前技术线无法判定，需人工或其它手段补充。</div>")
    P.append("<table><tr><th style='width:190px'>检查项</th>"
             "<th style='width:110px'>状态</th><th style='width:80px'>结论性质</th>"
             "<th>说明</th></tr>")
    for name, status, kind, desc in CHECKS:
        P.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                 % (_esc(name), _esc(status), _esc(kind), _esc(desc)))
    P.append("</table>")

    # 真值对照（可选）
    rows = _truth_rows(truth)
    if rows:
        n_done = sum(1 for r in rows if r["status"].startswith("✅"))
        P.append("<h2>真值对照（验收用）</h2>")
        P.append("<div class='sub'>共 %d 条人工标注纠错点，其中已报出 %d 条；"
                 "本表用于验收，不参与判定。</div>" % (len(rows), n_done))
        P.append("<table><tr><th style='width:70px'>图纸</th>"
                 "<th style='width:60px'>编号</th><th>纠错点</th>"
                 "<th style='width:96px'>状态</th><th>依据</th></tr>")
        for r in rows:
            P.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                     % (_esc(r["drawing"]), _esc(r["no"]), _esc(r["desc"]),
                        _esc(r["status"]), _esc(r["evidence"])))
        P.append("</table>")

    P.append("<footer>本报告由自动审查生成，"
             "结论分「确定」与「需确认」两级；确定性结论基于属性/数值相等性，"
             "提示性结论依赖语义假设。图框与标题栏块不参与矢量差分。</footer>")
    P.append("</body></html>")
    return "".join(P)


def render_text(result, truth=None):
    L = []
    n_find = sum(len(p["findings"]) for p in result["parts"])
    L.append("图纸审核报告 — 图框 %d / 零件 %d / 发现 %d"
             % (result["n_frames"], result["n_parts"], n_find))
    L.append("=" * 78)
    for p in result["parts"]:
        L.append("")
        vtxt = _view_line(p.get("view_counts"))
        L.append("【%s %s】%d 个版本  材料 %s%s"
                 % (p["drawing_no"], p["name"], p["n_versions"], p["material"] or "—",
                    "  " + vtxt if vtxt else ""))
        if p.get("symbols"):
            L.append("  " + _sym_line(p["symbols"]))
        if p.get("proxies"):
            L.append("  " + _proxy_line(p["proxies"]))
        dm = p.get("dims") or {}
        if dm.get("total"):
            L.append("  标注检查：%d/%d 个（不符 %d）"
                     % (dm["total"] - dm.get("mismatch", 0), dm["total"],
                        dm.get("mismatch", 0)))
        if not p["findings"]:
            L.append("  未发现所列检查项范围内的问题（不等于图纸完全正确）")
            continue
        for f in p["findings"]:
            tag = {"high": "确定", "diff": "差异",
                   "medium": "需确认", "info": "提示"}[f["level"]]
            L.append("  [%s][%s][框架%d] %s"
                     % (tag, f["check"], f["frame"], f["text"]))
    L.append("")
    L.append("-" * 78)
    L.append("能力边界：未实现/不可用的检查项不代表图纸无问题，需人工补充")
    for name, status, kind, desc in CHECKS:
        if status.startswith("❌") or status.startswith("⚠"):
            L.append("  · %s — %s" % (name, desc))
    if RETIRED:
        L.append("")
        L.append("-" * 78)
        L.append("已退役的检查 %d 项（方案 §8.5）：本次**没有执行**，报告里不出现≠图上没问题" % len(RETIRED))
        for r in RETIRED:
            L.append("  · %s" % r)
    rows = _truth_rows(truth)
    if rows:
        n_done = sum(1 for r in rows if r["status"].startswith("✅"))
        L.append("")
        L.append("-" * 78)
        L.append("真值对照：共 %d 条，已报出 %d 条" % (len(rows), n_done))
        for r in rows:
            L.append("  [%s] %s-%s %s" % (r["status"], r["drawing"], r["no"],
                                          r["desc"][:38]))
    return "\n".join(L)


def _attach_figures(dxf_path, result):
    """给每个零件挂一张定位图（SVG），并给有坐标的结论编号。

    编号只给"落在所绘制图框内、且有坐标"的结论；其余显示"—"。
    """
    import ezdxf
    doc = ezdxf.readfile(dxf_path)
    frames = xd.split_by_frames(doc.modelspace())
    for p in result.get("parts") or []:
        idx = max(p.get("frames") or [0])
        if not (1 <= idx <= len(frames)):
            continue
        f = frames[idx - 1]
        marks = []
        for fd in p.get("findings") or []:
            if fd.get("frame") == idx and fd.get("pos"):
                fd["_n"] = len(marks) + 1
                marks.append({"pos": fd["pos"], "n": fd["_n"],
                              "level": fd.get("level")})
        if marks:
            p["_svg"] = sr.render_frame(f["entities"], doc, f["box"], markers=marks)


def run(dxf_path, outdir=None, truth=None):
    result = _collect(dxf_path)
    name = os.path.splitext(os.path.basename(dxf_path))[0]
    outdir = outdir or os.path.join(ROOT, "out", "audit_%s" % name)
    os.makedirs(outdir, exist_ok=True)

    with io.open(os.path.join(outdir, "audit.json"), "w", encoding="utf-8") as f:
        json.dump({"source": dxf_path, "result": result, "checks": CHECKS},
                  f, ensure_ascii=False, indent=2)

    # 定位图只进 HTML：放在 audit.json 落盘之后挂载，
    # 否则 SVG（每张几十 KB）与展示用编号会被写进 JSON，下游平白多背一份。
    _attach_figures(dxf_path, result)
    html_text = render_html(result, truth)
    with io.open(os.path.join(outdir, "audit.html"), "w", encoding="utf-8") as f:
        f.write(html_text)
    txt = render_text(result, truth)
    with io.open(os.path.join(outdir, "audit.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    n_csv = ec.write_csv(result, os.path.join(outdir, "findings.csv"))

    # 交付前自检：内存对象 + 磁盘交付物各验一遍
    # （不通过就报错，不许"生成一份看起来正常的报告"）
    problems = rc.check_all(result, html_text) + rc.check_delivery(outdir)
    if problems:
        raise RuntimeError("报告自检未通过（%d 项）：\n  - %s"
                           % (len(problems), "\n  - ".join(problems[:10])))

    guards.assert_no_weights(outdir)
    return {"outdir": outdir, "result": result, "text": txt, "n_csv": n_csv}


def main():
    argv = sys.argv[1:]
    if not argv:
        print(__doc__)
        return 2
    dxf_path = argv[0]
    outdir = None
    if "--outdir" in argv:
        outdir = argv[argv.index("--outdir") + 1]
    truth = None
    if "--truth" in argv:
        tp = argv[argv.index("--truth") + 1]
        with io.open(tp, encoding="utf-8") as f:
            truth = json.load(f)
    r = run(dxf_path, outdir, truth)
    print(r["text"])
    print("\n[交付] %s" % r["outdir"])
    print("  audit.html / audit.json / audit.txt / findings.csv（%d 条）" % r.get("n_csv", 0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
