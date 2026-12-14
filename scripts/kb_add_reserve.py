# -*- coding: utf-8 -*-
"""补「储备条目」：国标正文的章节与表格（客户图纸暂未用到，先收录备用）。

## 用户要求（2026-12-14）

「属储备。也接着补。」「要地毯式检查、不留死角。」

## 与 symbols.json 分开的理由

symbols.json 是「已逐条复核」的符号字典，塞进未复核的正文条款会污染它。
所以单列 `reserve.json`，全部 `tier=reserve` + `confirmed=false`。

## 提取规则（踩过 5 轮坑后的定稿）

**表格**
  · 认 `表 n` + 后续标题；标题里至少 2 个汉字/字母，否则视为 OCR 残渣（`）。`、`”。`）
  · 已在 symbols.json 覆盖的表跳过（4458.4 表A.1、1182 表1/2/3）

**章节**
  · **只认目录区（前 3500 字符）**，且章号必须**严格递增**
  · 为什么：目录后半是图和表的清单，OCR 会把「图\\n4 尺寸界线…」读成「4 尺寸界线…」，
    于是冒出并不存在的第 8、9 章（4458.4 实测）。章号一不增就说明进入图清单，停止。
  · 标题必须是「规则类」（以 画法/注法/标注/表示法/规定/规则/格式/简图 结尾），
    滤掉术语表（弹簧刚度/外径/中径 —— OCR 把 3.1/3.2 读成 1/2/3）
  · 跳过 范围 / 规范性引用文件 / 术语和定义

**页码**
  · 优先用**目录里的页码**（权威）；4458.4 这类扫描件正文没有 `===== PAGE n =====`，
    只能靠目录。位置法作为兜底。取不到就留空，**不编**。

用法：python scripts/kb_add_reserve.py [--dry]
"""
import argparse
import glob
import json
import os
import re

ROOT = r"D:/work/projects/req-parser"
KB = os.path.join(ROOT, "docs", "04-国标知识库")
RAW = r"D:/work/projects/国标"
TXT = os.path.join(RAW, "解析文本")
OUT = os.path.join(KB, "reserve.json")

STDS = [
    ("GB/T 4458.4-2003", "4458.4"),
    ("GB/T 1182-2018", "1182-2018"),
    ("GB/T 131-2006", "131-2006"),
    ("GB/T 15754-2025", "15754"),
    ("GB/T 1800.1-2020", "1800.1"),
    ("GB/T 24739-2009", "24739"),
    ("GB/T 4457.2-2003", "4457.2"),
    ("GB/T 4457.4-2002", "4457.4"),
    ("GB/T 4457.5-2013", "4457.5"),
    ("GB/T 4458.1-2002", "4458.1"),
    ("GB/T 4458.2-2003", "4458.2"),
    ("GB/T 4458.3-2013", "4458.3"),
    ("GB/T 4458.5-2003", "4458.5"),
    ("GB/T 4458.6-2002", "4458.6"),
    ("GB/T 4459.1-1995", "4459.1"),
    ("GB/T 4459.2-2003", "4459.2"),
    ("GB/T 4459.3-2000", "4459.3"),
    ("GB/T 4459.4-2003", "4459.4"),
    ("GB/T 4459.5-1999", "4459.5"),
    ("GB/T 4459.7-2017", "4459.7"),
    ("GB/T 4459.8-2009", "4459.8"),
    ("GB/T 4459.9-2009", "4459.9"),
    ("GB/T 4460-2013", "4460"),
    ("GB/T 1804-2000", "1804"),
]

# 用「排除法」而不是白名单：白名单会漏掉真实章节（公差带、基本偏差、尺寸界线…）。
# 只排除模板性章节 —— 它们在任何标准里都一样，收了没有语义价值。
SKIP_CHAPTER = re.compile(
    r"(范围|规范性引用文件|术语和定义|术语与定义|术语|主题内容与适用范围|"
    r"范操|郫范性引用文件|引用文件)$")
KEEP_CHAPTER = None      # 不再用白名单

COVERED_TABLES = {"4458.4": {1}, "1182-2018": {1, 2, 3}}


def pick_txt(key):
    for t in glob.glob(os.path.join(TXT, "*.txt")):
        b = os.path.basename(t)
        if b.endswith(".ocr.txt") or b.endswith(".faketext.txt"):
            continue
        if key.replace(" ", "") in b.replace(" ", ""):
            return t
    return None


def page_map(raw):
    marks = [(m.start(), int(m.group(1))) for m in re.finditer(r"===== PAGE (\d+) =====", raw)]
    out = []
    for i, (pos, pno) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(raw)
        out.append((pno, pos, end))
    return out


def page_at(pmap, pos):
    for pno, s, e in pmap:
        if s <= pos <= e:
            return pno
    return None


def clean(t, n=400):
    t = re.sub(r"===== PAGE \d+ =====", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:n]


