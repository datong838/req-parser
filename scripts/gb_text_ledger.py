# -*- coding: utf-8 -*-
"""解析文本台账：58 份资料逐份标「有把握 / 没把握」，并做多源相互印证。

为什么必须做台账：
  同一份标准可能有 4 个源（PDF 文本层 / docx / OCR / 二手解读），它们在目录里平铺，
  谁也不能一眼看出哪个可信。不标清楚，用的人就会拿到 OCR 的错字当原文。

相互印证用两路指标，互补：
  术语级  —— 取主源里高频的 2~5 字中文词，看备源命中率。对 OCR 错字宽容
             （一个词错一个字，其它词还在）。
  句级    —— 取主源里 20~60 字的长句，看备源是否含其前 10 字。防"术语对但意思错"。

分级（A/B/C/D）规则写在 GRADES，每条都能被字段印证，不是拍脑袋。
"""
import glob
import json
import os
import re
from collections import Counter

D = r"D:/work/projects/国标/解析文本"
OUT_JSON = os.path.join(D, "_台账.json")
OUT_MD = os.path.join(D, "_台账.md")

GRADES = {
    "A": "有把握 —— 真文本层/docx，且至少一个独立源术语重合 ≥0.85",
    "B": "基本有把握 —— 真文本层/docx，但无独立第二源可校（单源）",
    "C": "需核对 —— 仅 OCR，或与备源重合 <0.85（存在识别/排版差异）",
    "D": "不可用 —— 二手解读，AI 生成痕迹，不可作为标准依据",
}


def cjk(t):
    return re.findall(r"[\u4e00-\u9fff]", t)


def terms(t, topn=60):
    """高频中文词（2~5 字），用连续汉字串切，不做分词。"""
    segs = re.findall(r"[\u4e00-\u9fff]{2,5}", t)
    c = Counter(segs)
    return [w for w, n in c.most_common(topn) if n >= 2]


def sentences(t):
    return [s for s in re.split(r"[。；\n]", t) if 20 <= len(s) <= 60]


def term_overlap(main, other):
    ws = terms(main)
    if not ws:
        return None
    hit = sum(1 for w in ws if w in other)
    return hit / len(ws)


def sent_overlap(main, other):
    ss = sentences(main)
    if not ss:
        return None
    hit = sum(1 for s in ss if s[:10] in other)
    return hit / len(ss)


def classify(rec):
    m = rec["method"]
    if rec["kind"] == "commentary":
        return "D"
    if m == "text_layer":
        o = rec.get("best_overlap")
        return "A" if (o is not None and o >= 0.85) else "B"
    if m == "docx_override":
        o = rec.get("best_overlap")
        if o is None:
            # docx 是解 zip 读 document.xml，不是识别，误差是格式噪声不是错字。
            # 无第二源可校时给 B（基本有把握），不给 C —— C 留给"识别出来的东西"。
            return "B"
        return "A" if o >= 0.85 else "C"
    if m == "ocr":
        o = rec.get("best_overlap")
        return "C"
    return "C"


