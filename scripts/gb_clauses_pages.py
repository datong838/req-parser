# -*- coding: utf-8 -*-
"""给 941 条条款补「所在页码」。

缺口：条款库现在只有条款号 + 正文，没有页码。引用时定位不到原文（要翻 PDF 找）。
原因：docx 版没有页码信息，我在切条款时只留了条款号。

做法：
  有 PAGE 标记的（17 份文本层 + 3 份 OCR）→ 按 ===== PAGE n ===== 分段，
  看条款标题落在哪一段，就记哪一页。
  无 PAGE 标记的（6 份 docx）→ page 留 null，标 page_note 说明原因。

不猜：找不到就 null，不编一个近似页。
"""
import json
import os
import re

TXT = r"D:/work/projects/国标/解析文本"
CL = r"D:/work/projects/req-parser/docs/04-国标知识库/clauses"
IDX = r"D:/work/projects/req-parser/docs/04-国标知识库/clauses_index.json"


def page_sections(path):
    """返回 [(page_no, text)]；无 PAGE 标记返回 []"""
    t = open(path, encoding="utf-8").read()
    if "===== PAGE" not in t:
        return []
    out, cur, buf = [], None, []
    for line in t.split("\n"):
        m = re.match(r"^===== PAGE (\d+) =====$", line)
        if m:
            if cur:
                out.append((cur, "\n".join(buf)))
            cur, buf = int(m.group(1)), []
        elif cur is not None:
            buf.append(line)
    if cur:
        out.append((cur, "\n".join(buf)))
    return out


def find_page(secs, clause):
    """用条款号+标题前 8 字定位所在页。两条证据都试，取先命中的。"""
    no, title = clause["no"], (clause["title"] or "")[:8]
    pats = []
    if title:
        pats.append(re.compile(r"^\s*%s\s+%s" % (re.escape(no), re.escape(title)), re.M))
        pats.append(re.compile(r"%s\s*%s" % (re.escape(no), re.escape(title))))
    pats.append(re.compile(r"^\s*%s\s+[^\n]{2,}" % re.escape(no), re.M))
    for pat in pats:
        for pno, text in secs:
            if pat.search(text):
                return pno
    return None


def main():
    idx = json.load(open(IDX, encoding="utf-8"))
    tot = hit = 0
    report = []
    for key, meta in idx["standards"].items():
        cp = os.path.join(CL, meta["file"])
        d = json.load(open(cp, encoding="utf-8"))
        src = os.path.join(TXT, d["source_text"])
        secs = page_sections(src) if os.path.exists(src) else []
        n_hit = 0
        for c in d["clauses"]:
            tot += 1
            if not secs:
                c["page"] = None
                c["page_note"] = "源文本是 docx，无页码信息"
                continue
            p = find_page(secs, c)
            c["page"] = p
            if p:
                hit += 1
                n_hit += 1
            else:
                c["page_note"] = "未在全文里定位到该条款号，需人工核"
        d["pages_available"] = bool(secs)
        json.dump(d, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        report.append((meta["std"], len(d["clauses"]), n_hit, bool(secs)))

    print("%-24s %5s %6s %s" % ("标准", "条款", "有页", "页码来源"))
    for std, n, h, ok in report:
        print("%-24s %5d %6d %s" % (std[:22], n, h, "PAGE 标记" if ok else "docx 无页码"))
    print("\n合计 %d 条，定位到页码 %d 条（%.0f%%）" % (tot, hit, hit / tot * 100))


if __name__ == "__main__":
    main()
