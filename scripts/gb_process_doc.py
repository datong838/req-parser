# -*- coding: utf-8 -*-
"""生成《解析过程执行说明》—— 每份资料是怎么被处理的、为什么这么处理。

用户要求：「台账记清全面资料的过程执行说明」。
台账（_台账.md）回答"能不能信"，这份回答"怎么来的"。

所有数字从 _index.json / _台账.json 取，叙述部分是固定文案（改动要留痕在脚本里）。
"""
import json
import os

D = r"D:/work/projects/国标/解析文本"
OUT = os.path.join(D, "_处理过程说明.md")

DECISION = """```
每份资料 →
  是 .docx？
  ├─ 是 → 解 zip 读 word/document.xml（不是识别，不会认错字）
  │        清噪声：汉字间空格、行首 6 位以上数字（条码/扫描批号）
  └─ 否（PDF）→ get_text()
        ├─ 汉字数 ≥ 200 → 真文本层，直解【首选】
        └─ 汉字数 < 200 → 假文本层（字体编码错乱，读出 `1 $-’!&’()@`）
              ├─ 同标准有 docx → 用 docx（docx_override）
              └─ 没有 docx   → OCR（PP-OCRv5_mobile @200dpi）
```

**关键：判定文本层真假看汉字数，不看字符数。**
实测 4458.2 / 4458.4 / 4458.5 有 2500~6500 字符但汉字 0 个 —— 只数字符数会被骗。
"""

PROBLEMS = [
    ("假文本层被当成可用",
     "4458.2 / 4458.4 / 4458.5 有 2500~6500 字符，`get_text()` 返回非空，但汉字 0 个 —— "
     "字体编码错乱，读出 `1 $-’!&’()*+,-./0`。",
     "判定口径改为「汉字数 < 200 即假」，这三份改用 docx。涉事 3 份。"),
    ("违反用户定下的取数顺序",
     "PDF 无文本层时，用户第 33 条要求「先看 word 版」，我直接跳到 OCR，"
     "4457.5 / 4459.2 / 4459.4 白跑了 42 页 OCR（其实有 docx）。",
     "已改 docx_override，原 OCR 留 .ocr.txt 作对照。"),
    ("乱码备份冒充 OCR",
     "假文本层那 3 份被 override 时，把乱码主文件改名成了 `.ocr.txt`，"
     "结果台账里 docx vs 「OCR」的重合率是 0.00 —— 实际是跟乱码比。",
     "已改名 `.faketext.txt` 隔离；台账比对时跳过汉字 <200 的备源，不算印证。"),
    ("OCR 模型太重",
     "PP-OCRv6_medium @300dpi = **63 秒/页**，240 页要 4.2 小时，不可用。",
     "换 PP-OCRv5_mobile @200dpi = **11.7 秒/页**，47 分钟跑完；"
     "质量对比（4457.5 p3）：medium 40 行 / mobile 43 行，正文均全对。"
     "瓶颈是模型规模不是分辨率。"),
    ("OCR 的条款号被版面打乱",
     "1182 / 131 / 15754 的 OCR 文本里，页码与表格内编号被当成条款号："
     "「1 第14章」「50 第10章」「0.1 中」「8 附录B…」。",
     "清掉 44 条（1182 由 148 → 104）。清理规则是启发式的，所以这 3 份标 low，"
     "并单独出核对包 `符号清点_待确认/low条款核对/`。"),
    ("docx 版本身有噪声",
     "汉字间被插空格（「中 华 人 民 共 和 国」）、页眉条码数字混入正文（「634053985」）。"
     "用户已声明「word 格式存在误差，以 PDF 为准」。",
     "清洗空格与行首数字。docx 的误差是格式噪声，OCR 的误差是认错字 —— "
     "能清洗的优先于会认错的。"),
    ("台账自比得到 1.00 假指标",
     "docx_override 的主源内容就是那份 docx，备源又拿 docx 比，6 份全 1.00/1.00。",
     "比对时跳过「内容与主源完全相同」的备源，改与 .ocr.txt 比。"),
]