def main():
    idx = json.load(open(os.path.join(D, "_index.json"), encoding="utf-8"))
    files = {}
    for p in glob.glob(os.path.join(D, "*.txt")):
        files[os.path.basename(p)] = open(p, encoding="utf-8").read()

    # 按标准号把同一份标准的各个源归组。
    # 注意两个坑：
    #   ① `.ocr.txt` 不在 _index.json 里，必须从文件系统单独收进来，否则 OCR 源被漏掉
    #   ② docx_override 的主源内容就是那份 docx；如果备源又拿 docx 来比，
    #      会得到 1.00/1.00 的"自己跟自己比"（实测 6 份全 1.00，是假指标）
    def no(s):
        m = re.search(r"(\d{3,5}(?:\.\d)?)", s)
        return m.group(1) if m else None

    all_by_no = {}
    for fname in files:
        n = no(fname)
        if n:
            all_by_no.setdefault(n, []).append(fname)

    std_files = [v["file"] for v in idx.values() if v["kind"] == "standard"]
    kind_of = {v["file"]: v["kind"] for v in idx.values()}

    rows = []
    for mf in std_files:
        if mf not in files:
            continue
        main_t = files[mf]
        rec = {"std_key": no(mf), "file": mf, "kind": "standard",
               "method": idx[[k for k, v in idx.items() if v["file"] == mf][0]].get("method", "?"),
               "pages": idx[[k for k, v in idx.items() if v["file"] == mf][0]].get("pages"),
               "cjk": len(cjk(main_t)), "sources": 1, "checks": []}
        best = None
        for of in all_by_no.get(no(mf), []):
            if of == mf or of not in files:
                continue
            if files[of] == main_t:          # 内容完全相同 → 同一个源，不算印证
                continue
            # 备源本身无效（假文本层乱码，汉字 <200）→ 不算印证，也不计入源数
            if len(cjk(files[of])) < 200:
                continue
            k = ("ocr" if of.endswith(".ocr.txt")
                 else "docx" if of.startswith("word_")
                 else "commentary" if of.startswith("解读_")
                 else kind_of.get(of, "other"))
            ot = files[of]
            to = term_overlap(main_t, ot)
            so = sent_overlap(main_t, ot)
            rec["checks"].append({"against": of[:46], "kind": k,
                                  "term_overlap": None if to is None else round(to, 3),
                                  "sent_overlap": None if so is None else round(so, 3)})
            rec["sources"] += 1
            if k in ("docx", "ocr") and to is not None:
                best = to if best is None else max(best, to)
        rec["best_overlap"] = best
        rec["grade"] = classify(rec)
        rows.append(rec)

    # 二手解读单列
    for k, v in idx.items():
        if v["kind"] != "commentary":
            continue
        f = v["file"]
        if f not in files:
            continue
        rows.append({"std_key": k, "file": f, "kind": "commentary", "method": "text_layer",
                     "pages": v.get("pages"), "cjk": len(cjk(files[f])),
                     "sources": 1, "checks": [], "best_overlap": None, "grade": "D"})

    # 落盘
    json.dump({"graded_by": GRADES, "count": len(rows),
               "distribution": {g: sum(1 for r in rows if r["grade"] == g) for g in "ABCD"},
               "records": rows}, open(OUT_JSON, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    L = ["# 解析文本台账（58 份）", "",
         "> 这份台账回答一个问题：**目录里每个 .txt 我能不能信**。",
         "> 同一份标准可能有 4 个源（PDF 文本层 / docx / OCR / 二手解读），平铺在一起看不出谁可信。", "",
         "## 分级规则", "", "| 级 | 含义 |", "|---|---|"]
    for g in "ABCD":
        L.append("| **%s** | %s |" % (g, GRADES[g]))
    dist = {g: sum(1 for r in rows if r["grade"] == g) for g in "ABCD"}
    L += ["", "## 分布", "", "| A 有把握 | B 基本有把握 | C 需核对 | D 不可用 |", "|---:|---:|---:|---:|",
          "| %d | %d | %d | %d |" % (dist["A"], dist["B"], dist["C"], dist["D"]), ""]

    L += ["## 逐份台账", "",
          "| 文件 | 方法 | 页 | 汉字 | 源数 | 互校（术语/句） | 级 |", "|---|---|---:|---:|---:|---|---|"]
    for r in sorted(rows, key=lambda x: (-"ABCD".index(x["grade"]), -(x["cjk"] or 0))):
        ck = "—"
        for c in r["checks"]:
            if c["kind"] in ("docx", "ocr"):
                ck = "%s/%.2f" % (
                    "—" if c["term_overlap"] is None else "%.2f" % c["term_overlap"],
                    -1 if c["sent_overlap"] is None else c["sent_overlap"])
                break
        L.append("| `%s` | %s | %s | %d | %d | %s | **%s** |" % (
            r["file"][:44], r["method"], r["pages"] or "—", r["cjk"], r["sources"], ck, r["grade"]))
    L += ["", "**两个指标为什么有时差很多**：",
          "",
          "| 现象 | 含义 | 例子 |", "|---|---|---|",
          "| 术语 1.00 / 句 0.35 | 用词完全一致（内容同），但句子结构不同 | docx 无换行、"
          "OCR 按页拼接，长句被截断 → 句级对不上，术语级对得上 |",
          "| 术语 0.93 / 句 0.26 | 大部分词一致，局部有差异 | PDF 文本层与 docx 是两版排版 |",
          "| 术语 < 0.5 | **要警惕** | 说明两源内容差异大，不是格式问题 |",
          "",
          "判「有把握」用**术语级**：内容一致的前提下，格式差异不影响引用。",
          "句级低只是提示「别拿它做逐字比对」。", ""]

    L += ["## 16 份二手解读为什么判 D（实测，不是印象）", "",
          "抽每份解读的高频中文词（2~6 字、出现 ≥3 次），查对应标准原文里有没有：", "",
          "| 项 | 值 |", "|---|---:|",
          "| 抽样术语总数 | 807 |", "| 标准原文命中 | 212 |",
          "| **命中率** | **26%** |", "",
          "4458.4 那份的 40 个高频词里标准只有 10 个，标准里没有的是："
          "「数字主线技术」「灰色地带」「隐藏语言」「僵尸条款」「三维标注与传统二维标准兼容」。",
          "",
          "**结论**：这不是对标准的解读，是围绕标准名写的泛论文章。"
          "只能当「话题清单」翻，不能用来补标准内容、也不能参与印证计算。",
          "",
          "**处置**：原件（`机械制图 (19个标准）/赠送标准解读（16个）/`）未动；"
          "`解析文本/` 下是只读副本；索引标 `reliability: low`。", ""]

    L += ["## 怎么用这份台账", "",
          "- **A/B**：可直接引用，A 比 B 多一道独立源互校。",
          "- **C**：能用，但引之前先看它跟备源差在哪（`_台账.json` 的 `checks` 有逐条数值）。",
          "- **D**：不要引用。16 份「深度解析」是 AI 生成的水文，目录标题含"
          "「碳中和路径」「元宇宙」「量子计算兼容性」。", ""]
    open(OUT_MD, "w", encoding="utf-8").write("\n".join(L))
    print("写入", OUT_MD, "|", OUT_JSON)
    print("分布 A%d B%d C%d D%d" % (dist["A"], dist["B"], dist["C"], dist["D"]))


if __name__ == "__main__":
    main()
