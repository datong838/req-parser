# -*- coding: utf-8 -*-
"""make_pack_latest86.py — 用「最新逻辑」的结果，重建 待人工_2026-12-14/ 资料包（2026-12-15）。

目录结构：
  待人工_2026-12-14/
    README.md
    01_已完成/     —— 已有明确结论（无需再看）
    02_有问题/     —— 仍需人工 / 有疑点

每条：00_位置.jpg / 01_裁剪.png / 02_放大.png / 03_上下文.png / 04_语义单元.png /
      05_harness600.png / 06_rot90.png(有旋转时) / 说明.md（**只放最新读数**，无历史 OCR）

数据源：out/exp_review86_harness.json（86 条全新一轮，2026-12-15）
"""
import glob
import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import make_review_pack as V1
import semantic_unit as SU
from make_review_pack_current import dirname
from page_overview import render_overview
from kb.semantic import describe
import read_checks as RC

DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
RES = os.path.join(ROOT, "out", "exp_review86_v2.json")
HARN = os.path.join(ROOT, "out", "harness86")
OUT = os.path.join(ROOT, "docs", "03-核查", "待人工_2026-12-14")

# 用户指出并给出真值的条目（2026-12-15）
USER_NOTES = {
    "I0150": "18 是倒三角里的序号（▽18）；实际是 上面 2 处 19.2±0.2、下面 2 处 5.7±0.2。"
             "`182` = 两家 VLM 同时看错（序号 18 与 2- 连读）→ 记疑点反馈上游，不能当已完成。",
}

# 图纸级语境（整体理解）：标题栏/BOM/NOTE 说明本图工艺 → 某条标注的工艺含义（不动读数）
_CTX_FP = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "drawing_context_86.json")
DRAWING_CTX = {}
if os.path.exists(_CTX_FP):
    try:
        for _n in (json.load(open(_CTX_FP, encoding="utf-8")).get("notes") or []):
            for _id in (_n.get("ids") or []):
                DRAWING_CTX.setdefault("%s_%s" % (_n.get("req"), _id), []).append(_n)
    except Exception:
        DRAWING_CTX = {}

# 表格/标题栏类非标注条目的表格原文（结构化）：KB describe 渲染为 Markdown 文字表格
# （2026-12-16 用户指出 I0236/I0070：表格信息丰富，汉字没法描述，把图片表格变成文字表格）
_TAB_FP = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "drawing_tables_86.json")
DRAWING_TABLES = {}
if os.path.exists(_TAB_FP):
    try:
        for _t in (json.load(open(_TAB_FP, encoding="utf-8")).get("tables") or []):
            DRAWING_TABLES[("%s_%s" % (_t.get("req"), _t.get("id")))] = _t
    except Exception:
        DRAWING_TABLES = {}


def _md_cell(s):
    return str(s or "").replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").strip()


def _ov_name(req, ctrn, page):
    """整页总览文件名：<需求短名>_p<页>.jpg（G68 按 L1/L2 区分）。"""
    return "%s_p%d.jpg" % (dirname(req, "", ctrn).rstrip("_"), int(page))


def render_table_md(tab):
    """结构化表 → Markdown 文字表格（列 + 行）。"""
    cols = tab.get("columns") or []
    out = ["| " + " | ".join(_md_cell(c) for c in cols) + " |",
           "|" + "|".join(["---"] * len(cols)) + "|"]
    for row in (tab.get("rows") or []):
        out.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
    return out


def append_table_kb(L, r, tab):
    """表格类非标注：KB 语义描述直接输出 Markdown 文字表格 + 来源/转写说明。"""
    nd = r.get("non_dim") or {}
    L.append("## KB 语义描述（describe，表格原文 → 文字表格）\n")
    if tab.get("title"):
        L.append("**%s**\n" % tab["title"])
    L.extend(render_table_md(tab))
    L.append("")
    ev = tab.get("evidence") or {}
    if tab.get("source") == "vector_dxf":
        v = ev.get("vector") or {}
        src = ("矢量 DXF 直读（`%s`，锚点 `%s`，%s 份副本；%s）"
               % (v.get("dxf") or "", v.get("anchor") or "",
                  v.get("copies"), v.get("text_entities") or ""))
    else:
        ch = ev.get("channels") or {}
        src = ("系统 VLM 双通道读数重建（逐格覆盖：%s）"
               % "、".join("%s %s" % (k, x) for k, x in ch.items() if x))
    L.append("- 表格来源：%s" % src)
    if tab.get("note"):
        L.append("- 转写说明：%s" % tab["note"])
    if nd:
        L.append("- （本条为非尺寸标注（表格/标题栏）：%s → 以上为图面表格原文"
                 "（未注公差表/工艺表），不单独计为本条尺寸；见上方核验）" % (nd.get("reason") or ""))
    else:
        L.append("- （本条为非尺寸标注（表格/标题栏）→ 以上为图面表格原文，"
                 "不单独计为本条尺寸；见上方核验）")


