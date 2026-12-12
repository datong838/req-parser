# -*- coding: utf-8 -*-
"""GB/T 4459.1-1995 表A1「标准螺纹的标记」→ 结构化 JSON。

两个源，各取所长，逐字段留痕：
  类别名   —— 用 PDF 文本层。OCR 不可用：类别列是**跨行合并单元格**，
              横线从字中间穿过，实测读出「螺纹 / 形螺纹 / 难螺纹 / 密封的 纹」。
  标准号 / 代号 / 示例 —— 用分格 600dpi OCR。文本层在这几列会把两列缝在一起
              （`M20×2LH—6H/普通螺纹粗牙不注螺距`）。

本文件里的映射表是**人工整理**（把 OCR 行 r1~r11 对应到 10 个螺纹类别），
所以每条都带 `raw_ocr_rows`（OCR 原始行号）+ `text_layer_evidence`（文本层原句），
可逐条回查；`confirmed: false` 直到人工复核。

已知问题（不掩盖）：
  - Rc（圆锥内螺纹）在图上与其它行合并，OCR 被切成 r9/r10 两行，示例列读成 `o1I.`
    → 该条示例以文本层的 `Rc1½` 为准，并标 `ocr_failed: true`
  - 分数符号 ½ 在部分格被读成 `1/½` 或 `//`，保留原文不改写
"""
import json
import os
import re

RAW = r"D:/work/projects/req-parser/docs/04-国标知识库/tables/thread_marks_raw.json"
PDF_TEXT = r"D:/work/projects/国标/解析文本/GBT_4459.1-1995_机械制图_螺纹及螺纹紧固件表示法.txt"
OUT = r"D:/work/projects/req-parser/docs/04-国标知识库/tables/thread_marks.json"

# 人工映射：OCR 行号 → 螺纹类别（类别名以文本层为准）
MAP = [
    dict(code="M",   cn="普通螺纹",               std="GB 197—81",        rows=[1]),
    dict(code="S",   cn="小螺纹",                 std="GB/T 15054.4—94",  rows=[2]),
    dict(code="Tr",  cn="梯形螺纹",               std="GB 5796.4—86",     rows=[3]),
    dict(code="B",   cn="锯齿形螺纹",             std="GB/T 13576—92",    rows=[4]),
    dict(code="ZM",  cn="米制锥螺纹",             std="GB/T 1415—92",     rows=[5]),
    dict(code="NPT", cn="60°圆锥管螺纹",          std="GB/T 12716—91",    rows=[6]),
    dict(code="G",   cn="非螺纹密封的管螺纹",     std="GB 7307—87",       rows=[7]),
    dict(code="R",   cn="圆锥外螺纹（用螺纹密封）", std="GB 7306—87",     rows=[8]),
    dict(code="Rc",  cn="圆锥内螺纹（用螺纹密封）", std="GB 7306—87",     rows=[9, 10],
         ocr_failed=True),
    dict(code="Rp",  cn="圆柱内螺纹（用螺纹密封）", std="GB 7306—87",     rows=[11]),
]


def clean(s):
    if not s:
        return ""
    s = re.sub(r"\s+", " ", s).strip()
    # OCR 会把小数点后断开（"S1. 2" → "S1.2"）；只修数字与点之间的空格，不动词间空格
    s = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", s)
    return s


def main():
    raw = json.load(open(RAW, encoding="utf-8"))
    by_row = {r["row"]: r["cells"] for r in raw["rows"]}
    tl = open(PDF_TEXT, encoding="utf-8").read() if os.path.exists(PDF_TEXT) else ""

    out = {}
    for m in MAP:
        cells = []
        for r in m["rows"]:
            if r in by_row:
                cells.append(by_row[r])
        # 列序：0 类别 1 标准号 2 代号 3 标记示例 4 副标记示例 5 附注
        std = clean(" ".join(c[1] for c in cells if len(c) > 1 and c[1]))
        code_ocr = clean(" ".join(c[2] for c in cells if len(c) > 2 and c[2]))
        ex = clean(" ".join(c[3] for c in cells if len(c) > 3 and c[3]))
        ex2 = clean(" ".join(c[4] for c in cells if len(c) > 4 and c[4]))
        note = clean(" ".join(c[5] for c in cells if len(c) > 5 and c[5]))

        # 类别名以文本层为准：在文本层里找「类别名」出现处，取其后 200 字作为证据
        ev = ""
        if tl and m["cn"] in tl:
            i = tl.find(m["cn"])
            ev = clean(tl[i:i + 160])

        entry = {
            "code": m["code"],
            "cn_name": m["cn"],
            "std": m["std"],
            "code_ocr": code_ocr or None,
            "example": ex or None,
            "example_pair": ex2 or None,
            "note": note or None,
            "source": {
                "category": "text_layer",
                "std_ocr": "ocr" if std else None,
                "example": "ocr" if ex else None,
            },
            "text_layer_evidence": ev or None,
            "raw_ocr_rows": m["rows"],
            "confirmed": False,
        }
        if m.get("ocr_failed"):
            entry["ocr_failed"] = True
            # 两源都不可靠时不填示例：OCR 读成 `o1I.`，文本层读成 `Re1?1??`（c→e、½→14）
            entry["example"] = None
            entry["example_pair"] = None
            entry["ocr_failed_note"] = ("该行与上下行共用合并单元格，分格 OCR 被切成两半，示例列读成 `o1I.`；"
                                        "文本层同样不可靠（`Rc` 读成 `Re`、`½` 读成 `14`）。"
                                        "两源都不采信，示例**留空待人工核对 p15**，不编造。")
        out[m["code"]] = entry

    data = {
        "schema": "ThreadMarks/1",
        "std": "GB/T 4459.1-1995",
        "table": "表A1 标准螺纹的标记",
        "page": 15,
        "method": "600dpi 分格 OCR（类别+标准号+代号+示例）+ 文本层（类别名，因合并单元格 OCR 会切字）",
        "count": len(out),
        "codes": [m["code"] for m in MAP],
        "usages": ("图纸上看到 `M10` / `Tr40×7` / `G1/2` / `Rc1½` 时，按 code 反查类别；"
                   "副标记示例形如 `M20×2LH—6H/6g` 表示内/外螺纹配合。"),
        "marks": out,
        "confirmed": False,
    }
    json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("写入", OUT, "共", len(out), "条")
    for k, v in out.items():
        print("  %-4s %-22s %-18s %s" % (k, v["cn_name"], v["std"],
                                          (v["example"] or "")[:36]))


if __name__ == "__main__":
    main()