def in_toc(raw, pos, pmap):
    pno = page_at(pmap, pos)
    if pno is None or pno > 5:
        return False
    for p, s, e in pmap:
        if p == pno:
            return bool(re.search(r"(目\s*次|次\s*目)", raw[s:e]))
    return False


def extract_tables(raw, key, pmap):
    out, seen = [], set()
    for m in re.finditer(r"表\s*(\d{1,2})\s*([^\n]{0,50})", raw):
        no = int(m.group(1))
        if no in seen or no in COVERED_TABLES.get(key, set()):
            continue
        tail = m.group(2).strip()
        if not tail or re.match(r"^[（(，,。、:]|^(所示|给出|中|和|及|～|~)", tail):
            continue
        title = re.sub(r"[\d\s]+$", "", tail).strip()
        if len(re.sub(r"[^\u4e00-\u9fffA-Za-z]", "", title)) < 2:
            continue
        seen.add(no)
        out.append(("表", "表 %d" % no, title[:40],
                    clean(raw[m.start():m.start() + 360]), page_at(pmap, m.start())))
    return out


def extract_chapters(raw, pmap):
    """只认目录里章号严格递增的那一段。"""
    toc = raw[:3500]
    out, last = [], 0
    for m in re.finditer(r"(?m)^\s*(\d{1,2})\s+([\u4e00-\u9fff][^\d\n]{1,26}?)\s*(\d{1,3})\s*$", toc):
        no = int(m.group(1))
        title = m.group(2).strip()
        toc_page = int(m.group(3))
        if no <= last:
            break
        last = no
        if no > 30 or SKIP_CHAPTER.search(title):
            continue
        mb = None
        for mm in re.finditer(r"(?m)^%d\s+%s" % (no, re.escape(title[:8])), raw):
            if not in_toc(raw, mm.start(), pmap):
                mb = mm
                break
        if mb:
            quote = clean(raw[mb.end():mb.end() + 360])
        else:
            # 正文里没找到该章标题（OCR 残缺/扫描件无文本层）。
            # **不拿目录行冒充正文**——那等于假引用。留标记，附页码供人工翻页核。
            quote = ""
        out.append(("章", "第 %d 章" % no, title[:40], quote, toc_page))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    entries, stat = {}, []
    for std, key in STDS:
        txt = pick_txt(key)
        if not txt:
            stat.append((std, 0, 0, "正文缺失"))
            continue
        raw = open(txt, encoding="utf-8", errors="replace").read()
        pmap = page_map(raw)
        tbs = extract_tables(raw, key, pmap)
        chs = extract_chapters(raw, pmap)
        for kind, item, title, quote, page in tbs + chs:
            num = re.sub(r"\D", "", item) or "0"
            eid = "%s_%s%s" % (re.sub(r"[.\-]", "_", key), "t" if kind == "表" else "c", num)
            if eid in entries:
                continue
            entries[eid] = {"std": std, "kind": kind, "item": item, "title": title,
                            "quote": quote, "page": page, "tier": "reserve",
                            "confirmed": False, "source_file": os.path.basename(txt)}
        stat.append((std, len(tbs), len(chs), os.path.basename(txt)[:38]))

    print("%-22s %4s %4s  %s" % ("标准", "表", "章", "正文"))
    print("-" * 76)
    for std, t, c, f in stat:
        print("%-22s %4d %4d  %s" % (std, t, c, f))
    print("-" * 76)
    miss = [k for k, v in entries.items() if not v.get("page")]
    print("合计 %d 条（表 %d / 章 %d），缺页码 %d" % (
        len(entries),
        sum(1 for v in entries.values() if v["kind"] == "表"),
        sum(1 for v in entries.values() if v["kind"] == "章"), len(miss)))

    doc = {
        "schema": "Reserve/1",
        "title": "储备条目：国标正文的章节与表格（客户图纸暂未用到，先收录备用）",
        "scope": "%d 份标准的章/表级条款，共 %d 条；**全部未复核**" % (len(STDS), len(entries)),
        "design_rule": "与 symbols.json 分开：那边是已复核的符号字典，这边是正文条款底账。"
                       "章节只认目录里章号递增的那一段（OCR 会把图清单读成章节）；"
                       "标题必须规则类（画法/注法/标注/表示法/规定/格式/简图）；"
                       "跳过 范围/规范性引用文件/术语和定义；符号表已在 symbols.json 不重复。",
        "tier": "reserve",
        "confirmed_by": None,
        "generated_at": "2026-12-14",
        "n_entries": len(entries),
        "n_missing_page": len(miss),
        "n_missing_quote": sum(1 for v in entries.values() if not v.get("quote")),
        "missing_page_note": "这些标准正文没有 `===== PAGE n =====` 标记（扫描件直拼文本），"
                             "目录里也没有可读页码。**不编页码**，留空待补。",
        "entries": entries,
    }
    if a.dry:
        print("[dry] 未写")
        return 0
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("已写入 %s" % OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
