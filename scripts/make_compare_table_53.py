# -*- coding: utf-8 -*-
"""make_compare_table_53.py — 把 53 条 harness 结果排成「人眼对照表」。"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import make_review_pack_current as RP

RES = os.path.join(ROOT, "out", "exp_review53_harness.json")
CLOSE = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "close_review_86.json")
OUT = os.path.join(ROOT, "docs", "03-核查", "待人工_2026-12-14", "对照表_53条.md")


def flat(s, n=0):
    t = re.sub(r"\s+", " ", (s or "")).strip().replace("|", "\\|")
    return t if not n else t[:n]


def main():
    h = json.load(open(RES, encoding="utf-8"))
    rows = h["rows"]
    cv = json.load(open(CLOSE, encoding="utf-8"))
    cmap = {(r["req"], r["id"]): r for r in cv["rows"]}
    pr = {}
    for x in json.load(open(os.path.join(ROOT, "docs", "04-国标知识库", "tables",
                                         "probe_unit_best.json"), encoding="utf-8"))["rows"]:
        for i in (x.get("ids") or []):
            pr[(x["req"], i)] = x

    L = []
    L.append("# 待人工 53 条 · 新旧读数对照表（2026-12-14）\n")
    L.append("> **三条并列**：`旧整体读`（上一轮 300dpi 探参最优）｜`新 qwen`（本轮：600dpi 语义单元 + 描述式 prompt + 全量知识卡 system）｜"
             "`新 hunyuan`（本轮：600dpi + OCR 式 prompt）。\n")
    L.append("> 断言 `check_reading` 只是粗筛（52/53 无红），**对错以你人眼为准**。\n")
    L.append("> 已确认一例：**I0018 的「三角形：5」是对的**（倒三角内 5 = 表面结构/粗糙度代号，用户 2026-12-14 核对）。\n")
    L.append("> ⚠️ `宽幅 best` 是 probe 四变体里挑的最全那个（常是 V4_wide_low）→ **会把邻居数字带进来**"
             "（例：761_I0023 的 86.4±0.5 不在图上；40/53 的 best 比紧裁 V1 多数字）→ 以 `紧裁 V1` 为准。\n")
    L.append("> ⚠️ `新 qwen / 新 hunyuan` 是模型原始输出，可能有幻觉（例 761_I0023 说了图上没有的 方框/带圈字母 H）。\n")
    L.append("")

    from collections import defaultdict
    by = defaultdict(list)
    for r in rows:
        by[r["req"]].append(r)

    for req in sorted(by):
        L.append("\n## %s（%d 条）\n" % (req, len(by[req])))
        L.append("| ID | 链路 token | 紧裁整体读 V1 | 宽幅 best | 新 qwen（描述式） | 新 hunyuan（OCR 式） | 图 |")
        L.append("|---|---|---|---|---|---|---|")
        for r in sorted(by[req], key=lambda x: x["id"]):
            c = cmap.get((req, r["id"])) or {}
            tok = c.get("token") or ""
            dn = RP.dirname(req, r["id"], r["ctr"])
            pv = pr.get((req, r["id"])) or {}
            tight = (pv.get("variants", {}).get("V1_tight_mid") or {}).get("read", "")
            L.append("| `%s` | `%s` | %s | %s | %s | %s | [%s/](%s/) |" % (
                r["id"], tok, flat(tight, 60), flat(r.get("prev_read"), 60),
                flat(r.get("qwen_read"), 180), flat(r.get("hunyuan_read"), 100), dn, dn))
        L.append("")

    L.append("\n---\n")
    L.append("## 逐条明细（qwen 原文不截断）\n")
    for req in sorted(by):
        for r in sorted(by[req], key=lambda x: x["id"]):
            L.append("\n### %s · %s\n" % (req, r["id"]))
            L.append("- 链路 token：`%s`" % (cmap.get((req, r["id"])) or {}).get("token", ""))
            L.append("- 旧整体读：%s" % flat(r.get("prev_read")))
            L.append("- **新 qwen**：%s" % flat(r.get("qwen_read")))
            if r.get("qwen_rethink"):
                L.append("- 重看: %s" % flat(r.get("qwen_rethink")))
            L.append("- **新 hunyuan**：%s" % flat(r.get("hunyuan_read")))
    open(OUT, "w", encoding="utf-8").write("\n".join(L))
    print("写出", OUT, len(rows), "条")


if __name__ == "__main__":
    main()
