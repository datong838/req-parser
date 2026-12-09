# -*- coding: utf-8 -*-
"""DXF 矢量差分审核（图形类差异，补 OCR 做不到的 2/3）。

用法：
    python scripts/run_dxf_diff.py <dxf> --list
        列出所有图框（序号 / 纸型 / 实体数 / 技术要求摘要）

    python scripts/run_dxf_diff.py <dxf> --suggest
        给出"可能是同一零件两版"的候选配对（按技术要求文本相似度 + 实体数）

    python scripts/run_dxf_diff.py <dxf> --a 3 --b 8 [--outdir DIR]
        对比第 3 与第 8 个图框，产出 diff_dxf.json + 文本报告

    python scripts/run_dxf_diff.py <dxf> --auto [--outdir DIR]
        全自动：读标题栏 → 按图样代号配对 → 逐零件差分 + 材料工艺检查
        → auto_review.json + auto_report.txt

序号以 --list 输出为准（1-based）。

为什么需要 --suggest：一份 CAD 图纸集里可能含多个零件的多版，
哪两个框是"同一零件"不能靠猜（README 明确警告过正误变体未全部核准）。
本工具只给**候选**，最终由人确认——不替人做判定。
"""
import io
import json
import os
import sys
from difflib import SequenceMatcher

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf                     # noqa: E402

import dxf_diff as xd            # noqa: E402
import dim_text                  # noqa: E402
import selfcheck                 # noqa: E402
import guards                    # noqa: E402
import symbol_probe as sp        # noqa: E402
import proxy_content as pc       # noqa: E402
import thread_probe as tp        # noqa: E402
import tolerance_probe as tol    # noqa: E402
import section_probe as sec      # noqa: E402


def _spec_text(frame):
    """图框内的技术要求/说明文字（用于判断是否同一零件）。"""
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


def _fname(frame):
    """去掉图框编号前缀，便于显示。"""
    n = frame["name"].replace("ZwmFrameMain_", "").replace("^ _^ ", "").strip()
    return n


def list_frames(frames):
    print("序号  纸型  实体  图框名                          技术要求摘要")
    print("-" * 96)
    for i, f in enumerate(frames, 1):
        spec = _spec_text(f).replace("\n", " ")
        print("%3d   %-4s %4d   %-30s %s" % (
            i, f["paper"], len(f["entities"]), _fname(f)[:30], spec[:34]))
    print("\n共 %d 个图框。用 --a N --b M 对比同一零件的两版。" % len(frames))


def suggest_pairs(frames, min_sim=0.72):
    """按技术要求文本相似度 + 实体数接近度给出候选配对（只给候选，不判定）。"""
    specs = [_spec_text(f) for f in frames]
    cands = []
    for i in range(len(frames)):
        for j in range(i + 1, len(frames)):
            n1, n2 = len(frames[i]["entities"]), len(frames[j]["entities"])
            if not n1 or not n2:
                continue
            ratio = min(n1, n2) / float(max(n1, n2))
            if ratio < 0.85:
                continue                     # 实体数差太多，不像同一零件
            sim = SequenceMatcher(None, specs[i], specs[j]).ratio()
            if sim < min_sim:
                continue
            cands.append((sim, ratio, i + 1, j + 1, n1, n2))
    cands.sort(key=lambda t: (-t[0], -t[1]))
    print("候选配对（技术要求相似度 ≥ %.2f 且实体数差 < 15%%）：" % min_sim)
    if not cands:
        print("  （无候选。可能本文件只含单版，或技术要求文字缺失）")
        return []
    for sim, ratio, a, b, n1, n2 in cands:
        print("  框%-2d ↔ 框%-2d  技术要求相似 %.2f  实体 %d/%d（比 %.2f）  %s ↔ %s"
              % (a, b, sim, n1, n2, ratio,
                 _fname(frames[a - 1])[:16], _fname(frames[b - 1])[:16]))
    print("\n⚠ 这只是候选：同一零件的正误两版技术要求通常相同，")
    print("  但不同零件也可能技术要求相同。最终配对请人工确认。")
    return cands