def classify(r):
    """返回 (组, 一句话结论) —— 最新逻辑（断言 + 互补 cross_confirm + 非标注）。"""
    f = r.get("final") or ""
    cc = r.get("cc") or {}
    if f == "DONE_非标注":
        nd = r.get("non_dim")
        if nd:
            _suf = ("；KB 已按表格原文转 Markdown 文字表格"
                    if "%s_%s" % (r["req"], r["id"]) in DRAWING_TABLES else "")
            return "01_已完成", "非尺寸标注（%s）：%s%s" % (nd.get("kind"), nd.get("reason"), _suf)
        if r.get("verdict") == "SEQ_INDEX":
            return "01_已完成", "判定为序号（非标注）→ 不交付"
        return "01_已完成", "OCR 噪声碎片 → 丢弃"
    if f == "DONE_形位框":
        fr = r.get("frame") or {}
        dat = "、".join("%s%s" % (l, {"M": "Ⓜ", "L": "Ⓛ"}.get(m, ""))
                       for l, m in (fr.get("datums") or []))
        return "01_已完成", "形位框确认：值 `%s`；基准 %s（%s 读到 `%s`）" % (
            fr.get("value"), dat, fr.get("src"), fr.get("raw"))
    if f == "DONE_互补确认":
        return "01_已完成", "双通道互补确认：`%s`（%s）" % (cc.get("token"), cc.get("why") or "")
    if f == "DONE_确证修正":
        ms = r.get("merges") or []
        note = (ms[0].get("note") if ms else "") or ""
        return "01_已完成", "确证（序号连读修正）：`%s` — %s" % (r.get("fixed_read") or r.get("best_read") or "", note)
    if f == "TODO_几何冲突":
        return "02_有问题", "图纸读数与 STP 数模不符（几何冲突，不是识别问题）"
    if f == "TODO_互斥":
        return "02_有问题", "互斥：%s" % (cc.get("why") or "")
    if f == "TODO_疑点":
        sus = [s for s in (r.get("suspects") or []) if s.get("status") == "UNRESOLVED"] or (r.get("suspects") or [])
        side = (sus[0].get("side_evidence") or []) if sus else []
        tail = ("；旁证：" + side[0]) if side else ""
        return "02_有问题", "疑点（先怀疑→确证不了）：%s%s" % (sus[0]["msg"] if sus else "", tail)
    return "02_有问题", "未确认（NEED_MORE）：%s" % (cc.get("why") or "")


