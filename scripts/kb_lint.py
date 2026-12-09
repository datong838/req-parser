# -*- coding: utf-8 -*-
"""kb_lint — 语义判据的依据覆盖率（方案 §6.3 的延伸：阈值要有来源，语义判据要有依据卡）。

它回答一个此前没人回答的问题
----------------------------
`threshold_lint` 查的是"这个数有没有写出处"；本脚本查的是"这个出处本身站不站得住"。

两者的差别很具体：`THREAD_SWEEP_MIN` 标了 `source: gb`、写了 `GB/T 4459.1`，
`threshold_lint` 就绿了。但那只是**知道去查哪本标准**，不等于条文已经落到手里。

三档结论
--------
- `anchored`：primary 卡 + locator 完整 + 人核过 → 可以说"有依据"
- `partial` ：有卡但缺页码/缺原文/没核 → 只能说"查过出处，依据未落实"
- `none`    ：没卡 → 必须当 `assumed` 对外回显

退出码：0 全 anchored ｜ 2 有 partial/none（not_ready，不是错）

用法：
    python scripts/kb_lint.py
    python scripts/kb_lint.py --json out/kb_lint.json
"""

import argparse
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
KB_DIR = os.path.join(ROOT, "docs", "kb")
THRESHOLDS = os.path.join(ROOT, "config", "thresholds.json")
LEXICON = os.path.join(ROOT, "config", "lexicon.json")

RE_ID = re.compile(r"^KB-\d{3}$")
TIERS = ("primary", "secondary", "lead")
# 需要依据卡的阈值来源：gb（国标）/ assumed（拍的）/ measured（量的）
NEED_CITE = ("gb", "assumed", "measured")
META_MISSING = ("（待补", "待补）", "TODO", "TBD", "UNVERIFIED", "?")
# source 里的模糊词：写了这些等于没写出处。用排除法而不是只看长度——
# 第一版只判 len<4，"网上查的"正好 4 个字就漏过了（测试当场抓到）。
VAGUE_SRC = ("网上", "百度", "搜索", "论坛", "据说", "好像", "经验", "大概")


def _parse_yaml(text):
    """极简 front-matter 解析：`key: value`，支持 `>` 折叠块与 `- ` 列表。

    不引入 pyyaml：卡片是给人读的，格式必须简单到"看一眼就知道该填什么"，
    用全套 YAML 反而会产生 `quote: |` 这种一辈子没人写对的语法。
    """
    out = {}
    key = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("- "):
            out.setdefault(key, [])
            if isinstance(out[key], list):
                out[key].append(line.lstrip()[2:].strip())
            continue
        m = re.match(r"^([A-Za-z_][\w]*):\s*(.*)$", line)
        if m:
            key = m.group(1)
            val = m.group(2).strip()
            if val in (">", "|"):
                out[key] = ""
            elif val == "":
                out[key] = []
            else:
                out[key] = val
            continue
        if key:                                    # 折叠块的续行
            out[key] = (str(out.get(key) or "") + " " + line.strip()).strip()
    return out


def parse_card(path):
    """→ (meta, body) 或 (None, why)"""
    text = io.open(path, encoding="utf-8", errors="replace").read()
    if not text.startswith("---"):
        return None, "缺 front-matter（首行必须是 ---）"
    end = text.find("\n---", 3)
    if end < 0:
        return None, "front-matter 没闭合（缺第二个 ---）"
    meta = _parse_yaml(text[3:end])
    body = text[end + 4:]
    return meta, body


def classify(meta, fname):
    """→ (state, reasons[])。state ∈ anchored / partial / invalid"""
    bad = []
    cid = meta.get("id") or ""
    if not RE_ID.match(cid):
        bad.append("id 不合规（%r）" % cid)
    if not fname.startswith(cid + "-") and fname != cid + ".md":
        bad.append("文件名与 id 不一致（%s vs %s）" % (fname, cid))
    if not (meta.get("claim") or "").strip():
        bad.append("缺 claim")
    tier = (meta.get("tier") or "").strip()
    if tier not in TIERS:
        bad.append("tier 必须是 %s，实际 %r" % ("/".join(TIERS), tier))
    src = (meta.get("source") or "").strip()
    if len(src) < 6:
        bad.append("source 太短（写不出出处就是没出处）：%r" % src)
    elif any(v in src for v in VAGUE_SRC):
        bad.append("source 含模糊词（%r 不是出处）" % src)
    if bad:
        return "invalid", bad

    part = []
    loc = (meta.get("locator") or "").strip()
    quote = (meta.get("quote") or "").strip()
    ver = (meta.get("verified_by") or "").strip()
    if not loc:
        part.append("缺 locator")
    elif any(t in loc for t in META_MISSING):
        part.append("locator 未落实到页码/条款：%r" % loc[:40])
    if len(quote) < 8:
        part.append("quote 为空或过短（必须是原文摘录）")
    elif any(t in quote for t in META_MISSING):
        part.append("quote 还是占位符")
    if not ver or any(t in ver for t in META_MISSING):
        part.append("verified_by 未填（没人核过就不算 anchored）")
    if tier in ("secondary", "lead"):
        part.append("tier=%s 不能当依据（lead 只是线索）" % tier)
    if part:
        return "partial", part
    return "anchored", []