def main():
    idx = json.load(open(os.path.join(D, "_index.json"), encoding="utf-8"))
    led = json.load(open(os.path.join(D, "_台账.json"), encoding="utf-8"))
    gmap = {r["file"]: r for r in led["records"]}

    L = ["# 解析过程执行说明", "",
         "> 台账（`_台账.md`）回答「这份文本能不能信」；本文件回答「它是怎么来的」。", ""]

    L += ["## 一、判定树", "", DECISION]

    L += ["## 二、总体情况", "",
          "| 项 | 值 |", "|---|---:|"]
    kinds = {}
    for v in idx.values():
        kinds[v["kind"]] = kinds.get(v["kind"], 0) + 1
    L.append("| 资料总数 | %d |" % len(idx))
    L.append("| 标准 PDF | %d |" % kinds.get("standard", 0))
    L.append("| word 版（docx） | %d |" % kinds.get("docx", 0))
    L.append("| 二手解读 | %d |" % kinds.get("commentary", 0))
    m = {}
    for v in idx.values():
        if v["kind"] == "standard":
            m[v.get("method", "?")] = m.get(v.get("method", "?"), 0) + 1
    L.append("| 其中直解（text_layer） | %d |" % m.get("text_layer", 0))
    L.append("| 其中 docx 替换 | %d |" % m.get("docx_override", 0))
    L.append("| 其中 OCR | %d |" % m.get("ocr", 0))
    L.append("| 台账分级 | A%d / B%d / C%d / D%d |" % tuple(
        led["distribution"][g] for g in "ABCD"))
    L.append("")

    L += ["## 三、23 份标准的执行路径", "",
          "| 标准 | 页 | 判定依据 | 采用方式 | 台账级 | 互校（对谁·术语重合） |",
          "|---|---:|---|---|---|---|"]
    for k, v in sorted(idx.items()):
        if v["kind"] != "standard":
            continue
        r = gmap.get(v["file"], {})
        why = {"text_layer": "汉字 %d，真文本层" % (v.get("text_layer_chars") or 0),
               "docx_override": "假文本层（汉字<200），有 docx",
               "ocr": "无文本层、无 docx，只能 OCR"}.get(v.get("method"), "—")
        if v.get("method") == "docx_override":
            why = "假文本层 → 用 docx"
        elif v.get("method") == "ocr":
            why = "无文本层 / 无 docx → OCR"
        ck = "—"
        for c in r.get("checks", []):
            if c["kind"] in ("docx", "ocr"):
                ck = "%s · %.2f" % (c["kind"], c["term_overlap"] or 0)
                break
        L.append("| %s | %s | %s | %s | **%s** | %s |" % (
            v.get("std", k[:22]),
            v.get("pages") or "—", why, v.get("method"), r.get("grade", "—"), ck))
    L.append("")

    L += ["## 四、遇到的问题与处置（7 条）", "",
          "| # | 问题 | 现象 | 处置 |", "|---:|---|---|---|"]
    for i, (a, b, c) in enumerate(PROBLEMS, 1):
        L.append("| %d | **%s** | %s | %s |" % (i, a, b, c))
    L.append("")

    L += ["## 五、没有做的事", "",
          "| 项 | 原因 |", "|---|---|",
          "| 1182 / 131 / 15754 的条款号逐条核实 | OCR 版面被打乱，规则清理会误删漏删；"
          "已出核对包 `符号清点_待确认/low条款核对/`（146 条，逐条带 S0~S4 标记） |",
          "| 16 份二手解读进结果库 | 目录标题含「碳中和路径」「元宇宙」「量子计算兼容性研究」，"
          "是 AI 批量生成的水文，标 `reliability: low` 留过程目录 |",
          "| 条款库补页码 | docx 版没有页码，只有条款号；PDF 有页但页码在切分时丢失。"
          "**已知缺陷，未掩盖** |",
          ""]
    open(OUT, "w", encoding="utf-8").write("\n".join(L))
    print("写入", OUT)


if __name__ == "__main__":
    main()