def main():
    rows = json.load(open(RES, encoding="utf-8"))["rows"]
    v = json.load(open(os.path.join(ROOT, "docs", "04-国标知识库", "tables",
                                    "close_review_86.json"), encoding="utf-8"))
    vr = {(r["req"], r["id"], r["ctr"]): r for r in v["rows"]}

    # 备份旧包到 out/（不入库）
    bak = os.path.join(ROOT, "out", "_bak_待人工_2026-12-14_旧")
    if os.path.isdir(OUT) and not os.path.isdir(bak):
        shutil.copytree(OUT, bak)
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    # 契约索引
    ctr_map = {}
    for cp in glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json")):
        ctr_map[os.path.basename(os.path.dirname(cp))] = cp

    stat = {"01_已完成": [], "02_有问题": []}
    ov_groups = {}      # (req, ctr, page) → 整页总览数据（全量契约条目 + 本包复核条目）
    for r in rows:
        grp, line = classify(r)
        dn = dirname(r["req"], r["id"], r["ctr"])
        idir = os.path.join(OUT, grp, dn)
        os.makedirs(idir, exist_ok=True)

        cp = ctr_map.get(r["ctr"])
        d = json.load(open(cp, encoding="utf-8")) if cp else {}
        items = d.get("items") or []
        it = next((x for x in items if x.get("id") == r["id"]), None)
        _focus = None
        _box_note = None
        u = None
        _row_page = None
        _row_src = None
        if it and cp:
            ctr_dir = os.path.dirname(cp)
            reqd = os.path.basename(os.path.dirname(os.path.dirname(ctr_dir)))
            src = V1.find_source(reqd, ctr_dir)
            c0 = items[0].get("coord") or {}
            psize = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))
            b = it.get("bbox") or [0, 0, 0, 0]
            page = it.get("page") or 1
            units = SU.build_units(items)
            u = next((x for x in units if any(m.get("id") == r["id"] for m in x["members"])), None)
            ub = (u or {}).get("bbox") or b
            _mem = [m.get("id") for m in ((u or {}).get("members") or [])]
            _block_bbox, _block_ids = (V1.callout_block_bbox(r["id"], b, (u or {}).get("members") or [])
                                       if b != [0, 0, 0, 0] else (b, {r["id"]}))
            if _mem:
                _mtxt = " / ".join("%s `%s`" % (m.get("id"), (m.get("token") or "").replace("\n", " ")[:24])
                                   for m in (u.get("members") or []))
                _vzh = {"SEQ_INDEX": "序号·非尺寸", "NOISE": "OCR 噪声", "NEEDS_HUMAN": "待确认",
                        "CONFIRMED": "已确认", "GEOM_CONFLICT": "几何冲突"}.get(r.get("verdict"), r.get("verdict"))
                _fzh = {"DONE_非标注": "非标注（已完成）", "DONE_互补确认": "互补确认（已完成）",
                        "DONE_确证修正": "确证修正（已完成）", "DONE_形位框": "形位框（已完成）",
                        "TODO_未确认": "未确认", "TODO_几何冲突": "几何冲突", "TODO_疑点": "疑点",
                        "TODO_互斥": "互斥"}.get(r.get("final"), r.get("final"))
                _focus = ("- 本条关注：原记录 token `%s`（原判定 %s → 最新结论 %s）；语义单元 %d 条一起读：%s"
                          "（单元读数覆盖整块、含相邻标注，仅作语境）" % (
                              r.get("token"), _vzh, _fzh, len(_mem), _mtxt))
            nb = V1.neighbors(items, b, exclude_id=r["id"]) if src else []
            # 展示框：读数里出现的是「尺寸语义」，展示框也必须框住它（2026-12-16 H66A二排 I0209
            # 用户指出：原 bbox 是小孔轮廓，01 只截到孔、没截到 6.8±0.1 → 用「自身 token 是否文字
            # 标注 + 单元内有无文字」判断，不再只看墨迹占比；原 bbox 落空白仍按坐标偏移回退）
            _ndkind = ((r.get("non_dim") or {}).get("kind") or "")
            _blank_kind = (r.get("final") == "DONE_非标注"
                           and any(k in _ndkind for k in ("空白", "轮廓")))
            # 表格/标题栏类非标注：条目 bbox 往往只是表格中的一个单元格（如未注公差表的
            # `±0.0`/`±0.7`、耐候表的 `0.5`），展示必须圈整张表格 → 用语义单元框（snap 外扩）
            _table_kind = (r.get("final") == "DONE_非标注"
                           and any(k in _ndkind for k in ("表格", "标题栏"))
                           and len(_mem) >= 3)
            _crop = (V1.snap_crop_to_items(ub, items, _mem, pad=30)
                     if (src and b != [0, 0, 0, 0]) else ub)
            bd = b
            _box_note = None
            if src and b != [0, 0, 0, 0] and ub != b:
                if _table_kind:
                    bd = _crop
                    _box_note = ("- 框定位说明：本条为非尺寸标注（%s），原 bbox 只是表格中的一个单元格/文字"
                                 "（token `%s`）；00~03 展示框改为整张表格所在的语义单元"
                                 "（与 04/05 同区域，边界自动外扩含整表）" % (_ndkind, r.get("token")))
                else:
                    _ink = V1.bbox_ink_ratio(src, page, b, psize)
                    _bsrc = "、".join(it.get("sources") or []) or "单源"
                    _members = (u or {}).get("members") or []
                    if _ink < 0.004:
                        bd = ub
                        _box_note = ("- 框定位说明：原 bbox 落在空白（%s OCR 坐标偏移，框内无墨迹），"
                                     "00~03 展示框改用语义单元 bbox（与 04/05 同区域）；读数以语义单元为准"
                                     % _bsrc)
                    else:
                        _picked, _why = V1.display_bbox(it, ub, _members)
                        if _why == "unit":
                            bd = ub
                            _box_note = ("- 框定位说明：原 bbox 只落在轮廓/图形（token `%s` 非文字标注，框内无可读文字），"
                                         "00~03 展示框改用语义单元 bbox（与 04/05 同区域，含同单元尺寸语义）；"
                                         "读数来自语义单元上下文" % r.get("token"))
                    if (bd == b and not _blank_kind and r.get("final") != "DONE_非标注"
                            and _block_bbox != b):
                        # 同一标注块（尺寸行+形位框行+文字说明行）一起圈：2026-12-16 H66A三排 I0124
                        bd = _block_bbox
                        _box_note = ("- 框定位说明：原 bbox 只框了标注首行；同一标注块的相邻行"
                                     "（形位框/文字说明/同行第二尺寸）已并入 00~03 展示框与 00_位置红框")
                if bd != b:
                    nb = V1.neighbors(items, bd, exclude_id=r["id"]) if src else []
            if _box_note is None and _blank_kind and b != [0, 0, 0, 0]:
                # 真空白/单轮廓（单元里也没有别的标注）：展示框就是它本身，写明原因免得误解为截错
                _box_note = ("- 框定位说明：本条核验为空白/轮廓噪声（该处无可读文字，语义单元内也无标注），"
                             "展示框即该轮廓/空白本身")
            if src and bd != [0, 0, 0, 0]:
                V1.render_page_with_box(src, page, bd, os.path.join(idir, "00_位置.jpg"), psize)
                V1.render(src, page, bd, os.path.join(idir, "01_裁剪.png"), pad_px=90, dpi=300, page_size=psize)
                V1.render(src, page, bd, os.path.join(idir, "02_放大.png"), pad_px=10, dpi=900, page_size=psize)
                V1.render_semantic(src, page, bd, nb, os.path.join(idir, "03_上下文.png"),
                                   psize, pad=90, dpi=300, max_nb=4)
                # 04 与 harness 同口径：单元 bbox ± pad，并把被切到一半的邻项整个包进来
                V1.render(src, page, _crop, os.path.join(idir, "04_语义单元.png"),
                          pad_px=0, dpi=600, page_size=psize)
            if src and page:
                _row_page = page
                _row_src = src
                if bd and bd != [0, 0, 0, 0]:
                    _gk = (r["req"], r["ctr"], page)
                    _g = ov_groups.setdefault(_gk, {
                        "req": r["req"], "ctr": r["ctr"], "page": page,
                        "src": src, "psize": psize, "items": items, "reviewed": []})
                    _g["reviewed"].append({
                        "id": r["id"], "grp": grp, "dn": dn,
                        "final": r.get("final"), "bbox": bd, "line": line})
        hp = r.get("png") or ""
        if hp and os.path.exists(hp):
            shutil.copy2(hp, os.path.join(idir, "05_harness600.png"))
        if r.get("rot_read") and hp and hp.endswith(".png"):
            rp = hp[:-4] + "_rot.png"
            if not os.path.exists(rp):
                # 第一轮竖排的 rot 图按 <id>_rot.png 命名（exp_review86_harness.py）
                rp2 = os.path.join(HARN, r["id"] + "_rot.png")
                rp = rp2 if os.path.exists(rp2) else rp
            if os.path.exists(rp):
                shutil.copy2(rp, os.path.join(idir, "06_rot90.png"))

        L = []
        L.append("# %s · %s\n" % (r["req"], r["id"]))
        L.append("**分类**：`%s` — %s\n" % (grp, line))
        L.append("- 原记录 token：`%s` · status `%s` · %s" % (
            (it or {}).get("token"), (vr.get((r["req"], r["id"], r["ctr"])) or {}).get("status"), r["verdict"]))
        if _focus:
            L.append(_focus)
        if _box_note:
            L.append(_box_note)
        L.append("")
        L.append("## 最新读数（2026-12-15 新逻辑，600dpi 语义单元）\n")
        L.append("| 通道 | 读数 |")
        L.append("|---|---|")
        L.append("| qwen 描述式 + 全量知识卡(system) | `%s` |" % (r.get("qwen_read") or "").replace("\n", " ").replace("|", "\\|")[:400])
        L.append("| qwen 照抄式（约束触发） | `%s` |" % (r.get("copy_read") or "").replace("\n", " ").replace("|", "\\|")[:300])
        if r.get("rot_read"):
            L.append("| 旋 90° + 中性照读 | `%s` |" % r["rot_read"].replace("\n", " ").replace("|", "\\|")[:300])
        L.append("| hunyuan OCR 式 | `%s` |" % (r.get("hunyuan_read") or "").replace("\n", " ").replace("|", "\\|")[:300])
        L.append("")
        L.append("## 最新逻辑判定\n")
        L.append("- best 读数来源：`%s`" % (r.get("best_src") or ""))
        L.append("- 断言 check_reading（best）：%s" % ("无红" if not r.get("best_fails") else ", ".join(r["best_fails"])))
        cc = r.get("cc") or {}
        L.append("- 双通道互补 cross_confirm：**%s**%s" % (
            cc.get("status"), ("：" + (cc.get("why") or "")) if cc.get("why") else ""))
        if cc.get("token"):
            L.append("- 确认的 token：`%s`" % cc["token"])
        if cc.get("why"):
            L.append("- 互补判定依据：%s" % cc["why"])
        nd = r.get("non_dim")
        if nd:
            L.append("- 非标注核验（放大图/探针）：**%s** — %s" % (nd.get("kind"), nd.get("reason")))
        fr = r.get("frame")
        if fr:
            dat = "、".join("%s%s" % (l, {"M": "Ⓜ", "L": "Ⓛ"}.get(m, "")) for l, m in (fr.get("datums") or []))
            L.append("- 形位框确认（解析器）：值 %s；基准 %s；%s 读到 `%s`" % (
                fr.get("value"), dat, fr.get("src"), fr.get("raw")))
        if r.get("hunyuan_zoom"):
            L.append("- hunyuan 900dpi 放大复读（探针）：`%s`" % (r["hunyuan_zoom"].replace("\n", " ")[:160]))
        cons = r.get("constraints") or []
        L.append("- 约束校验：%s" % ("无" if not cons else "；".join("%s %s" % (x.get("rule"), x.get("msg")) for x in cons[:3])))
        sus = r.get("suspects") or []
        unresolved = [s for s in sus if s.get("status") == "UNRESOLVED"]
        merges = [s for s in sus if s.get("status") == "CONFIRMED_MERGE"]
        refuted = [s for s in sus if s.get("status") == "REFUTED_TABLE"]
        for s in unresolved:
            L.append("- **疑点（先怀疑→确证不了，不能当场已完成）**：%s %s"
                     % (s.get("rule"), s.get("msg")))
            for e in (s.get("side_evidence") or []):
                L.append("  - 旁证：%s" % e)
            un = USER_NOTES.get("%s_%s" % (r["req"], r["id"])) or USER_NOTES.get(r["id"])
            if un:
                L.append("- **用户指出（2026-12-15）**：%s" % un)
        for s in merges:
            L.append("- **确证（先怀疑→多方面比对→序号连读修正）**：%s" % (s.get("note") or ""))
            for e in (s.get("evidence") or []):
                L.append("  - 依据：%s" % e)
            if r.get("fixed_read"):
                L.append("  - 修正后读数：`%s`" % r["fixed_read"])
        for s in refuted:
            L.append("- **疑点已证伪（先怀疑→多方面比对）**：%s" % (s.get("note") or ""))
            for e in (s.get("evidence") or []):
                L.append("  - 依据：%s" % e)
        for dc in DRAWING_CTX.get("%s_%s" % (r["req"], r["id"]), []):
            L.append("- **图纸语境（整体理解 · %s）**：标题栏「%s」；BOM %s；%s → %s"
                     % (dc.get("source") or "用户指出", dc.get("title_block") or "",
                        dc.get("bom") or "", dc.get("note") or "", dc.get("meaning") or ""))
        L.append("")
        if unresolved:
            L.append("## KB 语义描述（describe）\n")
            L.append("（读数有未决疑点 → describe 不采信，见上方疑点）")
        elif refuted:
            _tabr = DRAWING_TABLES.get("%s_%s" % (r["req"], r["id"]))
            if _tabr:
                append_table_kb(L, r, _tabr)
            else:
                L.append("## KB 语义描述（describe）\n")
                L.append("（确证为未注公差表 → 非尺寸标注，describe 不采信）")
        elif r.get("final") == "DONE_非标注":
            # 序号/噪声不做尺寸/公差语义描述；non_dim 片段若已确认到同一标注 token（如 I0065
            # 确认 `3+2/0` 的下偏差 0），或同语义单元已确证出标注读数（如 I0056/I0060 的
            # `5-6.5+0.3`，两模型已读出），说明该标注的语义并注明「本条为非尺寸标注，不单独计尺寸」
            nd = r.get("non_dim") or {}
            _ndkind = nd.get("kind") or ""
            _cc_tok = (r.get("cc") or {}).get("token")
            _nd_fixed = r.get("fixed_read") or ""
            _nd_ref = _cc_tok or _nd_fixed
            _nd_desc = describe(_nd_ref) if (_nd_ref and nd) else None
            _tab = DRAWING_TABLES.get("%s_%s" % (r["req"], r["id"]))
            if _tab:
                # 2026-12-16 用户指出 I0236/I0070：表格信息丰富，汉字没法描述 → KB 语义直接
                # 渲染为 Markdown 文字表格（矢量 DXF TEXT 优先，否则系统双通道读数重建）
                append_table_kb(L, r, _tab)
            elif _nd_desc:
                _ref_lbl = ("所确认标注 token `%s`" % _cc_tok) if _cc_tok else (
                    "同单元确证标注 `%s`" % _nd_fixed)
                L.append("## KB 语义描述（describe，基于%s）\n" % _ref_lbl)
                L.append(_nd_desc)
                L.append("")
                L.append("（本条为非尺寸标注（%s）：%s → 只说明同一处标注/单元的语义，不单独计为本条尺寸；见上方核验）"
                         % (nd.get("kind") or "标注片段", nd.get("reason") or ""))
            else:
                # 2026-12-16 用户指出 H66A二排 I0209：VLM 两通道把同单元 `6.8±0.1*4.8±0.1`、
                # `⊕0.2Ⓜ A CⓂ`、`安装孔，标记为'd'，共6处` 读得清清楚楚，但本条（孔轮廓被读成 `0`）
                # cc 是 NEED_MORE、无 fixed_read → 旧逻辑只写「不做尺寸/公差语义描述」。
                # 现在：同单元清晰标注（成员 token 被逐字读数覆盖 + 读数里 ≥2 通道一致的公差尺寸）
                # 一律给 KB 语义并注明本条不单独计尺寸；表格/标题栏与 OCR 噪声不做（表值是公差表单元格，
                # 误当尺寸描述会张冠李戴）。
                _refs = []
                _nd_skip = (_ndkind in ("表格/标题栏", "文字/日期") or r.get("verdict") == "NOISE")
                if not _nd_skip:
                    _reads = [(k, r.get(k)) for k in ("copy_read", "hunyuan_read", "rot_read") if r.get(k)]
                    _members = [m for m in (((u or {}).get("members")) or []) if m.get("id") != r["id"]]
                    _refs = V1.unit_annotation_refs(_members, _reads)
                _dim_lines, _note_lines, _seen_desc = [], [], set()
                for _tok, _srcs in _refs:
                    _d = describe(_tok)
                    if _d:
                        if _d not in _seen_desc:
                            _seen_desc.add(_d)
                            _dim_lines.append("- `%s` → %s（%s 读到）" % (_tok, _d, "/".join(_srcs)))
                    elif re.search(r"[\u4e00-\u9fff]", _tok) and len(_srcs) >= 2:
                        _note_lines.append("- 文字说明（照抄，%s 一致）：`%s`" % ("/".join(_srcs), _tok))
                if _dim_lines or _note_lines:
                    L.append("## KB 语义描述（describe，基于同单元清晰标注）\n")
                    L.extend(_dim_lines)
                    L.extend(_note_lines)
                    L.append("")
                    L.append("（本条为非尺寸标注（%s）：%s → 只说明同一处标注/单元的语义，不单独计为本条尺寸；见上方核验）"
                             % (nd.get("kind") or ("序号" if r.get("verdict") == "SEQ_INDEX" else "OCR 噪声"),
                                nd.get("reason") or "放大图为序号"))
                else:
                    L.append("## KB 语义描述（describe）\n")
                    L.append("（非尺寸标注（%s）→ 不做尺寸/公差语义描述，见上方核验）"
                             % (nd.get("kind") or "序号/噪声"))
        elif r.get("frame"):
            # 形位框条目：同一标注块若含尺寸行/说明行，同样按逐字读数行给完整语义
            _fr_src = r.get("hunyuan_read") or r.get("rot_read") or r.get("copy_read") or r.get("best_read") or ""
            _blk_members = [m for m in ((u or {}).get("members") or [])
                            if m.get("id") in _block_ids]
            _blk_reads = [(k, r.get(k)) for k in ("copy_read", "hunyuan_read", "rot_read") if r.get(k)]
            _extra = V1.callout_block_lines(r["id"], _blk_members, _blk_reads, r.get("token") or "")
            if _extra["frames"] or _extra["notes"]:
                L.append("## KB 语义描述（describe，基于形位框读数，含同一标注块其余行）\n")
                for ent in _extra["dims"]:
                    L.append("- `%s` → %s（%s 读到）" % (ent["line"], ent["desc"], "/".join(ent["srcs"])))
                for ent in _extra["frames"]:
                    L.append("- 形位框 `%s` → %s（%s 读到）" % (ent["line"], ent["desc"], "/".join(ent["srcs"])))
                for shown, srcs in _extra["notes"]:
                    L.append("- 文字说明：`%s`（%s 读到）" % (shown, "/".join(srcs)))
            else:
                desc = describe(_fr_src)
                L.append("## KB 语义描述（describe，基于形位框读数）\n")
                L.append(desc if desc else "（无）")
        elif r.get("final") == "TODO_未确认":
            # 未确认：照抄读数可能粘连序号 → 只描述「已确认 token」（若有）或明确不采信逐字读数
            _cc_tok = (r.get("cc") or {}).get("token")
            if _cc_tok:
                desc = describe(_cc_tok)
                L.append("## KB 语义描述（describe，基于已确认 token）\n")
                L.append(desc if desc else "（无）")
            else:
                L.append("## KB 语义描述（describe）\n")
                L.append("（未确认且无确认 token → describe 不采信；照抄/描述式读数仅作参照，见上方判定）")
        else:
            # 已完成/确证修正：优先已确认 token → 修正读数 → 逐字读数
            _cc_tok = (r.get("cc") or {}).get("token")
            _src_for = (_cc_tok or r.get("fixed_read") or r.get("copy_read")
                        or r.get("rot_read") or r.get("best_read") or "")
            desc = describe(_src_for)
            _desc_src = ("已确认 token" if _cc_tok else
                         ("确证修正读数" if r.get("fixed_read") else "best 读数"))
            # 同一标注块其余行（形位框/文字说明/同行第二尺寸）：2026-12-16 H66A三排 I0124
            # 用户指出「只说了一部分」→ 标注块有形位框/说明行时，按系统逐字读数行给完整语义
            _blk_members = [m for m in ((u or {}).get("members") or [])
                            if m.get("id") in _block_ids]
            _blk_reads = [(k, r.get(k)) for k in ("copy_read", "hunyuan_read", "rot_read") if r.get(k)]
            _extra = V1.callout_block_lines(r["id"], _blk_members, _blk_reads, _src_for)
            if _extra["frames"] or _extra["notes"]:
                L.append("## KB 语义描述（describe，基于 %s，含同一标注块其余行）\n" % _desc_src)
                for ent in _extra["dims"]:
                    L.append("- `%s` → %s（%s 读到）" % (ent["line"], ent["desc"], "/".join(ent["srcs"])))
                if not _extra["dims"]:
                    L.append("- `%s` → %s" % (_src_for, desc if desc else "（无）"))
                for ent in _extra["frames"]:
                    L.append("- 形位框 `%s` → %s（%s 读到）" % (ent["line"], ent["desc"], "/".join(ent["srcs"])))
                for shown, srcs in _extra["notes"]:
                    L.append("- 文字说明：`%s`（%s 读到）" % (shown, "/".join(srcs)))
            else:
                L.append("## KB 语义描述（describe，基于 %s）\n" % _desc_src)
                L.append(desc if desc else "（无）")
        L.append("")
        L.append("## 看图\n")
        L.append("| 文件 | 看什么 |")
        L.append("|---|---|")
        for fn, what in (("00_位置.jpg", "整页 + 红框"), ("01_裁剪.png", "本条 pad 90px"),
                         ("02_放大.png", "3× 笔画"), ("03_上下文.png", "本条 ∪ 邻居"),
                         ("04_语义单元.png", "语义单元联合特写 600dpi（边界自动外扩，不切邻标）"),
                         ("05_harness600.png", "本轮 harness 读的 600dpi 单元图"),
                         ("06_rot90.png", "竖排 → 旋 90° 后的图（有则存在）")):
            L.append("| `%s` | %s |" % (fn, what))
        if _row_src and _row_page:
            _ovfn = _ov_name(r["req"], r["ctr"], _row_page)
            L.append("")
            L.append("- **整页总览**（本页全部解析细节 + 本包条目编号）：[`00_总览/%s`](../../00_总览/%s)"
                     % (_ovfn, _ovfn))
        L.append("")
        open(os.path.join(idir, "说明.md"), "w", encoding="utf-8").write("\n".join(L))
        stat[grp].append((r, dn, line))

    # ---- 整页总览（2026-12-16 用户要求：把解析细节都标到整体图上）----
    # 每页一张：绿粗框+ID=01_已完成，红粗框+ID=02_有问题，灰细框=同页契约其余已解析条目
    ovdir = os.path.join(OUT, "00_总览")
    os.makedirs(ovdir, exist_ok=True)
    ov_rows = []
    for gk in sorted(ov_groups, key=lambda k: _ov_name(k[0], k[1], k[2])):
        g = ov_groups[gk]
        fn = _ov_name(g["req"], g["ctr"], g["page"])
        ok = render_overview(g["src"], g["page"], g["items"], g["reviewed"],
                             os.path.join(ovdir, fn), page_size=g["psize"], dpi=170)
        _done = sum(1 for x in g["reviewed"] if x["grp"] == "01_已完成")
        _todo = len(g["reviewed"]) - _done
        _rids = {x["id"] for x in g["reviewed"]}
        _other = sum(1 for it in g["items"]
                     if (it.get("page") or 1) == g["page"] and it.get("id") not in _rids
                     and it.get("bbox") and list(it.get("bbox")) != [0, 0, 0, 0])
        ov_rows.append({"fn": fn, "ok": bool(ok), "g": g, "done": _done, "todo": _todo,
                        "other": _other})

    OM = ["# 整页总览（把解析细节全部标到整页图上）\n",
          "> 每页一张整页总览图：**绿色粗框 + ID** = 本资料包 `01_已完成` 逐条复核条目；"
          "**红色粗框 + ID** = `02_有问题` 条目；**灰色细框（无字）** = 同页契约里其余已解析条目"
          "（全量对照，不标 ID 防遮挡）。\n",
          "> 粗框口径与本包 `00~04` 展示框一致（含语义单元/整表/标注块回退）；"
          "灰框为契约原始 bbox。顶部留白条为图例与计数，不压图面。\n",
          "| 总览图 | 需求 | 图号 | 页 | 本包条目 | 已完成 | 有问题 | 同页其余解析条目 |",
          "|---|---|---|---|---|---|---|---|"]
    for o in ov_rows:
        g = o["g"]
        OM.append("| [%s](%s) | %s | %s | %d | %d | %d | %d | %d |" % (
            o["fn"], o["fn"], _md_cell(g["req"]), _md_cell(g["ctr"]), g["page"],
            o["done"] + o["todo"], o["done"], o["todo"], o["other"]))
    OM.append("")
    OM.append("## 逐页明细\n")
    for o in ov_rows:
        g = o["g"]
        OM.append("### %s · 第 %d 页（%s）\n" % (g["req"], g["page"], g["ctr"]))
        OM.append("![%s](%s)\n" % (o["fn"], o["fn"]))
        _d = [x for x in g["reviewed"] if x["grp"] == "01_已完成"]
        _t = [x for x in g["reviewed"] if x["grp"] != "01_已完成"]
        OM.append("- 已完成（%d）：%s" % (len(_d), "、".join(
            "[%s](../01_已完成/%s/)" % (x["id"], x["dn"]) for x in _d) or "无"))
        OM.append("- 有问题（%d）：%s" % (len(_t), "、".join(
            "[%s](../02_有问题/%s/)" % (x["id"], x["dn"]) for x in _t) or "无"))
        OM.append("- 同页其余解析条目（契约全量对照）：%d 条（灰细框）" % o["other"])
        OM.append("")
    open(os.path.join(ovdir, "总览说明.md"), "w", encoding="utf-8").write("\n".join(OM))

    # README（计数从数据取，不手写）
    from collections import Counter

    def _part(g):
        c = Counter(x[0].get("final") for x in stat[g])
        return " + ".join("`%s` %d" % (k, v) for k, v in c.most_common())
    R = ["# 待人工 2026-12-14 · 最新结论（2026-12-16 最新逻辑重建）\n",
         "> 只保留**最新逻辑**的结果：600dpi 语义单元 + qwen 描述式 + 全量知识卡 system + 照抄式(约束触发) + 旋 90° 中性 + hunyuan OCR + 断言 + 双通道互补 cross_confirm + 约束校验 + **先怀疑→多方面比对→确证**（跨通道分离 / 图形符号内数字 / 同图旁证 / 未注公差表）。**不含历史 OCR/旧读数**。\n",
         "> 判定：`01_已完成`（%d）= %s；`02_有问题`（%d）= %s。\n" % (
             len(stat["01_已完成"]), _part("01_已完成"),
             len(stat["02_有问题"]), _part("02_有问题")),
         "> 疑点只留确证不了的（反馈上游 L5）；已确证的序号连读按修正后读数重判，已证伪（未注公差表）按正常逻辑重判。\n",
         "> **整页总览（全量标注）**：每页一张 `00_总览/<需求>_p<页>.jpg` —— **绿粗框+ID=已完成、红粗框+ID=有问题、灰细框=同页契约其余已解析条目（全量对照）**；索引与逐页明细见 [`00_总览/总览说明.md`](00_总览/总览说明.md)。\n",
         "> 互补确认带 **token 一致性门**（候选与契约 token 须同一标注，防张冠李戴）；偏差写法已归一（LaTeX 上标 / `+/-` / 斜杠 / 单侧上偏差 / **下偏差 0 就是 0：`3+2/0`、`3+2 0` → `3+2/0`，不写 `-0`**）。\n",
         "> **自检 S5（序号粘连）**：qwen 照抄与 hunyuan 给不同答案（`1650.6±0.4` vs `1 650.6±0.4`）→ 强制怀疑 1650.6 = 序号 1 + 650.6，须另一通道分开读 + 描述式数字/图形符号/token 独立旁证才确证修正；确证不了记疑点。\n",
         "> `DONE_非标注` = 序号/倒三角内编号/表格标题栏/空白轮廓噪声/标注片段（逐条放大图探针核验，表 `non_dimension_86.json`）；`DONE_形位框` = 形位框值+基准与 token 一致。\n",
         "> **图纸语境（整体理解）**：标题栏/BOM/NOTE 说明本图工艺（如 G68 贴布），逐条标在 `说明.md`；来源表 `drawing_context_86.json`（用户人眼核对），不改读数。\n",
         "> **语义单元裁剪框自动外扩**（2026-12-16）：600dpi 单元图 = 单元 bbox ±30px，若切到非成员邻标的 bbox（只进一半）就外扩到把邻标整个包进来（闭包，上限 1200×650px；大块表格/文本不扩）。"
         "3 G68_L2 的 `192.5±0.3` / `15.7±0.3` 曾被切半，被读成 `92.5±0.5` / `2.5±0.3` / `15±0.5`；修复后整块读成 `16 192.5±0.3 / 17 96.2±0.5 / 18 15.7±0.3`。"
         "每条的「本条关注」行列出原记录 token 与单元成员（哪条是本条、哪些是相邻语境）。\n",
         "> **展示框空白/轮廓回退 + KB 片段描述**（2026-12-16）：契约 bbox 若落在空白或只有箭头/轮廓碎片（如 `G68_L2 I0056` 落在倒三角 24 上方空白、`I0060` 落在尺寸线箭头），00~03 展示图改用语义单元 bbox 并在说明标注；`M50_I0248` 等单元单条的真空白保留原图。非标注片段同单元已确证出标注读数时，KB describe 描述该标注语义（`I0056/I0060` → `5-6.5+0.3` → 「5 处，6.5，上偏差 +0.3」，并注明本条不单独计尺寸）；同时修复 `describe` 正则把「处数前缀+单边公差」`5-6.5+0.3` 拆成 `5-6.5` + `0.3` 导致 describe 为空的问题。\n",
         "> **展示框按「读数在看的语义」选**（2026-12-16，`H66A二排 I0209` 用户指出：条目 bbox 是小孔轮廓，01 只截到孔、没截到读到的 `6.8±0.1*4.8±0.1`）：判定不看墨迹占比（孔轮廓会把自身小框填满），改看**条目自身 token 像不像文字标注 + 同语义单元里有没有可读标注**——不是文字标注（孔/箭头/轮廓被读成 `0`/`1`/`5`）且单元内有标注 → 00~03 改用语义单元 bbox 并写「框定位说明」；单元内也无标注的真轮廓/空白保留原图并注明「展示框即该轮廓本身」。审计轮 1.6 强制校验。\n",
         "> **表格/标题栏类非标注圈整张表格**（2026-12-16，`H66A二排 I0236` / `H66A三排 I0070` 用户指出：bbox 只圈了表格里的一个单元格，像 `±0.0` / `11`）：条目 bbox 只是表格/表头中的某个单元格，00~03 展示框改为整张表格所在的语义单元（snap 边界外扩含整表，与 04/05 同区域），说明写「框定位说明：整张表格」；审计轮 1.6 校验。\n",
         "> **同一标注块整块圈出 + 完整语义**（2026-12-16，`H66A三排 I0124` 用户指出：红框只圈尺寸行 `8.2±0.1x6.2±0.1`，下方同一标注的形位框 `⊕0.2Ⓜ CⓂ A` 与文字说明 `安装孔，标记为'e'，共7处` 漏在框外，KB 也只描述了 `8.2±0.1` 一部分）：`callout_block_bbox` 把同语义单元里 x 对齐、y 紧邻的成员行（形位框/文字说明/同行第二尺寸）并入 00~03 展示框与 00_位置红框；`callout_block_lines` 按系统逐字读数的整行描述同一标注块（尺寸行 + 形位框行 + 说明行），KB 段列出完整语义；审计校验标注块条目必须含「含同一标注块其余行」并回验各行来源通道。\n",
         "> **非标注条目的 KB 语义补全**（2026-12-16，`H66A二排 I0209` 用户指出：VLM 已读清 `6.8±0.1*4.8±0.1` / `⊕0.2Ⓜ A CⓂ`，describe 却写「不做尺寸/公差语义描述」）：`DONE_非标注` 若无已确认 token/修正读数，改从**同语义单元**取「模型读数覆盖的清晰标注」给出 KB 语义 —— 成员 token 须在逐字通道出现且数值/`±`/`∅` 形态对得上（防 `796.2` 误配 `96.2`、`8.2+0.2` 误配 `8.2±0.2`），读数里抽出的公差尺寸须 ≥2 通道一致（防单通道幻觉）；文字说明须 ≥2 通道一致。表格/标题栏与 OCR 噪声不做（表值不是尺寸）。仍注明「本条非尺寸标注，不单独计尺寸」。\n",
         "> **表格类非标注的 KB 语义改为 Markdown 文字表格**（2026-12-16，`H66A二排 I0236` / `H66A三排 I0070` 用户指出：表格信息太丰富，汉字没法描述，把图片表格变成文字表格）：结构表存 `drawing_tables_86.json`（6 张：未注公差表 ×2 / 基准页码表 / Plastic 公差表 / 表2 耐候性要求 / Table 6 Test Cycle），`说明.md` 的 describe 直接渲染列头 + 行；**矢量优先**——`src/vector_table.py` 从内部加工图 DXF 按锚点 `STANDARD TOLERANCE LIMITS` 直读 TEXT 实体 + 网格（H67A I0188 / H66A二排 I0236，17/18 格逐字一致，末档 DXF 只写 `600~` 按图面补全 `>600~1200`）；**客户 PDF 是单层位图、源 DWG 文字已转曲线（无 TEXT）** 的（I0070/G68 I0159/M50 I0284/761 I0430）按系统 hunyuan OCR 表 + qwen 照抄读数交叉重建并逐格记覆盖度，M50 的 CASS 全称按图面校正并注明通道误读。审计校验表格逐行逐格一致、矢量源可复现。\n"]
    R.append("\n## 整页总览（%d 页，全部解析条目已标到整页图）\n" % len(ov_rows))
    R.append("详细图例、逐页条目链接与整页大图见 [`00_总览/总览说明.md`](00_总览/总览说明.md)。\n")
    R.append("| 总览图 | 需求 | 页 | 本包条目（已完成/有问题） | 同页其余解析条目 |")
    R.append("|---|---|---|---|---|")
    for o in ov_rows:
        g = o["g"]
        R.append("| [%s](00_总览/%s) | %s | %d | %d（%d/%d） | %d |" % (
            o["fn"], o["fn"], _md_cell(g["req"]), g["page"],
            o["done"] + o["todo"], o["done"], o["todo"], o["other"]))
    for g in ("01_已完成", "02_有问题"):
        R.append("\n## %s（%d 条）\n" % (g, len(stat[g])))
        R.append("| ID | 需求 | 目录 | 结论 |")
        R.append("|---|---|---|---|")
        for r, dn, line in stat[g]:
            R.append("| `%s` | %s | [%s/](%s/%s/) | %s |" % (r["id"], r["req"][:8], dn, g, dn, line))
    open(os.path.join(OUT, "README.md"), "w", encoding="utf-8").write("\n".join(R))

    print("已完成:", len(stat["01_已完成"]), "有问题:", len(stat["02_有问题"]),
          "合计:", len(stat["01_已完成"]) + len(stat["02_有问题"]))


if __name__ == "__main__":
    main()
