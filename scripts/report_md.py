# -*- coding: utf-8 -*-
"""report_md.py — 从解析产物 JSON **自动生成人眼可看的汇总 Markdown**。

用户 2026-12-08 指令："你的解析里要出一个 markdown 来汇总解析结果，出个表格，
可能是 json 里提取，否则我怎么帮你看整体数据。"

所以：不手写结论、不重新读图，全部字段从 contract.json / summary.json / golden.json 提取。
按域分节列**全量条目**，位置换算成 mm，方便人拿着原图逐条核。
golden 段复用 golden_check.check_one，口径与裁决完全一致（同一套判定，不另造）。

用法：
  python scripts/report_md.py --run out/m50_refill --req "2 M50" \
      --golden "golden/2 M50.json" \
      --out ".../需求客户图纸/2 M50/解析/汇总_2 M50.md"
"""
import argparse
import collections
import datetime
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import golden_check as GC         # noqa: E402

ST_SHORT = {
    "ACCEPT": "A", "AUTO_PASS": "P", "SINGLE": "S", "CONFLICT": "C",
    "OCR_NOISE": "N", "STRUCT_EVIDENCE": "E", "SYMBOL_SUSPECT": "Y",
    # 2026-12-14：DWG 矢量直读走 DIRECT（文件里写着的原生文本，不是模型猜的）。
    # 不登记的话 8 557 的 536 条在「状态 × 域」表里全是 0，看起来像没数据。
    "DIRECT": "D",
}
SRC_SHORT = {
    "pdf_text": "T", "paddle_l1": "P", "hunyuan_l2": "H",
    "teleocr_l3": "L", "qwen_l2b": "Q", "symbol_channel": "B",
}
DOMAIN_ORDER = ["dimension", "form_tol", "tolerance", "range", "datum", "seq_mark",
                "text", "text_en", "label", "view_mark",
                "kv", "date", "scale", "other"]
DOMAIN_CN = {
    "dimension": "尺寸", "form_tol": "形位公差", "tolerance": "公差",
    "range": "公差表档位", "datum": "基准标记", "seq_mark": "BOM 序号（非尺寸）",
    "text": "文字/技术要求", "text_en": "英文文字",
    "label": "标签/表头", "view_mark": "视图标记", "kv": "键值",
    "date": "日期", "scale": "比例", "other": "其他",
}
V_CN = {"OK": "✅ 对", "SHAPE_PARTIAL": "🟡 形态缺", "VALUE_WRONG": "🔴 数值错",
        "MISS": "⚪ 漏"}


def _j(path, default=None):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def _esc(s):
    return str(s or "").replace("|", "/").replace("\n", " ").strip()


def _tol(d):
    m = d.get("mode")
    if m == "sym":
        return "±%s" % str(d.get("upper") or "").lstrip("+")
    if m == "asym":
        return "%s/%s" % (d.get("upper"), d.get("lower"))
    if m == "one":
        return str(d.get("upper") if d.get("upper") is not None else d.get("lower"))
    if m == "range":
        return "%s~%s" % (d.get("lower"), d.get("upper"))
    return ""


def _filled(it):
    """兼容新旧契约：新契约有 symbol_refill 字段；旧契约靠 sources 的 :focus 标记。"""
    return bool(it.get("symbol_refill")) or any(
        s.endswith(":focus") for s in (it.get("sources") or []))


def _single(it):
    return bool(it.get("symbol_refill_single"))


def _src(it):
    ss = set(it.get("sources") or [])
    out = "".join(SRC_SHORT[k] for k in SRC_SHORT if k in ss)
    for s in ss:
        if s.startswith("symbol_channel"):
            out += "B"
            break
    if _filled(it):
        out += "+F"
    return out or "—"


def _pos(it, px_w=3508, px_h=2481):
    b = it.get("bbox") or [0, 0, 0, 0]
    if b[2] <= b[0] or b[3] <= b[1]:
        return "—"
    # 坐标空间 page_px@300，A4 横向 = 297x210mm
    x = (b[0] + b[2]) / 2.0 / 300.0 * 25.4
    y = (b[1] + b[3]) / 2.0 / 300.0 * 25.4
    return "%.0f,%.0f" % (x, y)


def _sort_key(it):
    b = it.get("bbox") or [0, 0, 0, 0]
    return (it.get("_file") or "", it.get("page") or 0,
            int((b[1] + b[3]) / 120.0), (b[0] + b[2]) / 2.0)


