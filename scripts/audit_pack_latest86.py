# -*- coding: utf-8 -*-
"""audit_pack_latest86.py — 资料包多轮审核（2026-12-15）。

轮 1：结构（43+43=86，目录唯一，说明/图齐全）
轮 2：无张冠李戴（目录 ↔ req·id ↔ 契约 token ↔ 05 图 md5 ↔ 读数吻合）
轮 3：判定自洽（DONE 组 == DONE_*，TODO 组 == TODO_*；互补确认 token 在 best 里）
轮 1.7：整页总览（00_总览：每页绿/红粗框+ID + 灰细框全量对照；每条链接可达）
轮 4：断言/约束统计（不阻断，只为报告）
"""
import glob
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

from make_review_pack_current import dirname
import make_review_pack as V1
import read_checks as RC
import semantic_rules as SR

BASE = os.path.join(ROOT, "docs", "03-核查", "待人工_2026-12-14")
V2 = os.path.join(ROOT, "out", "exp_review86_v2.json")
_TABLES = {}
try:
    for _t in (json.load(open(os.path.join(ROOT, "docs", "04-国标知识库", "tables",
                                           "drawing_tables_86.json"), encoding="utf-8")).get("tables") or []):
        _TABLES["%s_%s" % (_t.get("req"), _t.get("id"))] = _t
except Exception:
    _TABLES = {}


