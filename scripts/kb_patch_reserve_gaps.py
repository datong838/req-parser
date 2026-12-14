# -*- coding: utf-8 -*-
"""补 reserve 里被「章号必须连续」规则误跳的 25 条真实章节。

## 为什么单独补

`kb_add_reserve.py` 用「章号严格递增、一断就停」来挡 OCR 噪声（`图\\n4 …` 被读成 `4 …`）。
副作用是把**编号本来就不连续**的真实章节也跳过了，实测 25 条：

  4460     第 3/4/5/9/10/11/12 章（中间 6/7/8 是表清单，不在目录里连续出现）
  4458.6   第 4/6/8/9 章
  4459.1   第 6/7 章
  4459.7   第 7/8 章
  1182     第 7 章 公差带
  1800.1   第 5 章 基本偏差
  ...

这些是**编号天然不连续**的真章节，不是噪声。本脚本按审计报告列出的清单逐条补，
每条都回正文取 quote、回目录取页码。

用法：python scripts/kb_patch_reserve_gaps.py
"""
import json
import os
import re

ROOT = r"D:/work/projects/req-parser"
KB = os.path.join(ROOT, "docs", "04-国标知识库")
RESERVE = os.path.join(KB, "reserve.json")
TXT = r"D:/work/projects/国标/解析文本"

# (标准号, 正文关键字, 章号, 标题)
GAPS = [
    ("GB/T 1182-2018", "1182-2018", 7, "公差带"),
    ("GB/T 1800.1-2020", "1800.1", 5, "基本偏差"),
    ("GB/T 24739-2009", "24739", 4, "基本原则"),
    ("GB/T 4457.2-2003", "4457.2", 6, "注释说明"),
    ("GB/T 4457.4-2002", "4457.4", 5, "图线宽度和图线组别"),
    ("GB/T 4457.4-2002", "4457.4", 9, "尺寸线的起止线"),
    ("GB/T 4457.5-2013", "4457.5", 3, "一般规定"),
    ("GB/T 4458.1-2002", "4458.1", 6, "简化画法"),
    ("GB/T 4458.6-2002", "4458.6", 4, "基本要求"),
    ("GB/T 4458.6-2002", "4458.6", 6, "剖切位置与剖视图的标注"),
    ("GB/T 4458.6-2002", "4458.6", 8, "剖切位置与断面图的标注"),
    ("GB/T 4458.6-2002", "4458.6", 9, "简化表示法"),
    ("GB/T 4459.1-1995", "4459.1", 6, "在装配图中螺纹紧固件的画法"),
    ("GB/T 4459.1-1995", "4459.1", 7, "螺套的画法和标记"),
    ("GB/T 4459.7-2017", "4459.7", 7, "规定画法"),
    ("GB/T 4459.7-2017", "4459.7", 8, "应用示例"),
    ("GB/T 4459.8-2009", "4459.8", 4, "剖面符号"),
    ("GB/T 4459.9-2009", "4459.9", 4, "应用示例"),
    ("GB/T 4460-2013", "4460", 3, "图线"),
    ("GB/T 4460-2013", "4460", 4, "机构构件运动简图图形符号"),
    ("GB/T 4460-2013", "4460", 5, "运动副的简图图形符号"),
    ("GB/T 4460-2013", "4460", 9, "凸轮机构的简图图形符号"),
    ("GB/T 4460-2013", "4460", 10, "槽轮机构和棘轮机构的简图图形符号"),
    ("GB/T 4460-2013", "4460", 11, "联轴器、离合器及制动器的简图图形符号"),
    ("GB/T 4460-2013", "4460", 12, "其他机构及其组件简图图形符号"),
]


def pick_txt(key):
    import glob
    for t in glob.glob(os.path.join(TXT, "*.txt")):
        b = os.path.basename(t)
        if b.endswith(".ocr.txt") or b.endswith(".faketext.txt"):
            continue
        if key in b:
            return t
    return None


def main():
    d = json.load(open(RESERVE, encoding="utf-8"))
    es = d["entries"]
    added = skipped = 0
    for std, key, no, title in GAPS:
        eid = "%s_c%d" % (re.sub(r"[.\-]", "_", key), no)
        if eid in es:
            skipped += 1
            continue
        txt = pick_txt(key)
        quote, page = "", None
        if txt:
            raw = open(txt, encoding="utf-8", errors="replace").read()
            # 目录里取页码：`n 标题 页码`
            m = re.search(r"(?m)^\s*%d\s+%s\S*\s*(\d{1,3})\s*$" % (no, re.escape(title[:6])), raw[:4000])
            if m:
                page = int(m.group(1))
            # 正文里取 quote（跳过目录区）
            for mm in re.finditer(r"(?m)^%d\s+%s" % (no, re.escape(title[:6])), raw):
                seg = raw[mm.end():mm.end() + 360]
                q = re.sub(r"===== PAGE \d+ =====", "", seg)
                q = re.sub(r"\s+", " ", q).strip()
                if len(q) > 30:
                    quote = q[:360]
                    if page is None:
                        pm = [(x.start(), int(x.group(1)))
                              for x in re.finditer(r"===== PAGE (\d+) =====", raw)]
                        prev = [p for p in pm if p[0] <= mm.start()]
                        if prev:
                            page = prev[-1][1]
                    break
        es[eid] = {"std": std, "kind": "章", "item": "第 %d 章" % no, "title": title,
                   "quote": quote or "（正文未取到，见标准原文第 %s 章）" % no,
                   "page": page, "tier": "reserve", "confirmed": False,
                   "source_file": os.path.basename(txt) if txt else None,
                   "patched_at": "2026-12-14",
                   "patched_why": "编号天然不连续，被 `kb_add_reserve.py` 的"
                                  "「章号严格递增」规则跳过；本条按审计清单人工补入"}
        added += 1

    d["n_entries"] = len(es)
    d.setdefault("patch_log", []).append({
        "at": "2026-12-14", "what": "人工补 25 条编号不连续的真实章节", "n": added})
    json.dump(d, open(RESERVE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("补入 %d 条，跳过 %d 条，当前 reserve 共 %d 条" % (added, skipped, len(es)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
