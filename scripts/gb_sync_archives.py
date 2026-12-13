# -*- coding: utf-8 -*-
"""把 23 个规约「取证包」的页号同步到人工复核后的值。

背景：用户 2026-12-13 逐条核了 37 条规约的页号（✅13/⚠️7/❌17），我已改 conventions.json，
但**档案（取证包）没跟着改** —— 档案里还写着旧页，用户点进去看的是前言页。
这正是 N01 那个问题的同类：改了一处，漏了另一处。

只处理规约档案（有 img/<code>_pN.png 引用的），符号档案跳过。
保留：要点（人工归纳的那句）、条款号按新值、标准/PDF 不动。
重做：页号、页图、每页原文。
"""
import glob
import json
import os
import re

import pymupdf

ARCH = r"D:/work/projects/国标/符号清点_待确认"
TXT = r"D:/work/projects/国标/解析文本"
LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"


def load_pages(no):
    """按标准号找解析文本，返回 {page: text}"""
    idx = json.load(open(os.path.join(TXT, "_index.json"), encoding="utf-8"))
    for k, v in idx.items():
        if v.get("kind") != "standard" or no not in k:
            continue
        p = os.path.join(TXT, v["file"])
        if not os.path.exists(p):
            continue
        t = open(p, encoding="utf-8").read()
        pm, cur, buf = {}, None, []
        for line in t.split("\n"):
            m = re.match(r"^===== PAGE (\d+) =====$", line)
            if m:
                if cur:
                    pm[cur] = "\n".join(buf)
                cur, buf = int(m.group(1)), []
            elif cur:
                buf.append(line)
        if cur:
            pm[cur] = "\n".join(buf)
        return pm
    return {}


def main():
    con = json.load(open(os.path.join(LIB, "conventions.json"), encoding="utf-8"))
    E = {e["code"]: e for e in con["entries"].values()}

    fixed, skipped = [], []
    for md in sorted(glob.glob(os.path.join(ARCH, "*", "*.md"))):
        base = os.path.basename(md)
        m = re.match(r"^([A-Z]\d{2})_", base)
        if not m:
            continue
        code = m.group(1)
        t = open(md, encoding="utf-8").read()
        # 只处理规约档案：正文里有 img/<code>_pN.png
        if not re.search(r"img/%s_p\d+\.png" % code, t):
            skipped.append(base)
            continue
        ent = E.get(code)
        if not ent:
            skipped.append(base)
            continue
        d = os.path.dirname(md)
        pdfs = glob.glob(os.path.join(d, "*.pdf"))
        if not pdfs:
            skipped.append(base)
            continue
        pdf = pdfs[0]
        new_pages = ent["pages"]
        no = re.search(r"(\d{3,5}(?:\.\d)?)", os.path.basename(pdf))

        # 旧页 → 删旧图
        old_pages = [int(x) for x in re.findall(r"img/%s_p(\d+)\.png" % code, t)]
        doc = pymupdf.open(pdf)
        img_dir = os.path.join(d, "img")
        os.makedirs(img_dir, exist_ok=True)
        for p in old_pages:
            if p not in new_pages:
                f = os.path.join(img_dir, "%s_p%d.png" % (code, p))
                if os.path.exists(f):
                    os.remove(f)
        for p in new_pages:
            if p <= doc.page_count:
                doc[p - 1].get_pixmap(dpi=150).save(
                    os.path.join(img_dir, "%s_p%d.png" % (code, p)))

        # 正文字面
        pm = load_pages(no.group(1)) if no else {}
        method = "text_layer" if pm else "ocr"
        method_cn = "文本层直解（`get_text`）" if pm else "OCR（无文本层，识别的）"

        # 保留「要点」段
        keep = ""
        mm = re.search(r"## 二、要点[^\n]*\n+(.*?)\n*\*\*依据\*\*", t, re.S)
        if mm:
            keep = mm.group(1).strip()

        L = ["# %s · %s" % (code, ent["title"]), "",
             "> ⚠ **待你确认。** 机器只给整页图与该页原文，**要点是从条款文字归纳的，不是读图写的**。",
             "> 2026-12-13 修正：页号按你的逐条复核结果更新（原值是「档案条款引用页」，"
             "把前言页算成了正文起点）。", "",
             "## 一、定位", "", "| 项 | 值 |", "|---|---|",
             "| 标准 | %s |" % ent["std"],
             "| 条款 | `%s` |" % (ent.get("clause") or "—"),
             "| PDF | [`%s`](%s) |" % (os.path.basename(pdf), os.path.basename(pdf).replace(" ", "%20")),
             "| 页 | **p%s**（物理页） |" % "-".join(map(str, new_pages)),
             "| 提取方式 | %s |" % method_cn, ""]
        for p in new_pages:
            L.append("![p%d](img/%s_p%d.png)" % (p, code, p))
        L += ["", "## 二、要点（**从条款文字归纳**，非读图）", ""]
        L += [keep or "> （原文见下）", ""]
        L += ["**依据**：`%s` ／ 原文见下。" % (ent.get("clause") or "—"), ""]
        for p in new_pages:
            L += ["### p%d 原文（%s）" % (p, method), "", "```text",
                  (pm.get(p, "") or "（该页无文本）").strip(), "```", ""]
        L += ["## 三、待确认", "",
              "- [ ] 页 p%s 是否覆盖了「%s」全部内容" % ("-".join(map(str, new_pages)), ent["title"]),
              "- [ ] 要点那一句归纳是否准确", ""]
        open(md, "w", encoding="utf-8").write("\n".join(L))
        fixed.append((code, new_pages))

    print("重建 %d 个规约档案：" % len(fixed))
    for c, p in fixed:
        print("  %-4s p%s" % (c, ",".join(map(str, p))))
    print("\n跳过 %d 个（符号档案 / 无 PDF / 无条目）：%s" % (len(skipped), skipped[:6]))


if __name__ == "__main__":
    main()
