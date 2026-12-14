# -*- coding: utf-8 -*-
"""地毯式审计：把 23 份标准的「章」与「表」逐个列出来，逐项查知识库有没有。

## 用户的要求（2026-12-14）

「我说的从 解析文本 和 符号清点_待确认 里的信息一个个的过滤一遍，看看是否已经在你的
04 知识库里 —— 是地毯式检查、不留死角。你是不是执行成了抽检。」

是抽检。之前只做了两件粗活：按 evidence 反查基础批、按章节「数量」粗比。
本脚本改为**逐项列举**：每份标准的每一章、每一张表，都单列一行，标「已入库 / 未入库」。

## 判据（怎么算「已入库」）

知识库条目靠 `source.table` / `source.clause` / `evidence` 三条线索回指标准：
  表级：某条的 `source.table` 含「表 n」→ 该表已入库
  章级：某条的 `source.clause` 含「第 n 章」或「n.n」→ 该章有对应条目

## 输出

`docs/04-国标知识库/审计_覆盖全表_2026-12-14.md` —— 可逐行核对的清单。

用法：python scripts/audit_kb_full.py
"""
import glob
import json
import os
import re

ROOT = r"D:/work/projects/req-parser"
KB = os.path.join(ROOT, "docs", "04-国标知识库")
RAW = r"D:/work/projects/国标"
TXT = os.path.join(RAW, "解析文本")
OUT_MD = os.path.join(KB, "审计_覆盖全表_2026-12-14.md")

# 模板性章节：任何标准里都一样，收了没有语义价值。**有意不收，不是遗漏**。
TPL = re.compile(r"(范围|规范性引用文件|术语和定义|术语与定义|术语|"
                 r"主题内容与适用范围|范操|郫范性引用文件|引用文件)$")

TXT_OF = {
    "4458.4": "GBT_4458.4-2003_机械制图_尺寸注法",
    "1182-2018": "GB_T 1182-2018",
    "131-2006": "GB_T 131-2006",
    "15754": "GBT 15754-2025",
    "1800.1": "GB_T 1800.1-2020",
    "24739": "GBT_24739-2009",
    "4457.2": "GB_T 4457.2-2003",
    "4457.4": "GBT_4457.4-2002",
    "4457.5": "GBT_4457.5-2013",
    "4458.1": "GBT_4458.1-2002",
    "4458.2": "GBT_4458.2-2003",
    "4458.3": "GBT_4458.3-2013",
    "4458.5": "GBT_4458.5-2003",
    "4458.6": "GBT_4458.6-2002",
    "4459.1": "GBT_4459.1-1995",
    "4459.2": "GBT_4459.2-2003",
    "4459.3": "GBT_4459.3-2000",
    "4459.4": "GBT_4459.4-2003",
    "4459.5": "GBT_4459.5-1999",
    "4459.7": "GB_T 4459.7-2017",
    "4459.8": "GB-T_4459.8-2009",
    "4459.9": "GB-T_4459.9-2009",
    "4460": "GB-T_4460-2013",
    "1804": "1804-2000",
}


def load_kb():
    """把所有条目的 source.table / source.clause / std 收成索引。"""
    rows = []
    # 三张表都要算：symbols（符号）+ conventions（画法档案）+ reserve（正文条款底账）
    for fn, key in (("symbols.json", "symbols"), ("conventions.json", "entries"),
                    ("reserve.json", "entries")):
        p = os.path.join(KB, fn)
        if not os.path.exists(p):
            continue
        d = json.load(open(p, encoding="utf-8"))
        for sid, v in (d.get(key) or {}).items():
            if not isinstance(v, dict):
                continue
            src = v.get("source") or {}
            rows.append({
                "kb_file": fn, "id": sid,
                "std": src.get("std") or v.get("std") or "",
                "item": v.get("item") or "",
                "table": str(src.get("table") or v.get("table_or_figure") or ""),
                "clause": str(src.get("clause") or v.get("clause") or ""),
                "title": v.get("cn_name") or v.get("title") or "",
                "confirmed": v.get("confirmed"),
            })
    return rows


def pick_txt(code):
    """按标准号挑正文 txt（优先非 .ocr/.faketext）。"""
    key = TXT_OF.get(code, code)
    cands = []
    for t in glob.glob(os.path.join(TXT, "*.txt")):
        b = os.path.basename(t)
        if b.endswith(".ocr.txt") or b.endswith(".faketext.txt"):
            continue
        if key.replace(" ", "") in b.replace(" ", ""):
            cands.append(t)
    return cands[0] if cands else None


def extract_tables(raw):
    """提取 (表号, 标题)。标题取「表 n」后面第一段像标题的文字。"""
    out = {}
    for m in re.finditer(r"表\s*(\d{1,2})\s*([^\n]{0,50})", raw):
        no = int(m.group(1))
        tail = m.group(2).strip()
        # 跳过"所示/给出了/中…"这类引用式尾巴
        if not tail or re.match(r"^[（(，,。、]|^(所示|给出|中|～|~|和|及)", tail):
            continue
        if no not in out:
            out[no] = tail[:40]
    return out


