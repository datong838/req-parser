# -*- coding: utf-8 -*-
"""条款库兜底：**页级索引**。

背景：条款级切分对 9 份标准不可靠（v1 重复率 15~65%，v2 用版面信息更差）。
原因是源文件本身没结构：
  - 扫描件 PDF 的 get_text("dict") 返回空（纯图片页，没有 span，拿不到字号）
  - docx 是从扫描件转的，标题样式大部分丢了（只有 4458.4 有 34 个 outlineLvl）

但**页码是 PDF 原生的，永远准**。所以对切不准的标准，退到页级：
  每页一条 {page, 起始行, 该页出现的条款号列表, 字符数}
查「哪一页讲什么」照样能查，只是粒度粗一点 —— 粗但对，好过细而错。

条款级（499 条可用）与页级索引并存，各自标 method。
"""
import json
import os
import re

import pymupdf

TXT = r"D:/work/projects/国标/解析文本"
STD_DIR = r"D:/work/projects/国标"
OUT = r"D:/work/projects/req-parser/docs/04-国标知识库/pages"

RE_SUB = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3})\s+[\u4e00-\u9fff（(〔]")


def sections(path):
    t = open(path, encoding="utf-8").read()
    if "===== PAGE" not in t:
        return []
    out, cur, buf = [], None, []
    for line in t.split("\n"):
        m = re.match(r"^===== PAGE (\d+) =====$", line)
        if m:
            if cur:
                out.append((cur, buf))
            cur, buf = int(m.group(1)), []
        elif cur is not None:
            buf.append(line)
    if cur:
        out.append((cur, buf))
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    idx = json.load(open(os.path.join(TXT, "_index.json"), encoding="utf-8"))
    rep = []
    for k, v in idx.items():
        if v.get("kind") != "standard":
            continue
        m_no = re.search(r"(\d{3,5}(?:\.\d)?)\s*[-—]?\s*(\d{4})?", k)
        std = "GB/T %s-%s" % (m_no.group(1), m_no.group(2)) if (m_no and m_no.group(2)) else k
        p = os.path.join(TXT, v["file"])
        if not os.path.exists(p):
            continue
        secs = sections(p)
        if not secs:
            # docx：无页标记，退到「按章节」——用解析文本里的章标题切
            t = open(p, encoding="utf-8").read()
            chunks, cur = [], None
            for line in t.split("\n"):
                s = line.strip()
                m = re.match(r"^(附录\s*[A-Z]|\d{1,2})\s+([\u4e00-\u9fff（(〔].{1,30})$", s)
                if m:
                    if cur:
                        chunks.append(cur)
                    cur = {"no": m.group(1).replace(" ", ""), "title": m.group(2),
                           "lines": []}
                elif cur is not None:
                    cur["lines"].append(s)
            if cur:
                chunks.append(cur)
            recs = [{"page": None, "section": c["no"], "title": c["title"],
                     "chars": sum(len(x) for x in c["lines"]),
                     "clauses_on_page": [m.group(1) for x in c["lines"]
                                         if (m := RE_SUB.match(x))]}
                    for c in chunks]
            method = "section"
        else:
            recs = []
            for pno, lines in secs:
                body = [x.strip() for x in lines if x.strip()]
                # 首行常是页眉（GB/T1182—2018）或纯图注，跳过它们取正文首行
                pick = next((x for x in body
                             if not re.match(r"^GB/?T?\s*[\d.]+", x)
                             and len(x) > 4), "")
                recs.append({
                    "page": pno,
                    "title": pick[:40],
                    "chars": sum(len(x) for x in body),
                    "clauses_on_page": [m.group(1) for x in body if (m := RE_SUB.match(x))],
                })
            method = "page"

        d = {"std": std, "method": method, "count": len(recs), "records": recs,
             "note": "页级索引：页码来自 PDF 原生页序，可靠；粒度比条款级粗"}
        fn = re.sub(r"[^\d]+", "", std.replace("GB/T", "")) or k[:10]
        json.dump(d, open(os.path.join(OUT, fn + ".json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        rep.append((std, method, len(recs), sum(r["chars"] for r in recs)))

    json.dump({"count": len(rep), "total_records": sum(r[2] for r in rep),
               "standards": [{"std": a, "method": b, "records": c, "chars": d}
                             for a, b, c, d in rep]},
              open(os.path.join(OUT, "_index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print("%-26s %-8s %5s %8s" % ("标准", "粒度", "条", "字符"))
    for std, m, n, c in rep:
        print("%-26s %-8s %5d %8d" % (std[:24], m, n, c))
    print("\n合计 %d 份 / %d 条页级记录" % (len(rep), sum(r[2] for r in rep)))


if __name__ == "__main__":
    main()