def load_cards():
    if not os.path.isdir(KB_DIR):
        return [], []
    cards, errs = [], []
    for fn in sorted(os.listdir(KB_DIR)):
        if not fn.endswith(".md") or fn.upper().startswith("README"):
            continue
        p = os.path.join(KB_DIR, fn)
        meta, body = parse_card(p)
        if meta is None:
            errs.append({"file": fn, "why": body})
            continue
        state, why = classify(meta, fn)
        cards.append({"file": fn, "id": meta.get("id"), "state": state,
                      "why": why, "tier": meta.get("tier"),
                      "claim": (meta.get("claim") or "")[:80],
                      "used_by": meta.get("used_by") or []})
    return cards, errs


def _index_used(cards):
    """used_by 形如 `config/thresholds.json::KEY` 或 `config/lexicon.json::heat_terms`。"""
    idx = {}
    for c in cards:
        if c["state"] == "invalid":
            continue
        for u in c["used_by"]:
            u = str(u).strip()
            idx.setdefault(u, []).append(c)
    return idx


def targets():
    """所有需要依据的语义判据 → [{"key", "where", "kind"}]。"""
    out = []
    with io.open(THRESHOLDS, encoding="utf-8") as f:
        th = json.load(f)
    meta = th.get("meta") or {}
    for k, v in sorted(meta.items()):
        src = (v or {}).get("source")
        if src in NEED_CITE:
            out.append({"key": k, "where": "config/thresholds.json::%s" % k,
                        "kind": src})
    with io.open(LEXICON, encoding="utf-8") as f:
        lex = json.load(f)
    for k in ("heat_terms", "heat_typo_map", "surface_mark_pattern", "gt_symbols"):
        if k in lex:
            out.append({"key": k, "where": "config/lexicon.json::%s" % k,
                        "kind": "lexicon"})
    return out


def run():
    cards, errs = load_cards()
    used = _index_used(cards)
    rows = []
    for t in targets():
        cs = used.get(t["where"]) or []
        best = None
        for c in cs:
            if c["state"] == "anchored":
                best = "anchored"
                break
            if c["state"] == "partial" and best != "anchored":
                best = "partial"
        state = best or "none"
        rows.append(dict(t, state=state,
                         cards=[c["id"] for c in cs if c.get("id")]))
    cnt = {s: sum(1 for r in rows if r["state"] == s)
           for s in ("anchored", "partial", "none")}
    return {"cards": cards, "card_errors": errs, "rows": rows,
            "counts": cnt, "total": len(rows)}


def render(rep):
    L = ["语义判据依据覆盖（docs/kb 依据卡）", "=" * 74]
    C = rep["counts"]
    L.append("判据 %d 条：anchored %d ｜ partial %d ｜ none %d"
             % (rep["total"], C["anchored"], C["partial"], C["none"]))
    L.append("")
    for state, title in (("none", "无依据卡（必须按 assumed 对外回显）"),
                         ("partial", "有卡但依据未落实"),
                         ("anchored", "已锚定（primary + 页码 + 人核过）")):
        rows = [r for r in rep["rows"] if r["state"] == state]
        if not rows:
            continue
        L.append("%s（%d）" % (title, len(rows)))
        for r in rows:
            L.append("  · %-26s [%s] 卡：%s"
                     % (r["key"], r["kind"], ",".join(r["cards"]) or "—"))
        L.append("")
    if rep["card_errors"]:
        L.append("卡片格式错误（不计入统计）：")
        for e in rep["card_errors"]:
            L.append("  ❌ %s：%s" % (e["file"], e["why"]))
        L.append("")
    bad = [c for c in rep["cards"] if c["state"] != "anchored"]
    if bad:
        L.append("卡片扣分原因：")
        for c in bad:
            L.append("  · %s(%s) %s" % (c["id"], c["state"], "；".join(c["why"])[:110]))
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "kb_lint.json"))
    ap.add_argument("--strict", action="store_true",
                    help="有 partial 也算失败（默认只把 none 当 not_ready）")
    args = ap.parse_args()

    rep = run()
    print(render(rep))
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)

    C = rep["counts"]
    print("=" * 74)
    if C["none"] == 0 and C["partial"] == 0:
        print("结论：✅ 全部 anchored")
        return 0
    print("结论：⏳ 未就绪 —— %d 条无依据卡、%d 条依据未落实。"
          % (C["none"], C["partial"]))
    print("  这不是错：它表示『我们还不知道为什么这么判』。")
    print("  修法：用知识库查到原文 → 落一张 docs/kb/KB-xxx.md → used_by 指向该键。")
    return 2


if __name__ == "__main__":
    sys.exit(main())