def extract_chapters(raw):
    """提取章节号 + 标题：优先匹配 `n 标题` / `n.n 标题` 的行。"""
    out = {}
    for line in raw.splitlines():
        s = line.strip()
        if not s or len(s) > 36:
            continue
        m = re.match(r"^(\d{1,2})\s+([\u4e00-\u9fff][\u4e00-\u9fff（）()、A-Za-z0-9\-]{1,28})$", s)
        if m:
            no = int(m.group(1))
            title = re.sub(r"[\d\s]+$", "", m.group(2)).strip()
            if no <= 30 and no not in out and title:
                out[no] = title
    return out


def main():
    kb = load_kb()
    codes = list(TXT_OF.keys())
    lines = []
    lines.append("# 知识库覆盖全表（地毯式，2026-12-14）")
    lines.append("")
    lines.append("> 逐份标准列出**每一章**与**每一张表**，单列一行，标「已入库 / 未入库」。")
    lines.append("> 判据：知识库条目的 `source.table` 含「表 n」→ 该表已入库；")
    lines.append(">       `source.clause` 含「n」或「第 n 章」→ 该章有对应条目。")
    lines.append("")
    total_ch = total_ch_ok = total_tb = total_tb_ok = total_ch_skip = 0
    gaps = []

    for code in codes:
        txt = pick_txt(code)
        if not txt:
            lines.append("## %s —— **正文缺失**" % code)
            lines.append("")
            continue
        raw = open(txt, encoding="utf-8", errors="replace").read()
        tables = extract_tables(raw)
        chapters = extract_chapters(raw)
        # 该标准已入库的条目
        mine = [k for k in kb if code.split("-")[0] in (k["std"] or "").replace(" ", "")]
        tb_txt = " ".join([k["table"] for k in mine] + [k["item"] for k in mine if k["item"].startswith("表")])
        cl_txt = " ".join([k["clause"] for k in mine] + [k["item"] for k in mine if k["item"].startswith("第")])

        lines.append("## %s（%s）" % (code, os.path.basename(txt)[:44]))
        lines.append("")
        lines.append("知识库已有条目 %d 条。正文检出 章 %d / 表 %d。" % (
            len(mine), len(chapters), len(tables)))
        lines.append("")

        if tables:
            lines.append("| 表 | 标题（正文检出） | 知识库 |")
            lines.append("|---|---|---|")
            for no in sorted(tables):
                # 支持 `表 1` / `表1` / `表 A.1` / `表 A.1（续）` 四种写法
                ok = bool(re.search(r"表\s*(?:[A-Z]\.?)?\s*%d" % no, tb_txt))
                total_tb += 1
                if ok:
                    total_tb_ok += 1
                else:
                    gaps.append((code, "表 %d" % no, tables[no]))
                lines.append("| 表 %d | %s | %s |" % (
                    no, tables[no][:36].replace("|", "/"), "✅ 已入库" if ok else "❌ **未入库**"))
            lines.append("")

        if chapters:
            lines.append("| 章 | 标题（正文检出） | 知识库 |")
            lines.append("|---|---|---|")
            for no in sorted(chapters):
                # 章级判据放宽：clause 里出现该章号即算有覆盖（章节常被拆成多条档案）
                ok = bool(re.search(
                    r"(第\s*%d\s*章|§\s*%d(?![\d.])|(?<![\d.])%d\.\d)" % (no, no, no), cl_txt))
                if TPL.search(chapters[no] or ""):
                    total_ch_skip += 1
                    lines.append("| %d | %s | ⊘ 不收（模板章节） |" % (
                        no, chapters[no][:36].replace("|", "/")))
                    continue
                total_ch += 1
                if ok:
                    total_ch_ok += 1
                else:
                    gaps.append((code, "第 %d 章" % no, chapters[no]))
                lines.append("| %d | %s | %s |" % (
                    no, chapters[no][:36].replace("|", "/"), "✅" if ok else "❌ **未入库**"))
            lines.append("")

    # 汇总
    head = [
        "## 汇总",
        "",
        "| 项 | 检出 | 已入库 | 未入库 |",
        "|---|---:|---:|---:|",
        "| 表 | %d | %d | %d |" % (total_tb, total_tb_ok, total_tb - total_tb_ok),
        "| 章（不含模板） | %d | %d | %d |" % (total_ch, total_ch_ok, total_ch - total_ch_ok),
        "| 章（模板，有意不收） | %d | — | — |" % total_ch_skip,
        "",
        "## 未入库清单（全量，不抽样）",
        "",
        "| 标准 | 项 | 标题 |",
        "|---|---|---|",
    ]
    for code, item, title in gaps:
        head.append("| %s | %s | %s |" % (code, item, str(title)[:44].replace("|", "/")))
    head.append("")

    final = lines[:3] + head + lines[3:]
    open(OUT_MD, "w", encoding="utf-8").write("\n".join(final) + "\n")
    print("表: 检出 %d / 已入库 %d / 未入库 %d" % (total_tb, total_tb_ok, total_tb - total_tb_ok))
    print("章: 应有 %d（另 %d 条模板章节有意不收）/ 已入库 %d / 未入库 %d" % (
        total_ch, total_ch_skip, total_ch_ok, total_ch - total_ch_ok))
    print("报告：%s" % OUT_MD)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