def run(dxf_path, ia, ib, outdir=None):
    doc = ezdxf.readfile(dxf_path)
    ok_u, msg_u = guards.check_units(doc)
    if not ok_u:
        raise SystemExit("单位检查未通过：%s" % msg_u)
    frames = xd.split_by_frames(doc.modelspace())
    guards.require_frames(frames, doc)
    if not (1 <= ia <= len(frames) and 1 <= ib <= len(frames)):
        raise SystemExit("序号超范围：本文件共 %d 个图框" % len(frames))
    A, B = frames[ia - 1], frames[ib - 1]

    # 约定：A 作为"基准版"、B 作为"待审版"——但本工具**不判定谁是正确版**，
    # 只报告"两版之间的差异及其方向"，方向判定需人工结合真值。
    r = xd.diff_entities(A["entities"], B["entities"], A["origin"], B["origin"])
    groups = xd.summarize_moves(r["moved"])
    sa_syms, _ = sp.extract_symbols(A["entities"], doc)
    sb_syms, _ = sp.extract_symbols(B["entities"], doc)
    sym_diff = sp.diff_symbols(sa_syms, sb_syms, A["origin"], B["origin"])
    pa_recs, _ = pc.extract(A["entities"], doc)
    pb_recs, _ = pc.extract(B["entities"], doc)
    pr_diff = pc.diff_proxies(pa_recs, pb_recs, A["origin"], B["origin"],
                              kinds=PROXY_KINDS)
    tconv = tp.find_conversions(A["entities"], B["entities"], A["origin"], B["origin"], doc)
    arrows = sec.compare(A["entities"], B["entities"], A["origin"], B["origin"], doc)

    res = {
        "schema": "DrawingDiffDXF",
        "schema_version": "1.0",
        "dxf": dxf_path,
        "frame_a": {"index": ia, "name": A["name"], "paper": A["paper"],
                    "origin": list(A["origin"]), "n": len(A["entities"])},
        "frame_b": {"index": ib, "name": B["name"], "paper": B["paper"],
                    "origin": list(B["origin"]), "n": len(B["entities"])},
        "note": "A 为基准、B 为对比；差异方向不代表谁对谁错，需结合真值判断",
        "stats": r["stats"],
        "changed": r["changed"],
        "moved_groups": groups,
        "moved": r["moved"],
        "missing_in_b": r["missing"],
        "extra_in_b": r["extra"],
        "symbols": {"a": sp.summarize(sa_syms), "b": sp.summarize(sb_syms),
                    "pairs": sym_diff["pairs"], "findings": sym_diff["findings"]},
        "proxy_content": {"a": pc.summarize(pa_recs), "b": pc.summarize(pb_recs),
                          "pairs": pr_diff["pairs"], "findings": pr_diff["findings"]},
        "thread_conversions": tconv["findings"],
        "section_arrows": {"n_a": arrows["n_a"], "n_b": arrows["n_b"],
                           "findings": arrows["findings"]},
    }

    outdir = outdir or os.path.join(ROOT, "out", "dxfdiff_%d_%d" % (ia, ib))
    os.makedirs(outdir, exist_ok=True)
    with io.open(os.path.join(outdir, "diff_dxf.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)

    lines = []
    lines.append("基准 A：%s（%s，%d 图元）" % (_fname(A), A["paper"], len(A["entities"])))
    lines.append("对比 B：%s（%s，%d 图元）" % (_fname(B), B["paper"], len(B["entities"])))
    st = r["stats"]
    # 被"代理内容/整圆弧/箭头组"解释掉的图元，不再计入"仅某版有"的净条数，
    # 否则会出现"仅B有 7"但下面一条都不列的矛盾（盲区 13 的同族：统计与明细要对得上）。
    _dup_m = sum(1 for x in r["missing"]
                 if _is_proxy_dup(x, _proxy_only_pts(pr_diff["only_a"], A["origin"]))
                 or _is_conv_dup(x, tconv["consumed_a"])
                 or _is_arrow_dup(x, arrows["consumed_a"]))
    _dup_e = sum(1 for x in r["extra"]
                 if _is_proxy_dup(x, _proxy_only_pts(pr_diff["only_b"], B["origin"]))
                 or _is_conv_dup(x, tconv["consumed_b"])
                 or _is_arrow_dup(x, arrows["consumed_b"]))
    lines.append("严格配对 %d | 属性改动 %d | 整体移动 %d（%d 组）| 仅A有 %d | 仅B有 %d"
                 "%s"
                 % (st["matched"], st["changed"], st["moved"], len(groups),
                    st["missing"] - _dup_m, st["extra"] - _dup_e,
                    "（另有 %d 项已由上方分组解释）" % (_dup_m + _dup_e)
                    if (_dup_m + _dup_e) else ""))

    if r["changed"]:
        lines.append("\n【属性改动】（线型/线宽/图层/几何/文字）")
        for c in r["changed"]:
            detail = "; ".join("%s: %r → %r" % (f["field"], f["ok"], f["ng"])
                              for f in c["detail"])
            lines.append("  %-16s @(%.0f, %.0f)  %s" % (c["type"], c["x"], c["y"], detail))

    if groups:
        lines.append("\n【整体移动】（同一批图元统一位移，通常是视图/局部放大图挪位）")
        for g in groups:
            lines.append("  偏移 (%+.1f, %+.1f) mm：%d 个图元，区域 %s，类型 %s"
                         % (g["dx"], g["dy"], g["n"],
                            [round(v) for v in g["bbox"]], ",".join(g["types"])[:60]))

    if sym_diff["findings"]:
        lines.append("\n【符号朝向/构成】（代理实体解码：粗糙度/锥度）")
        for fd in sym_diff["findings"]:
            lines.append("  " + fd["text"])

    if arrows["findings"]:
        lines.append("\n【剖切符号】（投影方向箭头）")
        for fd in arrows["findings"]:
            lines.append("  " + fd["text"])

    if tconv["findings"]:
        lines.append("\n【画法语义】（整圆 ↔ 3/4 弧，螺纹牙底线画法）")
        for fd in tconv["findings"]:
            lines.append("  " + fd["text"])

    if pr_diff["findings"]:
        lines.append("\n【代理内容】（形位公差框/花键/倒角/基准 的文本内容）")
        for fd in pr_diff["findings"]:
            lines.append("  " + fd["text"])

    a_pts = _proxy_only_pts(pr_diff["only_a"], A["origin"])
    b_pts = _proxy_only_pts(pr_diff["only_b"], B["origin"])

    if r["missing"]:
        lines.append("\n【仅 A 有】（B 中缺失/被删）")
        for m in [x for x in r["missing"]
                  if not _is_proxy_dup(x, a_pts)
                  and not _is_conv_dup(x, tconv["consumed_a"])
                  and not _is_arrow_dup(x, arrows["consumed_a"])][:20]:
            g = {k: v for k, v in list(m["geom"].items())[:2]}
            lines.append("  %-16s @(%.0f, %.0f) 图层=%s %s"
                         % (m["type"], m["x"], m["y"], m["layer"], g))

    if r["extra"]:
        lines.append("\n【仅 B 有】（B 多出/新增）")
        for e in [x for x in r["extra"]
                  if not _is_proxy_dup(x, b_pts)
                  and not _is_conv_dup(x, tconv["consumed_b"])
                  and not _is_arrow_dup(x, arrows["consumed_b"])][:20]:
            g = {k: v for k, v in list(e["geom"].items())[:2]}
            lines.append("  %-16s @(%.0f, %.0f) 图层=%s %s"
                         % (e["type"], e["x"], e["y"], e["layer"], g))

    if not (r["changed"] or r["moved"] or r["missing"] or r["extra"]):
        lines.append("\n两版在可比属性上完全一致（图框/标题栏已跳过，需单独核对）。")

    lines.append("\n⚠ 本工具不判定谁对谁错；图框与标题栏未纳入比对。")
    report = "\n".join(lines)
    with io.open(os.path.join(outdir, "report.txt"), "w", encoding="utf-8") as f:
        f.write(report + "\n")
    return {"outdir": outdir, "result": res, "report": report}


PROXY_KINDS = ("gdt_frame", "datum", "chamfer", "spline")


def _proxy_only_pts(recs, origin):
    return {(round(r["center"][0] - origin[0], 1),
             round(r["center"][1] - origin[1], 1)) for r in recs}


def _is_arrow_dup(item, consumed):
    """剖切箭头组已解释 → 不再单列组内的 LINE/SOLID/MTEXT。"""
    return any(item.get("type") == t
               and abs(item["x"] - x) < 1.5 and abs(item["y"] - y) < 1.5
               for t, (x, y) in consumed)


def _is_conv_dup(item, consumed):
    """整圆↔3/4 弧的转换已解释 → 不再单列"仅A有 CIRCLE / 仅B有 ARC"。"""
    return any(item.get("type") == t
               and abs(item["x"] - x) < 1.5 and abs(item["y"] - y) < 1.5
               for t, (x, y) in consumed)


def _is_proxy_dup(item, pts):
    """dxf_diff 把代理报成"仅某版有"，但代理内容差分已解释它 → 不重复列。"""
    if item.get("type") != "ACAD_PROXY_ENTITY":
        return False
    return any(abs(item["x"] - x) < 1.5 and abs(item["y"] - y) < 1.5 for x, y in pts)


def _attach_title_blocks(frames, blocks):
    """把标题栏属性挂到对应图框上（按标题栏插入点落在图框矩形内判定）。"""
    for f in frames:
        x0, y0, x1, y1 = f["box"]
        f["attribs"] = {}
        for b in blocks:
            bx, by = b["insert"]
            if x0 - 10 <= bx <= x1 + 10 and y0 - 10 <= by <= y1 + 10:
                f["attribs"] = b["attribs"]
                break
    return frames


def _group_by_drawing_no(frames):
    """按标题栏「图样代号」分组（比文本相似度可靠，实测 9 帧代号齐全）。"""
    groups = {}
    for i, f in enumerate(frames, 1):
        no = f["attribs"].get("图样代号", "") or ""
        groups.setdefault(no, []).append((i, f))
    return groups


def run_auto(dxf_path, outdir=None):
    """全自动：读标题栏 → 按图样代号配对 → 逐零件差分 + 材料工艺检查。

    单版零件（只有一帧）只做材料-工艺自查；双版零件额外做矢量差分与属性差异。
    """
    import title_block as tb

    doc = ezdxf.readfile(dxf_path)
    ok_u, msg_u = guards.check_units(doc)
    if not ok_u:
        raise SystemExit("单位检查未通过：%s" % msg_u)
    msp = doc.modelspace()
    frames = xd.split_by_frames(msp)
    guards.require_frames(frames, doc)
    blocks = tb.read_title_blocks(msp)
    _attach_title_blocks(frames, blocks)
    groups = _group_by_drawing_no(frames)

    result = {"schema": "DxfAutoReview", "schema_version": "1.0", "dxf": dxf_path,
              "n_frames": len(frames), "n_title_blocks": len(blocks), "parts": []}
    lines = ["图框 %d 个 / 标题栏属性 %d 组" % (len(frames), len(blocks)), ""]

    for no in sorted(groups):
        items = groups[no]
        f0 = items[0][1]
        att = f0["attribs"]
        name = att.get("图样名称", "")
        mat = att.get("产品名称或材料标记", "")
        tech = _spec_text(f0)
        entry = {
            "drawing_no": no or "(无代号)",
            "name": name,
            "n_versions": len(items),
            "frames": [i for i, _f in items],
            "materials": [(_f["attribs"].get("产品名称或材料标记", "") or "")
                          for _i, _f in items],
            "material_process_issues": [],
            "attrib_diffs": [],
            "dxf_diff": None,
        }

        lines.append("=" * 74)
        lines.append("【%s %s】%d 个版本  材料 %s" % (
            no or "(无代号)", name or "(无名称)", len(items), entry["materials"]))

        # ---- 剖面线图案 × 材料（材质表达样式，单版也能自查）----
        # ⚠ 必须**逐帧**收集 pattern：用"零件级并集"去检查每一版，
        #    会让本来合规的那一版被另一版的图案牵连（实测 T05 两版都被误报）。
        entry["hatch_patterns"] = {}
        entry["hatch_material_issues"] = []
        for i, f in items:
            pats = set()
            for _e in f["entities"]:
                if _e.dxftype() == "HATCH":
                    pn = _e.dxf.get("pattern_name", None)
                    if pn:
                        pats.add(pn)
            entry["hatch_patterns"][str(i)] = sorted(pats)
            m = f["attribs"].get("产品名称或材料标记", "")
            for issue in tb.check_hatch_material(m, pats):
                issue = dict(issue)
                issue["frame_index"] = i
                entry["hatch_material_issues"].append(issue)
                lines.append("  ⚠ [框架%d] %s" % (i, issue["reason"]))

        # ---- 图内自洽性：剖面线方向统一（单版可查，T03-1 场景）----
        entry["hatch_inconsistent"] = []
        for i, f in items:
            c = selfcheck.check_hatch_consistency(f["entities"])
            if c:
                c = dict(c)
                c["frame_index"] = i
                entry["hatch_inconsistent"].append(c)
                lines.append("  ⚠ [框架%d] %s" % (i, c["reason"]))

        # ---- 符号朝向自洽（单版可查：同图同类符号应一致）----
        entry["symbol_issues"] = []
        entry["symbols"] = {}
        for i, f in items:
            syms, _sk = sp.extract_symbols(f["entities"], doc)
            entry["symbols"][str(i)] = sp.summarize(syms, _sk)
            c = sp.check_consistency(syms)
            for fd in c["findings"]:
                fd = dict(fd)
                fd["frame_index"] = i
                entry["symbol_issues"].append(fd)
                lines.append("  ⚠ [框架%d] %s" % (i, fd["text"]))
            if not c["judged"] and syms:
                lines.append("  ·  [框架%d] 符号方向未判定：%s" % (i, c["reason"]))

        # ---- 公差带大小写（单版可查：孔大写/轴小写）----
        entry["tolerance_case"] = []
        for i, f in items:
            dims = []
            for _e in f["entities"]:
                if _e.dxftype() != "DIMENSION":
                    continue
                _t = dim_text.plain(_e.dxf.get("text"), _e.get_measurement())
                if _t:
                    dims.append((_t, (_e.dxf.defpoint.x, _e.dxf.defpoint.y)))
            for fd in tol.check_case_consistency(tol.collect(dims)):
                fd = dict(fd)
                fd["frame_index"] = i
                entry["tolerance_case"].append(fd)
                lines.append("  ⚠ [框架%d] %s" % (i, fd["text"]))

        # ---- 标注值 vs 实测值（单版也能查：抽查全库 137 个 DIM，仅 2 处不符）----
        entry["dim_inconsistent"] = []
        for i, f in items:
            for c in dim_text.scan_dimensions(f["entities"]):
                c = dict(c)
                c["frame_index"] = i
                # 坐标转成相对图框原点
                if c.get("x") is not None:
                    c["x"] = round(c["x"] - f["origin"][0], 1)
                    c["y"] = round(c["y"] - f["origin"][1], 1)
                entry["dim_inconsistent"].append(c)
                lines.append("  ⚠ [框架%d] %s" % (i, c["reason"]))

        # ---- 材料-工艺一致性（每一版都查，单版也能自查）----
        seen = set()
        for i, f in items:
            m = f["attribs"].get("产品名称或材料标记", "")
            t = _spec_text(f)
            for issue in tb.check_material_process(m, t):
                key = (issue["process"], issue["material"])
                if key in seen:
                    continue
                seen.add(key)
                issue = dict(issue)
                issue["frame_index"] = i
                entry["material_process_issues"].append(issue)
                lines.append("  ⚠ [框架%d] %s" % (i, issue["reason"]))
        if not entry["material_process_issues"]:
            lines.append("  ·  材料-工艺：无矛盾（材料 %s，工艺词 %s）"
                         % (mat or "?", sorted(tb.extract_processes(tech))))

        # ---- 双版：属性差异 + 矢量差分 ----
        if len(items) == 2:
            (ia, fa), (ib, fb) = items
            d = tb.diff_attribs(fa["attribs"], fb["attribs"])
            if d:
                entry["attrib_diffs"] = d
                lines.append("  标题栏字段差异（框架%d → 框架%d）：" % (ia, ib))
                for x in d:
                    lines.append("    %-18s %r → %r" % (x["field"], x["ok"], x["ng"]))

            r = xd.diff_entities(fa["entities"], fb["entities"],
                                 fa["origin"], fb["origin"])
            gs = xd.summarize_moves(r["moved"])
            entry["dxf_diff"] = {
                "a": ia, "b": ib, "stats": r["stats"],
                "changed": r["changed"], "moved_groups": gs,
                "missing_in_b": r["missing"], "extra_in_b": r["extra"],
            }

            # 先算代理内容 / 画法语义：后面的"仅某版有"要用它们去重
            pa_recs, _ = pc.extract(fa["entities"], doc)
            pb_recs, _ = pc.extract(fb["entities"], doc)
            pr = pc.diff_proxies(pa_recs, pb_recs, fa["origin"], fb["origin"],
                                 kinds=PROXY_KINDS)
            entry["proxy_content"] = {"pairs": pr["pairs"], "findings": pr["findings"],
                                      "a": pc.summarize(pa_recs), "b": pc.summarize(pb_recs)}
            a_pts = _proxy_only_pts(pr["only_a"], fa["origin"])
            b_pts = _proxy_only_pts(pr["only_b"], fb["origin"])
            tconv = tp.find_conversions(fa["entities"], fb["entities"],
                                        fa["origin"], fb["origin"], doc)
            entry["thread_conversions"] = tconv["findings"]
            arrows = sec.compare(fa["entities"], fb["entities"],
                                 fa["origin"], fb["origin"], doc)
            entry["section_arrows"] = arrows

            st = r["stats"]
            lines.append("  矢量差分（框架%d → 框架%d）：严格配对 %d | 属性改动 %d | "
                         "整体移动 %d（%d 组）| 仅A有 %d | 仅B有 %d"
                         % (ia, ib, st["matched"], st["changed"], st["moved"],
                            len(gs), st["missing"], st["extra"]))
            for c in r["changed"][:10]:
                lines.append("    · %s @(%.0f,%.0f) %s" % (
                    c["type"], c["x"], c["y"],
                    "; ".join("%s: %r→%r" % (f["field"], f["ok"], f["ng"])
                              for f in c["detail"])))
            for g in gs:
                lines.append("    · 整体偏移 (%+.1f,%+.1f) %d 个图元 区域 %s"
                             % (g["dx"], g["dy"], g["n"], [round(v) for v in g["bbox"]]))
            if arrows["findings"]:
                lines.append("  剖切符号（投影方向箭头）：")
                for fd in arrows["findings"]:
                    lines.append("    · " + fd["text"])
            if tconv["findings"]:
                lines.append("  画法语义（整圆 ↔ 3/4 弧）：")
                for fd in tconv["findings"]:
                    lines.append("    · " + fd["text"])
            if pr["findings"]:
                lines.append("  代理内容（形位公差框/花键/倒角/基准）：")
                for fd in pr["findings"]:
                    lines.append("    · " + fd["text"])
            for m in [x for x in r["missing"]
                      if not _is_proxy_dup(x, a_pts)
                      and not _is_conv_dup(x, tconv["consumed_a"])
                      and not _is_arrow_dup(x, arrows["consumed_a"])][:6]:
                lines.append("    · 仅框架%d有 %s @(%.0f,%.0f) %s" % (
                    ia, m["type"], m["x"], m["y"],
                    {k: v for k, v in list(m["geom"].items())[:2]}))
            for e2 in [x for x in r["extra"]
                       if not _is_proxy_dup(x, b_pts)
                       and not _is_conv_dup(x, tconv["consumed_b"])
                       and not _is_arrow_dup(x, arrows["consumed_b"])][:6]:
                lines.append("    · 仅框架%d有 %s @(%.0f,%.0f) %s" % (
                    ib, e2["type"], e2["x"], e2["y"],
                    {k: v for k, v in list(e2["geom"].items())[:2]}))

            sa_syms, sa_sk = sp.extract_symbols(fa["entities"], doc)
            sb_syms, sb_sk = sp.extract_symbols(fb["entities"], doc)
            sd = sp.diff_symbols(sa_syms, sb_syms, fa["origin"], fb["origin"])
            entry["symbol_diff"] = {"pairs": sd["pairs"], "findings": sd["findings"],
                                    "a": sp.summarize(sa_syms, sa_sk),
                                    "b": sp.summarize(sb_syms, sb_sk)}
            # 已被"单版自洽"报过的同一符号不重复报（同一问题的两个视角）
            flagged = {x["handle"] for x in entry.get("symbol_issues") or []}
            sd_find = [f for f in sd["findings"]
                       if not (set(f.get("handles") or ()) & flagged)]
            entry["symbol_diff"]["findings"] = sd_find
            if sd_find:
                lines.append("  符号朝向/构成（框架%d → 框架%d，配对 %d 个）："
                             % (ia, ib, sd["pairs"]))
                for fd in sd_find:
                    lines.append("    · " + fd["text"])
        else:
            lines.append("  ·  单版零件：无法做差分（只有一版，可能是未核准的变体）")

        result["parts"].append(entry)

    # 汇总
    n_issue = sum(len(p["material_process_issues"]) for p in result["parts"])
    n_hatch = sum(len(p.get("hatch_material_issues") or []) for p in result["parts"])
    n_dim = sum(len(p.get("dim_inconsistent") or []) for p in result["parts"])
    n_hself = sum(len(p.get("hatch_inconsistent") or []) for p in result["parts"])
    n_pair = sum(1 for p in result["parts"] if p["n_versions"] == 2)
    n_sym = sum(len(p.get("symbol_issues") or []) for p in result["parts"])
    n_sym_diff = sum(len((p.get("symbol_diff") or {}).get("findings") or [])
                     for p in result["parts"])
    n_tol = sum(len(p.get("tolerance_case") or []) for p in result["parts"])
    lines.append("")
    lines.append("=" * 74)
    lines.append("汇总：%d 个零件（%d 个双版可比）| 标注与实测不符 %d 处 | "
                 "剖面方向不一致 %d 处 | 公差带大小写存疑 %d 处 | 符号朝向异常 %d 处（双版再 %d 处）| "
                 "材料-工艺冲突 %d 处 | 材质样式存疑 %d 处"
                 % (len(result["parts"]), n_pair, n_dim, n_hself, n_tol, n_sym, n_sym_diff,
                    n_issue, n_hatch))
    lines.append("⚠ 本工具只报「明确矛盾」与「两版差异」，不判定谁对谁错；"
                 "图框/标题栏块已排除在矢量差分之外。")
    report = "\n".join(lines)

    outdir = outdir or os.path.join(ROOT, "out", "dxf_auto")
    os.makedirs(outdir, exist_ok=True)
    with io.open(os.path.join(outdir, "auto_review.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with io.open(os.path.join(outdir, "auto_report.txt"), "w", encoding="utf-8") as f:
        f.write(report + "\n")
    guards.assert_no_weights(outdir)
    return {"outdir": outdir, "result": result, "report": report}


def main():
    argv = sys.argv[1:]
    if not argv:
        print(__doc__)
        return 2
    dxf_path = argv[0]
    if "--list" in argv:
        doc = ezdxf.readfile(dxf_path)
        list_frames(xd.split_by_frames(doc.modelspace()))
        return 0
    if "--auto" in argv:
        outdir = None
        if "--outdir" in argv:
            outdir = argv[argv.index("--outdir") + 1]
        r = run_auto(dxf_path, outdir)
        print(r["report"])
        print("\n[交付] %s\n  auto_review.json / auto_report.txt" % r["outdir"])
        return 0
    if "--suggest" in argv:
        doc = ezdxf.readfile(dxf_path)
        suggest_pairs(xd.split_by_frames(doc.modelspace()))
        return 0
    if "--a" in argv and "--b" in argv:
        ia = int(argv[argv.index("--a") + 1])
        ib = int(argv[argv.index("--b") + 1])
        outdir = None
        if "--outdir" in argv:
            outdir = argv[argv.index("--outdir") + 1]
        r = run(dxf_path, ia, ib, outdir)
        print(r["report"])
        print("\n[交付] %s" % r["outdir"])
        print("  diff_dxf.json / report.txt")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