def main():
    d = json.load(open(V2, encoding="utf-8"))
    rows = d["rows"]
    errs = []

    # ---------- 轮 1：结构 ----------
    g1 = os.listdir(os.path.join(BASE, "01_已完成"))
    g2 = os.listdir(os.path.join(BASE, "02_有问题"))
    if len(g1) + len(g2) != 86:
        errs.append("结构: 计数 %d+%d != 86" % (len(g1), len(g2)))
    if set(g1) & set(g2):
        errs.append("结构: 两组有重名")
    if len(set(g1) | set(g2)) != 86:
        errs.append("结构: 目录名不唯一")
    for dn in g1 + g2:
        for f in ("说明.md", "00_位置.jpg", "01_裁剪.png", "02_放大.png", "03_上下文.png",
                  "04_语义单元.png", "05_harness600.png"):
            if not os.path.exists(os.path.join(BASE, "01_已完成" if dn in g1 else "02_有问题", dn, f)):
                errs.append("结构: 缺文件 %s/%s" % (dn, f))

    # ---------- 轮 1.7：整页总览（2026-12-16 用户要求：解析细节都标到整体图上）----------
    try:
        ovdir = os.path.join(BASE, "00_总览")
        ovmd = os.path.join(ovdir, "总览说明.md")
        if not os.path.isdir(ovdir) or not os.path.exists(ovmd):
            errs.append("总览: 缺 00_总览/ 或 总览说明.md")
        else:
            osm = open(ovmd, encoding="utf-8").read()
            if not all(k in osm for k in ("绿色粗框", "红色粗框", "灰色细框")):
                errs.append("总览: 图例不完整（须写绿/红粗框+ID 与灰细框口径）")
            jpgs = sorted(glob.glob(os.path.join(ovdir, "*.jpg")))
            if not jpgs:
                errs.append("总览: 无整页总览图")
            for jp in jpgs:
                if os.path.getsize(jp) < 20000:
                    errs.append("总览: 总览图过小疑似空图 %s (%d bytes)"
                                % (os.path.basename(jp), os.path.getsize(jp)))
                if os.path.basename(jp) not in osm:
                    errs.append("总览: 总览说明未引用 %s" % os.path.basename(jp))
            for dn in g1 + g2:
                grp = "01_已完成" if dn in g1 else "02_有问题"
                md = open(os.path.join(BASE, grp, dn, "说明.md"), encoding="utf-8").read()
                m = re.search(r"00_总览/([^)`\s]+\.jpg)", md)
                if not m:
                    errs.append("总览: %s/说明.md 缺整页总览链接" % dn)
                    continue
                ovf = m.group(1)
                if not os.path.exists(os.path.join(ovdir, ovf)):
                    errs.append("总览: %s 链接的总览图不存在 %s" % (dn, ovf))
                if "../%s/%s/" % (grp, dn) not in osm:
                    errs.append("总览: 总览说明未列出条目 %s" % dn)
    except Exception as _e:
        errs.append("总览: 检查失败 %s" % _e)

    # ---------- 轮 1.5：01_裁剪 不得落到空白（2026-12-16 G68_L2 I0056 用户指出） ----------
    # 例外：非标注表核验为「空白/轮廓噪声」的条目本来就没字（如 M50_I0248）
    try:
        from PIL import Image
        _byd0 = {dirname(r["req"], r["id"], r["ctr"]): r for r in rows}
        for dn in g1 + g2:
            _r0 = _byd0.get(dn) or {}
            _grp0 = "01_已完成" if dn in g1 else "02_有问题"
            _p01 = os.path.join(BASE, _grp0, dn, "01_裁剪.png")
            if not os.path.exists(_p01):
                continue
            _im = Image.open(_p01).convert("L")
            _hist = _im.histogram()
            _ink = sum(_hist[:200]) / float(max(1, _im.size[0] * _im.size[1]))
            _kind0 = (_r0.get("non_dim") or {}).get("kind") or ""
            _legit0 = _r0.get("final") == "DONE_非标注" and any(k in _kind0 for k in ("空白", "轮廓"))
            if _ink < 0.015 and not _legit0:
                errs.append("裁剪: 01_裁剪近乎空白（%s，关注框可能偏移）墨迹 %.4f" % (dn, _ink))
    except Exception as _e:
        errs.append("裁剪: 扫描失败 %s" % _e)

    # ---------- 轮 1.6：展示框必须框住读到的尺寸语义（2026-12-16 H66A二排 I0209 用户指出） ----------
    # 条目自身 token 不像文字标注（孔/箭头/轮廓被读成 0/1/5）、同语义单元里有可读标注
    # → 00~03 必须用语义单元框，并在说明写「框定位说明」
    try:
        import make_review_pack as V1
        import semantic_unit as SU
        _DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
        _cmap = {}
        for _cp in glob.glob(os.path.join(_DEMAND, "*", "解析", "*", "contract.json")):
            _cmap[os.path.basename(os.path.dirname(_cp))] = _cp
        _byd1 = {dirname(r["req"], r["id"], r["ctr"]): r for r in rows}
        _ccache = {}
        for dn in g1 + g2:
            _r1 = _byd1.get(dn) or {}
            _cp1 = _cmap.get(_r1.get("ctr"))
            if not _cp1 or not _r1:
                continue
            if _cp1 not in _ccache:
                _ccache[_cp1] = json.load(open(_cp1, encoding="utf-8")).get("items") or []
            _items1 = _ccache[_cp1]
            _it1 = next((x for x in _items1 if x.get("id") == _r1["id"]), None)
            if not _it1:
                continue
            _u1 = next((x for x in SU.build_units(_items1)
                        if any(m.get("id") == _r1["id"] for m in x["members"])), None)
            _ub1 = (_u1 or {}).get("bbox") or _it1.get("bbox")
            _picked, _why1 = V1.display_bbox(_it1, _ub1, (_u1 or {}).get("members") or [])
            if _why1 == "unit":
                _s1 = open(os.path.join(BASE, "01_已完成" if dn in g1 else "02_有问题", dn, "说明.md"),
                           encoding="utf-8").read()
                if "框定位说明" not in _s1:
                    errs.append("裁剪: 展示框停在图形/轮廓、未框住同单元尺寸语义 %s" % dn)
            # 表格/标题栏类非标注（2026-12-16 用户指出 I0236/I0070）：条目 bbox 只是表格中的
            # 一个单元格，00~03 必须改圈整张表格（语义单元 snap 框）并在说明写「整张表格」
            _kind1 = (_r1.get("non_dim") or {}).get("kind") or ""
            if (_r1.get("final") == "DONE_非标注"
                    and any(k in _kind1 for k in ("表格", "标题栏"))
                    and len((_u1 or {}).get("members") or []) >= 3 and _ub1 != _it1.get("bbox")):
                _s1b = open(os.path.join(BASE, "01_已完成" if dn in g1 else "02_有问题", dn, "说明.md"),
                            encoding="utf-8").read()
                if "整张表格" not in _s1b:
                    errs.append("裁剪: 表格/标题栏条目未圈整张表格（展示框仍是单元格）%s" % dn)
            # 2026-12-16 用户指出 H66A三排 I0124：同一标注块（尺寸行 + 形位框行 + 文字说明行）
            # 必须整块圈出并描述完整语义；describe 逐行回验来源通道真实包含该行
            if _r1.get("final") != "DONE_非标注" and _it1.get("bbox"):
                _bb1, _bids1 = V1.callout_block_bbox(_r1["id"], _it1["bbox"],
                                                     (_u1 or {}).get("members") or [])
                _bms1 = [m for m in ((_u1 or {}).get("members") or [])
                         if m.get("id") in _bids1 and m.get("id") != _r1["id"]]
                _has_fn = any(V1._is_frame_token(m.get("token"))
                              or re.search(r"[\u4e00-\u9fff]", str(m.get("token") or ""))
                              for m in _bms1)
                if _has_fn and _bb1 != _it1.get("bbox"):
                    _s1c = open(os.path.join(BASE, "01_已完成" if dn in g1 else "02_有问题",
                                             dn, "说明.md"), encoding="utf-8").read()
                    if "含同一标注块其余行" not in _s1c or "框定位说明" not in _s1c:
                        errs.append("描述: 同一标注块含形位框/说明行但未整块圈出并给完整语义 %s" % dn)
    except Exception as _e:
        errs.append("裁剪: 展示框检查失败 %s" % _e)

    # ---------- 轮 2：无张冠李戴 ----------
    bydn = {}
    for r in rows:
        dn = dirname(r["req"], r["id"], r["ctr"])
        bydn[dn] = r
    for dn in g1 + g2:
        r = bydn.get(dn)
        if not r:
            errs.append("张冠: 目录 %s 无对应行" % dn); continue
        grp = "01_已完成" if dn in g1 else "02_有问题"
        p = os.path.join(BASE, grp, dn)
        s = open(os.path.join(p, "说明.md"), encoding="utf-8").read()
        if ("# %s · %s" % (r["req"], r["id"])) not in s:
            errs.append("张冠: 说明.md 标题不符 %s" % dn)
        # 05 图 md5 对 harness86 的那张
        h1 = hashlib.md5(open(os.path.join(p, "05_harness600.png"), "rb").read()).hexdigest()
        h2 = hashlib.md5(open(r["png"], "rb").read()).hexdigest()
        if h1 != h2:
            errs.append("张冠: 05 图 md5 不符 %s" % dn)
        # 06 图只在有 rot_read 时存在
        has_rot = os.path.exists(os.path.join(p, "06_rot90.png"))
        if bool(r.get("rot_read")) != has_rot:
            errs.append("结构: 06_rot90 与 rot_read 不一致 %s" % dn)

    # ---------- 轮 3：判定自洽 ----------
    for r in rows:
        dn = dirname(r["req"], r["id"], r["ctr"])
        grp = "01_已完成" if dn in g1 else "02_有问题"
        f = r.get("final") or ""
        if grp == "01_已完成" and not f.startswith("DONE"):
            errs.append("判定: %s 在已完成但 final=%s" % (dn, f))
        if grp == "02_有问题" and not f.startswith("TODO"):
            errs.append("判定: %s 在有问题但 final=%s" % (dn, f))
        cc = r.get("cc") or {}
        if cc.get("status") == "CONFIRMED" and cc.get("token"):
            import re as _re
            # qwen 侧（描述式/照抄式/旋90 多次问同一 VLM）任一读数里有 → 认可
            _q = " ".join(x for x in (r.get("qwen_read") or "", r.get("copy_read") or "",
                                       r.get("rot_read") or "", r.get("best_read") or "") if x)
            _in = cc["token"] in _q
            if not _in:
                # 描述式读数会把 5.8 和 0.2 拆开写 → 退一步：数字集合覆盖
                _n = _re.findall(r"\d+(?:\.\d+)?", cc["token"])
                _in = all(x in _q for x in _n)
            if not _in:
                errs.append("判定: 确认 token 不在 qwen 侧读数里 %s (%s)" % (dn, cc["token"]))
            # 张冠李戴闸：候选必须与契约 token 同一标注
            sys.path.insert(0, os.path.join(ROOT, "src"))
            import semantic_rules as _SR
            if not _SR.token_consistent(r.get("token"), cc["token"]):
                errs.append("张冠: 互补确认 token 与契约 token 不一致 %s (%s vs %s)"
                            % (dn, r.get("token"), cc["token"]))
        _nd_kind = (r.get("non_dim") or {}).get("kind") or ""
        # 新类别自洽
        if f == "DONE_非标注" and not (r.get("non_dim") or r.get("verdict") in ("SEQ_INDEX", "NOISE")):
            errs.append("判定: DONE_非标注 但既非 SEQ/NOISE 也无 non_dim 核验 %s" % dn)
        if f == "DONE_非标注" and r.get("non_dim") and not (r["non_dim"].get("reason")):
            errs.append("判定: non_dim 核验缺理由 %s" % dn)
        if f == "DONE_形位框" and not r.get("frame"):
            errs.append("判定: DONE_形位框 但无 frame %s" % dn)
        if f == "TODO_未确认" and (r.get("non_dim") or r.get("frame")):
            errs.append("判定: TODO_未确认 但已有核验依据（应为已完成）%s" % dn)
        # 已完成 的 best 断言必须无红
        if grp == "01_已完成" and r.get("best_fails"):
            errs.append("判定: 已完成但 best 断言红 %s %s" % (dn, r["best_fails"]))
        # 确证自洽：DONE_确证修正 必须有 CONFIRMED_MERGE；TODO_疑点 必须还有未决疑点
        if f == "DONE_确证修正" and not (r.get("merges") or []):
            errs.append("判定: DONE_确证修正 但无 CONFIRMED_MERGE 疑点 %s" % dn)
        if f == "DONE_确证修正" and not (r.get("fixed_read") or ""):
            errs.append("判定: DONE_确证修正 但无 fixed_read %s" % dn)
        if f == "DONE_非标注" and r.get("fixed_read") and not _nd_kind:
            errs.append("判定: DONE_非标注 但已有确证修正读数（应判 DONE_确证修正，否则 describe 与读数矛盾）%s"
                        % dn)
        # 序号条目（SEQ_INDEX）允许带 CONFIRMED_MERGE：如 I0221 token `22`，hunyuan 把 `221.2±0.1` 粘连、
        # 照抄读到 `22 1.2±0.1` → 确证的是「序号+值分开」，条目本身仍是非标注（不是把尺寸修正后交付）
        # 有非标注核验表依据的条目同理（G68_L2 I0056 `24`=倒三角序号；I0060 `1`=尺寸线箭头轮廓；
        # 二者与 I0059 同一语义单元，CONFIRMED_MERGE/fixed_read 是单元级证据，不是条目自身尺寸）
        if f == "DONE_非标注" and (r.get("merges") or []) and r.get("verdict") != "SEQ_INDEX" and not _nd_kind:
            errs.append("判定: DONE_非标注 但有 CONFIRMED_MERGE 疑点 %s" % dn)
        if f == "DONE_非标注" and _nd_kind == "符号内编号":
            for s in (r.get("suspects") or []):
                if s.get("status") == "CONFIRMED_MERGE":
                    if (s.get("fix") or {}).get("seq") != r.get("token"):
                        errs.append("判定: 符号内编号 连读分离的 seq 与 token 不一致 %s (%s vs %s)"
                                    % (dn, (s.get("fix") or {}).get("seq"), r.get("token")))
        if f == "TODO_疑点" and not (r.get("unresolved") or []):
            errs.append("判定: TODO_疑点 但无 UNRESOLVED 疑点 %s" % dn)
        for s in (r.get("suspects") or []):
            if s.get("status") not in ("CONFIRMED_MERGE", "REFUTED_TABLE", "UNRESOLVED"):
                errs.append("判定: 疑点 status 非法 %s %s" % (dn, s.get("status")))
            if s.get("status") == "CONFIRMED_MERGE":
                fx = s.get("fix") or {}
                if not fx.get("from") or not fx.get("to"):
                    errs.append("判定: CONFIRMED_MERGE 缺 fix %s" % dn)
        # ---------- 轮 3.5：describe 与判定不得矛盾（2026-12-15 I0059 用户指出） ----------
        # ① 非标注条目：说明.md 的 describe 段必须「不做尺寸/公差语义描述」（不得给出公差区间）
        # ② 已确认 token 的条目：describe 段不得出现「与确认 token 数字无关」的名义值（如照抄粘连的 1650.6）
        _md = os.path.join(ROOT, "docs", "03-核查", "待人工_2026-12-14", grp, dn, "说明.md")
        if os.path.exists(_md):
            _txt = open(_md, encoding="utf-8").read()
            import re as _re2
            _m = _re2.search(r"## KB 语义描述[^\n]*\n+(.*?)(?=\n## |\Z)", _txt, _re2.S)
            _desc = (_m.group(1) or "").strip() if _m else ""
            if f == "DONE_非标注" and _desc and not any(
                    k in _desc for k in ("不做尺寸/公差语义描述", "describe 不采信", "本条为非尺寸标注")):
                errs.append("判定: DONE_非标注 但 describe 给了尺寸语义 %s :: %s" % (dn, _desc[:40]))
            # 2026-12-16：非标注条目也允许「基于同单元清晰标注」给 KB 语义（如 H66A二排 I0209：
            # 孔轮廓 token `0` + 同单元两通道读清的 6.8±0.1 / 4.8±0.1 / ⊕0.2 A C）
            _new_style = ("基于同单元清晰标注" in _txt) and ("本条为非尺寸标注" in _desc)
            _blk_tokens = []
            if "含同一标注块其余行" in _txt:
                _chans2 = {"copy_read": r.get("copy_read") or "",
                           "hunyuan_read": r.get("hunyuan_read") or "",
                           "rot_read": r.get("rot_read") or ""}
                for _ln in _desc.splitlines():
                    _ln = _ln.strip()
                    if not _ln.startswith("- "):
                        continue
                    _m2 = re.match(r"- `([^`]+)` → .*（([a-z_/]+) 读到）$", _ln) \
                        or re.match(r"- 形位框 `([^`]+)` → .*（([a-z_/]+) 读到）$", _ln) \
                        or re.match(r"- 文字说明：`([^`]+)`（([a-z_/]+) 读到）$", _ln)
                    if not _m2:
                        errs.append("判定: 标注块 describe 行格式异常 %s :: %s" % (dn, _ln[:50]))
                        continue
                    _toks = _m2.group(1)
                    _blk_tokens.append(_toks)
                    for _s in _m2.group(2).split("/"):
                        if _s not in _chans2 or not _chans2[_s]:
                            errs.append("判定: 标注块 describe 引用非法通道 %s %s" % (dn, _s))
                            continue
                        if "文字说明" in _ln:
                            if V1._plain_text(_toks) not in V1._plain_text(_chans2[_s]):
                                errs.append("判定: 标注块说明 `%s` 不在 %s 读数里 %s" % (_toks, _s, dn))
                        else:
                            if V1.annot_match_key(_toks) not in V1.annot_match_key(_chans2[_s]):
                                errs.append("判定: 标注块 describe 的 `%s` 不在 %s 读数里 %s"
                                            % (_toks, _s, dn))
            # 2026-12-16 用户指出表格类非标注（I0236/I0070）：表格用 Markdown 文字表格表达
            _table_style = ("KB 语义描述（describe，表格原文" in _txt
                            and "以上为图面表格原文" in _desc)
            if f == "DONE_非标注" and "本条为非尺寸标注" in _desc and not (
                    (cc.get("status") == "CONFIRMED" and cc.get("token")) or r.get("fixed_read")
                    or _new_style or _table_style):
                errs.append("判定: DONE_非标注 的 describe 说明了尺寸语义但无已确认 token/确证读数/同单元清晰标注 %s" % dn)
            # 表格类条目：有结构化表就必须渲染 Markdown 表且逐行逐格一致 + 写明来源
            _tabj = _TABLES.get("%s_%s" % (r["req"], r["id"]))
            if _tabj and f == "DONE_非标注":
                if not _table_style:
                    errs.append("判定: 表格类非标注未按 Markdown 文字表格表达 %s" % dn)
                else:
                    _cols = _tabj.get("columns") or []
                    _esc = lambda x: str(x or "").replace("|", "\\|").replace("\n", " ").strip()
                    _want = ["| " + " | ".join(_esc(c) for c in _cols) + " |",
                             "|" + "|".join(["---"] * len(_cols)) + "|"]
                    for _rw in (_tabj.get("rows") or []):
                        _want.append("| " + " | ".join(_esc(c) for c in _rw) + " |")
                    for _ln in _want:
                        if _ln not in _desc:
                            errs.append("判定: 表格 describe 缺少/不符行 %s :: %s" % (dn, _ln[:60]))
                    if "表格来源：" not in _desc:
                        errs.append("判定: 表格 describe 未写「表格来源」 %s" % dn)
                    if _tabj.get("source") == "vector_dxf":
                        # 矢量来源必须能复现解析（TEXT 逐格一致；仅允许末档 `~` 上界补全）
                        try:
                            import glob as _g
                            from vector_table import tolerance_limit_table as _vtt
                            _dx = _tabj.get("evidence", {}).get("vector", {}).get("dxf") or ""
                            _cands = [q for q in _g.glob(os.path.join(ROOT, "tmp", "_res_dxf", "*.dxf"))
                                      if os.path.basename(q) == _dx]
                            if not _cands:
                                errs.append("判定: 矢量表格源 DXF 缺失 %s (%s)" % (dn, _dx))
                            else:
                                _vt = _vtt(_cands[0])
                                if not _vt or len(_vt["rows"]) != len(_tabj["rows"]):
                                    errs.append("判定: 矢量表格解析不一致 %s" % dn)
                                else:
                                    for _vr, _er in zip(_vt["rows"], _tabj["rows"]):
                                        for _vc, _ec in zip(_vr, _er):
                                            if _vc == _ec:
                                                continue
                                            if _ec.startswith(_vc) and _vc.endswith("~") and _ec[len(_vc):].isdigit():
                                                continue
                                            errs.append("判定: 矢量表格值与 DXF 不符 %s %r/%r" % (dn, _vc, _ec))
                        except Exception as _e:
                            errs.append("判定: 矢量表格复验失败 %s %s" % (dn, _e))
                    else:
                        if "逐格覆盖" not in _desc:
                            errs.append("判定: 读数重建表格未记逐格覆盖度 %s" % dn)
            if f == "DONE_非标注" and "本条为非尺寸标注" in _desc and not ((r.get("non_dim") or {}) or _new_style):
                errs.append("判定: 序号/噪声 不应生成尺寸语义 describe %s" % dn)
            if _new_style:
                _ndk2 = (r.get("non_dim") or {}).get("kind") or ""
                if _ndk2 in ("表格/标题栏", "文字/日期") or r.get("verdict") == "NOISE":
                    errs.append("判定: 表格/标题栏/噪声 不应生成同单元标注 describe %s" % dn)
                _chans = {"copy_read": r.get("copy_read") or "",
                          "hunyuan_read": r.get("hunyuan_read") or "",
                          "rot_read": r.get("rot_read") or ""}
                for _ln in _desc.splitlines():
                    _ln = _ln.strip()
                    if not _ln.startswith("- "):
                        continue
                    _m2 = _re2.match(r"- `([^`]+)` → .*（([a-z_/]+) 读到）", _ln)
                    _m3 = _re2.match(r"- 文字说明（照抄，([a-z_/]+) 一致）：`([^`]+)`", _ln)
                    if not _m2 and not _m3:
                        errs.append("判定: 同单元 describe 行格式异常 %s :: %s" % (dn, _ln[:50]))
                        continue
                    _toks = _m2.group(1) if _m2 else _m3.group(2)
                    _srcs = (_m2.group(2) if _m2 else _m3.group(1)).split("/")
                    for _s in _srcs:
                        if _s not in _chans or not _chans[_s]:
                            errs.append("判定: 同单元 describe 引用非法通道 %s %s" % (dn, _s))
                            continue
                        _kt = V1.annot_match_key(_toks)
                        _kr = V1.annot_match_key(_chans[_s])
                        if not _kt or _kt not in _kr:
                            errs.append("判定: 同单元 describe 的 `%s` 不在 %s 读数里 %s" % (_toks, _s, dn))
            # 非标注片段所在单元已有确证标注（如 G68_L2 I0056/I0060 的 `5-6.5+0.3` 两模型已读出）
            # → describe 必须描述该标注语义，不能只写「不做尺寸描述」（2026-12-16 用户指出）
            if f == "DONE_非标注" and (r.get("non_dim") or {}).get("kind") and r.get("fixed_read"):
                from kb.semantic import describe as _kbdesc
                if _kbdesc(r["fixed_read"]) and "不做尺寸/公差语义描述" in _desc:
                    errs.append("判定: 非标注片段同单元已确证标注 `%s` 但 describe 未描述 %s"
                                % (r["fixed_read"], dn))
            if (cc.get("status") == "CONFIRMED" and cc.get("token")) or f == "TODO_未确认":
                _tok = cc.get("token") or ""
                _tokn = _re2.findall(r"\d+(?:\.\d+)?", _tok)
                _cc_n = set(_tokn)
                # 派生区间 allowlist：token `N±t` → N-t、N+t；`N+u-d` → N-d、N+u（describe 展开的尺寸须卡在 a~b）
                _allow = set(_cc_n)
                try:
                    if len(_tokn) >= 2 and "±" in _tok:
                        _nom, _tol = float(_tokn[0]), float(_tokn[1])
                        for _v in (_nom - _tol, _nom + _tol):
                            _allow.add("%g" % _v)
                            _allow.add(("%.2f" % _v).rstrip("0").rstrip("."))
                    else:
                        _ma = _re2.match(r"\s*(\d+(?:\.\d+)?)\s*\+\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)", _tok)
                        if _ma:
                            _nom, _up, _dn = (float(_ma.group(1)), float(_ma.group(2)),
                                              float(_ma.group(3)))
                            for _v in (_nom - _dn, _nom + _up):
                                _allow.add("%g" % _v)
                                _allow.add(("%.2f" % _v).rstrip("0").rstrip("."))
                except Exception:
                    pass
                for _bt2 in _blk_tokens:
                    _allow.update(re.findall(r"\d+(?:\.\d+)?", _bt2))
                _bad = [n for n in _re2.findall(r"\d+(?:\.\d+)?", _desc)
                        if _cc_n and n not in _allow and float(n) >= 20
                        and not any(float(n) == float(x) for x in _allow)]
                if _cc_n and _bad and f == "DONE_互补确认":
                    errs.append("判定: describe 出现确认 token 之外的大数 %s %s (确认 %s)"
                                % (dn, _bad[:3], sorted(_cc_n)))

    # ---------- 轮 4：统计（只报告） ----------
    from collections import Counter
    st = Counter(r.get("final") for r in rows)
    ccst = Counter((r.get("cc") or {}).get("status") for r in rows)
    red = [r["id"] for r in rows if r.get("best_fails")]
    cons = sum(1 for r in rows if r.get("constraints"))

    print("== 审核结果 ==")
    print(" 轮1 结构: 01=%d 02=%d (总 %d)" % (len(g1), len(g2), len(g1) + len(g2)))
    print(" 轮2 张冠李戴检查: %s" % ("通过" if not [e for e in errs if e.startswith("张冠")] else "有错"))
    print(" 轮3 判定自洽: %s" % ("通过" if not [e for e in errs if e.startswith("判定")] else "有错"))
    print(" 轮4 final 分布:", dict(st))
    print("      cross_confirm:", dict(ccst))
    print("      best 断言红:", len(red), red)
    print("      约束命中(条):", cons)
    if errs:
        print(" ❌ 错误 %d:" % len(errs))
        for e in errs[:20]:
            print("   -", e)
    else:
        print(" ✅ 全过")
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(main())