def _page_label(it, multi):
    if not multi:
        return "p%s" % it.get("page")
    f = it.get("_file") or "?"
    # 只保留能区分文件的短尾（如 ...外管组-L-1 → L-1、...-L-2 → L-2）
    import re as _re
    m = _re.search(r"([A-Za-z]?[\w]*-\d+)$", f)  # 末段 L-1 / 2 / L97
    short = m.group(1) if m else f[-12:]
    return "%s/p%s" % (short, it.get("page"))


def _table(items, multi=False):
    L = ["| # | 页 | 位置mm(x,y) | 交付读数 | 名义 | 公差 | 状态 | 来源 | 备注 |",
         "|---|---|---|---|---|---|---|---|---|"]
    for i, it in enumerate(items, 1):
        d = it.get("dimension") or {}
        l4 = it.get("l4") or {}
        note = []
        if l4.get("reason_code"):
            note.append(l4["reason_code"].split("_")[0])
        if _filled(it):
            sr = it.get("symbol_refill") or {}
            note.append("符号补齐 %s→%s" %
                        (sr.get("superseded_token") or "原值", it.get("token")))
        if _single(it):
            note.append("单票符号待人工")
        if it.get("domain_prev"):
            note.append("域重判 %s→%s" % (it["domain_prev"], it.get("domain")))
        if not note:
            note = [_esc(it.get("note"))[:34]]
        L.append("| %d | %s | %s | `%s` | %s | %s | %s | %s | %s |"
                 % (i, _page_label(it, multi), _pos(it), _esc(it.get("token")),
                    _esc(d.get("nominal")) or "—", _esc(_tol(d)) or "—",
                    ST_SHORT.get(it.get("status"), it.get("status")),
                    _src(it), _esc(" ".join(note))[:60]))
    return L


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, nargs="+",
                    help="一个或多个 run 目录（多 PDF 需求按文件合并成一张总表）")
    ap.add_argument("--req", default=None)
    ap.add_argument("--golden", default=None)
    ap.add_argument("--radius", type=int, default=120)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    # 支持多 run（一需求多 PDF）：逐份读契约，给每条打上来源文件标签，再合并。
    # 这样"汇总_<需求>.md"是一张总表，不再被最后一个 PDF 覆盖（2026-12-08 G68 暴露）。
    runs = [a.run] if isinstance(a.run, str) else a.run
    # 静默失败防线（2026-12-10 踩过）：run 目录不存在时 _j() 返回 default，
    # 报表照样写出"0 条"，看起来正常、实际什么都没读。目录名里的不换行空格
    # （U+00A0，图纸文件名常见）最容易让手敲路径落空。缺契约就报错退出。
    _bad = [r for r in runs if not os.path.exists(os.path.join(r, "contract.json"))]
    if _bad:
        print("run 目录缺少 contract.json（路径不存在或尚未跑完）：%s"
              % "；".join(repr(b) for b in _bad), file=sys.stderr)
        return 2
    c_all, s_all, items = {}, {}, []
    sources = []
    m = {}
    cnt = collections.Counter()
    for rd in runs:
        c = _j(os.path.join(rd, "contract.json"), {}) or {}
        s = _j(os.path.join(rd, "summary.json"), {}) or {}
        label = os.path.basename(os.path.normpath(rd))  # 如 ...外管组-L-1
        for it in (c.get("items") or []):
            it2 = dict(it)
            it2["_file"] = label          # 表格"页"列显示来源
            it2.setdefault("_page", it.get("page"))
            items.append(it2)
        sources.append((label, c, s))
        mm = c.get("metrics") or {}
        for k in ("capture_rate", "unattended_rate"):
            if k in mm:
                m[k] = m.get(k, 0) + (mm[k] or 0)
        rc = c.get("counts") or {}
        for k in ("table_usable", "table_zones", "table_range", "cross_page_repeats"):
            cnt[k] = cnt.get(k, 0) + (rc.get(k) or 0)
        s_all["per_page"] = s_all.get("per_page", []) + (s.get("per_page") or [])
        if not c_all:
            c_all = c
    for k in ("capture_rate", "unattended_rate"):
        if k in m:
            m[k] = round(m[k] / max(1, len(runs)), 4)
    c = c_all
    s = s_all
    req = a.req or c.get("source", {}).get("file", "?")
    out = a.out or os.path.join(runs[0], "汇总.md")

    by_st = collections.Counter(x.get("status") for x in items)
    by_dom = collections.Counter(x.get("domain") for x in items)
    src = c.get("source") or {}
    n_files = len(runs)

    L = []
    L.append("# %s · 解析汇总" % req)
    L.append("")
    L.append("> 自动生成 %s ｜ 数据源：`contract.json` / `summary.json` / golden（若给）"
             % datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
    L.append("> 生成脚本：`scripts/report_md.py`（**表内全部字段从 JSON 提取，不手写结论**）")
    L.append("> 口径：100% = 客户图上每一条标注，我方收录且数值正确；交付图 DXF 只作旁证。")
    L.append("")

    L.append("## 0. 一眼结论")
    L.append("")
    L.append("| 指标 | 值 | 说明 |")
    L.append("|---|---:|---|")
    L.append("| 文件 / 页数 | %d 份 / %s 页 | %s |"
             % (n_files, len(s.get("per_page") or [c]) or "—",
                src.get("route") or "—"))
    for label, _c, _s in sources:
        L.append("| ├ `%s` | %d 条 | 页 %s |"
                 % (label, len(_c.get("items") or []),
                    ",".join("p%s" % p.get("page") for p in (_s.get("per_page") or [])) or "—"))
    L.append("| 契约条目 | %d | 含结构证据与表格条目 |" % len(items))
    L.append("| 收录率（capture_rate） | %.1f%% | 本链路自报，不等于人工真值口径"
             % (100 * (m.get("capture_rate") or 0)))
    # 2026-12-09 双队列：标注待人工（验收相关）与非标注待核（参考）分开报
    # 2026-12-11 轮次 13 改措辞：原来叫「文字待核」，但实测 522 条 aux 里有
    # 53 条基准（datum）+ 12 条序号（seq_mark）—— 它们不是文字，标签与内容不符
    # 就是另一种归因错误（同轮次 5 把标题栏行号写成 BOM 序号）。改成「非标注待核」并列出构成。
    _ann = sum(len(_c.get("review_queue") or []) for _l, _c, _s in sources)
    _aux = sum(len(_c.get("aux_queue") or []) for _l, _c, _s in sources)
    _aux_dom = collections.Counter()
    for _l, _c, _s in sources:
        for _x in (_c.get("aux_queue") or []):
            _aux_dom[(_x.get("domain") or "(空)")] += 1
    _n_text = sum(_aux_dom.get(_d, 0) for _d in ("text", "text_en", "label", "kv"))
    _aux_parts = ["文本 %d / 表头噪声 %d" % (_n_text, _aux - _n_text - _aux_dom.get("datum", 0)
                                              - _aux_dom.get("seq_mark", 0))]
    if _aux_dom.get("datum"):
        _aux_parts.append("基准 %d" % _aux_dom["datum"])
    if _aux_dom.get("seq_mark"):
        _aux_parts.append("序号 %d" % _aux_dom["seq_mark"])
    _tot_items = max(1, len(items))
    L.append("| **标注待人工** | %d 条（%.1f%%） | 尺寸/形位/公差/基准——验收相关，必须人看 |"
             % (_ann, 100.0 * _ann / _tot_items))
    L.append("| 非标注待核（aux） | %d 条 | %s——低优先，不占标注队列 |"
             % (_aux, "，".join(_aux_parts)))
    L.append("| 标注无人值守率 | %.1f%% | 含文字项在内的整体口径见 metrics |"
             % (100.0 * (_tot_items - _ann) / _tot_items))
    L.append("| 表格可用 / 检出 | %d / %d | %s |"
             % (cnt.get("table_usable", 0), cnt.get("table_zones", 0),
                "公差表档位 %d" % cnt.get("table_range", 0)))
    _xp = ((c.get("quality") or {}).get("cross_page")
           or (c.get("extra") or {}).get("cross_page") or {})
    L.append("| 跨页重复消解 | %d 条 | %s |"
             % (cnt.get("cross_page_repeats", 0),
                ("自动放行 %s 组" % _xp.get("freed_review", 0)) if isinstance(_xp, dict) else ""))
    fill = sum(1 for x in items if _filled(x))
    single = sum(1 for x in items if _single(x))
    L.append("| 聚焦符号补齐 | %d 条 / 单票待人工 %d 条 | C021/C022 |" % (fill, single))
    L.append("")

    L.append("## 1. 状态 × 域分布")
    L.append("")
    doms = [d for d in DOMAIN_ORDER if by_dom.get(d)]
    L.append("| 状态 | " + " | ".join(doms) + " | 合计 |")
    L.append("|---|" + "---:|" * (len(doms) + 1))
    for st in ("DIRECT", "ACCEPT", "AUTO_PASS", "SINGLE", "CONFLICT",
               "SYMBOL_SUSPECT", "OCR_NOISE", "STRUCT_EVIDENCE"):
        row = [by_st.get(st, 0)]
        for d in doms:
            row.append(sum(1 for x in items if x.get("status") == st and x.get("domain") == d))
        L.append("| %s | %s | %d |" % (st, " | ".join(str(v) for v in row[1:]), row[0]))
    L.append("| **合计** | " + " | ".join("**%d**" % by_dom[d] for d in doms)
             + " | **%d** |" % len(items))
    L.append("")

    L.append("## 2. 逐页 / 通道表现（含未运行通道，显式列出）")
    L.append("")
    L.append("| 文件 | 页 | 条目 | 待人工 | pdf_text | paddle_l1 | hunyuan_l2 | teleocr_l3 | qwen_l2b |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---|")
    for label, _c, _s in sources:
        q = ((_c.get("quality") or {}).get("pages")
             or (_c.get("extra") or {}).get("quality", {}).get("pages") or [])
        sp = _s.get("per_page") or []
        mp = (_c.get("metrics") or {}).get("per_page") or []
        import re as _re
        _m = _re.search(r"([A-Za-z]?[\w]*-\d+)$", label)
        short = _m.group(1) if _m else label[-12:]
        if not sp:
            sp = [{"page": "?", "items": len(_c.get("items") or []),
                   "review": len(_c.get("review_queue") or [])}]
        for i, pg in enumerate(sp):
            pno = pg.get("page")
            rd = next((x.get("quality", {}).get("reads", {}) for x in q if x.get("page") == pno), {})
            def n(k):
                v = rd.get(k)
                if not isinstance(v, dict):
                    return "—"
                if v.get("n") is not None:
                    return v["n"]
                if v.get("zones") is not None:
                    return "%s zones" % v["zones"]
                return "—"
            _rev = (mp[i].get("review_count") if i < len(mp) else None)
            if _rev is None:
                _rev = pg.get("review")
            L.append("| %s | p%s | %s | %s | %s | %s | %s | %s | **主链路未启用** |"
                     % (short, pno, pg.get("items", pg.get("n_items")), _rev,
                        n("pdf_text"), n("paddle_l1"), n("hunyuan_l2"), n("teleocr_l3")))
    L.append("")
    L.append("**通道分工（按通道性质配票，不评价引擎好坏 · D-16）**：")
    L.append("")
    L.append("| 通道 | 角色 | 性质（先天能吃什么） |")
    L.append("|---|---|---|")
    L.append("| `pdf_text` | 矢量文本层直读，非模型 | Ø 是图形曲线不是文字，读字通道先天拿不到符号 |")
    L.append("| `paddle_l1` | **仅佐证**，不投符号、数值不独立裁决 | 传统 OCR 读字通道，符号不在文本流 |")
    L.append("| `hunyuan_l2` | 数值主票 + 符号票 | 视觉模型能看形状；紧凑裁剪可读 `∅6±0.1`（大 zone 丢符号是链路喂图问题） |")
    L.append("| `teleocr_l3` | 结构 / 表格 / 版面，`vote_scope=structure` | 文档结构化通道，职责是版面/表格，不进尺寸投票 |")
    L.append("| `qwen_l2b` (Qwen2.5-VL) | **符号补齐票**，不做数值裁决 | 通用视觉模型，紧凑裁剪读 `φ6±0.1`，与 hunyuan 双票互证 |")
    L.append("| `symbol_channel` | 形位框几何定位 + VLM 读内容 | 专门吃形位公差框，含 `⊕Ø0.4 A B C(M)` |")
    L.append("")

    L.append("## 3. 全量条目（按域分节，位置单位 mm，方便对原图逐条核）")
    L.append("")
    L.append("> 状态：`D`=DIRECT（确定直读，如文本层/DXF 原生）`A`=ACCEPT `P`=AUTO_PASS "
             "`S`=SINGLE `C`=CONFLICT `Y`=SYMBOL_SUSPECT `N`=OCR_NOISE `E`=STRUCT_EVIDENCE；"
             "来源：`T`=pdf_text `P`=paddle `H`=hunyuan `L`=teleocr `Q`=qwen `B`=符号通道 `F`=聚焦补齐。")
    L.append("")
    for d in DOMAIN_ORDER:
        sub = [x for x in items if x.get("domain") == d]
        if not sub:
            continue
        L.append("### 3.%d %s（%d 条）" % (DOMAIN_ORDER.index(d) + 1, DOMAIN_CN.get(d, d), len(sub)))
        L.append("")
        L += _table(sorted(sub, key=_sort_key), multi=(n_files > 1))
        L.append("")

    L.append("## 4. 待人工复核（按 L4 原因码）")
    L.append("")
    rq = []
    aux = []
    for _label, _c, _s in sources:
        for x in (_c.get("review_queue") or []):
            x2 = dict(x); x2["_file"] = _label; rq.append(x2)
        for x in (_c.get("aux_queue") or []):
            x2 = dict(x); x2["_file"] = _label; aux.append(x2)
    L.append("> 2026-12-09 拆双队列：**标注待人工**（验收相关）与 **非标注待核**（参考信息）分开统计。")
    L.append("> 2026-12-11 改名：原「文字待核对」→「非标注待核」—— aux 队列里含基准/序号，不全都是文字。")
    L.append("")
    L.append("| 队列 | 条数 | 含义 |")
    L.append("|---|---:|---|")
    L.append("| 标注待人工 | %d | 尺寸/形位/公差/范围（D-24 口径），机器拿不准 |" % len(rq))
    L.append("| 非标注待核 | %d | 技术要求/表头/噪声 + 基准 + 序号，不占标注队列 |" % len(aux))
    L.append("")
    if rq:
        rc = collections.Counter(((x.get("l4") or {}).get("reason_code") or "—") for x in rq)
        L.append("**标注待人工 · 原因码**")
        L.append("")
        L.append("| 原因码 | 条数 |")
        L.append("|---|---:|")
        for k, v in rc.most_common():
            L.append("| `%s` | %d |" % (k, v))
        L.append("")
        L += _table(sorted(rq, key=_sort_key)[:200], multi=(n_files > 1))
        if len(rq) > 200:
            L.append("")
            L.append("> 只列前 200 条，全量见 `contract.json` 的 `review_queue`。")
        L.append("")
    if aux:
        ac = collections.Counter(((x.get("l4") or {}).get("reason_code") or "—") for x in aux)
        L.append("**非标注待核 · 原因码**")
        L.append("")
        L.append("| 原因码 | 条数 |")
        L.append("|---|---:|")
        for k, v in ac.most_common():
            L.append("| `%s` | %d |" % (k, v))
        L.append("")
        L.append("> 明细见 `contract.json` 的 `aux_queue`，不占标注人工队列。")
        L.append("")

    if a.golden and os.path.exists(a.golden):
        g = _j(a.golden, {}) or {}
        gitems = []
        for _rd in runs:
            gitems += GC._load_items(_rd)
        L.append("## 5. golden 逐条对账")
        L.append("")
        L.append("| 页 | # | 图上原文 | 我方契约交付 | 判定 | 说明 |")
        L.append("|---|---|---|---|---|---|")
        ok = collections.Counter()
        for pg, lst in (g.get("pages") or {}).items():
            for e in lst:
                r = GC.check_one(dict(e, page=pg), gitems, a.radius)
                ok[r["verdict"]] = ok[r["verdict"]] + 1
                got = " / ".join(x["token"] for x in (r.get("near") or [])[:3])
                L.append("| %s | %s | `%s` | %s | %s | %s |"
                         % (pg, e["no"], _esc(e["text"]), _esc(got) or "—",
                            V_CN.get(r["verdict"], r["verdict"]),
                            _esc(r.get("detail"))[:50]))
        n_all = sum(ok.values())
        L.append("")
        L.append("**合计 %d/%d = %.1f%%**（判定口径复用 `golden_check.check_one`）"
                 % (ok.get("OK", 0), n_all,
                    100.0 * ok.get("OK", 0) / max(n_all, 1)))
        L.append("")

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("写出 %s（%d 行，%d 条）" % (out, len(L), len(items)))


if __name__ == "__main__":
    # sys.exit(main())：原来只调 main()，返回码被丢掉 —— 缺契约时打了报错
    # 仍然是 rc=0，run_batch2 会把失败当成功吞掉（同上防线的一部分）。
    sys.exit(main())
