# -*- coding: utf-8 -*-
"""国标目录下的**全部**文档 → 可读文本（三类一起做，不分批）。

之前只做了根目录 23 份标准 PDF，漏掉两类：
  ① 机械制图 (19个标准）/赠送：word格式…/  19 个 docx  —— 全部有 2500~7200 字文字层
  ② 机械制图 (19个标准）/赠送标准解读（16个）/  16 份「深度解析」PDF —— 每份 99 页、约 2 万字，全有文本层

取数纪律（用户定的，之前违反了）：
  PDF 有文本层      → get_text，**不要 OCR**
  PDF 无文本层      → 先看 word 版，word 也没有才 OCR
  docx              → 直接解 zip 读 document.xml（不是识别，不会认错字）
  符号形状          → 见 symbols.json（图形符号没有字符，OCR 范畴不适用）

docx 的已知噪声（用户已声明「word格式存在误差，以PDF为准」）：
  - 汉字之间被插入空格：「中 华 人 民 共 和 国」
  - 页眉/条码数字混入正文开头：「424474440612ICS 01.100.20」
  这两类在 clean() 里处理，但不追求完美——文档本体的段落是准的。
"""
import glob
import json
import os
import re
import zipfile

import pymupdf

STD_DIR = r"D:/work/projects/国标"
SUB = os.path.join(STD_DIR, "机械制图 (19个标准）")
WORD_DIR = os.path.join(SUB, "赠送：word格式，存在误差，以PDF为准")
EXP_DIR = os.path.join(SUB, "赠送标准解读（16个）")
OUT = os.path.join(STD_DIR, "解析文本")
INDEX = os.path.join(OUT, "_index.json")

SKIP_DIRS = ("_盗版原件备份", "_ocr_text", "解析文本", "符号清点")


def clean_docx(txt):
    """去 docx 的两类噪声，保留段落结构。"""
    txt = txt.replace("\u00a0", " ")
    # 汉字之间被插入的空格（"中 华 人 民" → "中华人民共和国"）
    txt = re.sub(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])", "", txt)
    # 行首的纯数字串（条码/扫描批号）
    txt = re.sub(r"^\d{6,}\s*", "", txt)
    txt = re.sub(r"[ \t]{2,}", " ", txt)
    return txt.strip()


def read_docx(path):
    z = zipfile.ZipFile(path)
    xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"</w:tr>", "\n", xml)
    xml = re.sub(r"</w:tc>", "\t", xml)
    txt = re.sub(r"<[^>]+>", "", xml)
    lines = [clean_docx(l) for l in txt.split("\n")]
    return "\n".join(l for l in lines if l)


def main():
    os.makedirs(OUT, exist_ok=True)
    idx = json.load(open(INDEX, encoding="utf-8")) if os.path.exists(INDEX) else {}
    # 上一版 gb_full_text.py 写的老条目没有 kind，补成 standard（都是 23 份标准 PDF）
    for v in idx.values():
        v.setdefault("kind", "standard")

    # ① 标准 PDF：只补还没做过的（其余沿用已有文本，避免覆盖已验证的 OCR）
    def cjk_count(t):
        return len(re.findall(r"[\u4e00-\u9fff]", t))

    for p in sorted(glob.glob(os.path.join(STD_DIR, "*.pdf"))):
        base = os.path.basename(p)[:-4]
        if base in idx:
            continue
        doc = pymupdf.open(p)
        raw = "\n".join(doc[i].get_text() for i in range(doc.page_count))
        # 判定真假文本层：字符数不算数，**汉字数才算**。
        # 实测 4458.2 / 4458.4 / 4458.5 有 2500~6500 字符，但汉字 0 个 —— 是假文本层
        # （字体编码错乱，读出 `1 $-’!&’()*+,-./0`）。按字符数会被骗。
        if cjk_count(raw) < 200:
            print("[FAKE] %-50s 假文本层（汉字 %d），跳过，等 docx/OCR" % (base[:50], cjk_count(raw)))
            continue
        parts = []
        for i in range(doc.page_count):
            parts += ["===== PAGE %d =====" % (i + 1), doc[i].get_text().strip()]
        fn = base + ".txt"
        open(os.path.join(OUT, fn), "w", encoding="utf-8").write("\n".join(parts))
        idx[base] = {"kind": "standard", "pdf": os.path.basename(p), "pages": doc.page_count,
                     "text_layer_chars": t, "method": "text_layer", "file": fn}
        print("[std ] %-50s %3d页" % (base[:50], doc.page_count))

    # ② 19 个 docx（文字版）
    for f in sorted(glob.glob(os.path.join(WORD_DIR, "*.docx"))):
        base = os.path.basename(f)[:-5]
        key = "word_" + base
        txt = read_docx(f)
        fn = key + ".txt"
        open(os.path.join(OUT, fn), "w", encoding="utf-8").write(txt)
        idx[key] = {"kind": "docx", "src": os.path.basename(f), "chars": len(txt),
                    "method": "docx_xml", "file": fn,
                    "caveat": "用户声明：word 格式存在误差，以 PDF 为准"}
        print("[docx] %-50s %6d字" % (base[:50], len(txt)))

    # ③ 16 份深度解析 PDF
    for f in sorted(glob.glob(os.path.join(EXP_DIR, "*.pdf"))):
        base = os.path.basename(f)[:-4]
        key = "解读_" + base
        doc = pymupdf.open(f)
        t = sum(len(doc[i].get_text()) for i in range(doc.page_count))
        parts = []
        for i in range(doc.page_count):
            parts += ["===== PAGE %d =====" % (i + 1), doc[i].get_text().strip()]
        fn = key + ".txt"
        open(os.path.join(OUT, fn), "w", encoding="utf-8").write("\n".join(parts))
        idx[key] = {"kind": "commentary", "src": os.path.basename(f), "pages": doc.page_count,
                    "text_layer_chars": t, "method": "text_layer", "file": fn,
                    "reliability": "low",
                    "reliability_note": "非官方解读。目录标题含「碳中和路径」「量子计算兼容性」"
                                        "「从图纸到元宇宙」「遇上生成式AI」等与标准无关的营销化表述，"
                                        "疑为 AI 批量生成，**不可作为国标依据**，仅可当通俗读物。"}
        print("[expl] %-50s %3d页 %6d字" % (base[:50], doc.page_count, t))

    # ④ PDF 无文本层、但同标准有 docx 的 → **主文件换成 docx**（用户定的取数纪律：
    #    PDF 无文本层 → 先看 word 版），原 OCR 文本留 .ocr.txt 作对照。
    #    理由：docx 的误差是格式噪声（汉字间空格、页眉条码数字），
    #    OCR 的误差是认错字（如 4458.4 上「用制品房吧」）。内容不会错的那一版更可信。
    def std_no(name):
        m = re.search(r"(\d{4,5}(?:\.\d)?)-?(\d{4})?", name)
        return m.group(1) if m else None

    docx_by_no = {}
    for f in sorted(glob.glob(os.path.join(WORD_DIR, "*.docx"))):
        n = std_no(os.path.basename(f))
        if n:
            docx_by_no[n] = f

    replaced = []
    for k, v in list(idx.items()):
        if v.get("kind") != "standard":
            continue
        if v.get("method") not in ("ocr", "fake_text_layer"):
            continue
        n = std_no(k)
        if not n or n not in docx_by_no:
            continue
        txt = read_docx(docx_by_no[n])
        main = os.path.join(OUT, v["file"])
        if os.path.exists(main):
            os.replace(main, main.replace(".txt", ".ocr.txt"))
        open(main, "w", encoding="utf-8").write(txt)
        v["method"] = "docx_override"
        v["docx_src"] = os.path.basename(docx_by_no[n])
        v["ocr_backup"] = v["file"].replace(".txt", ".ocr.txt")
        v["override_note"] = ("PDF 无文本层，按纪律改用 word 版；docx 的误差是格式噪声，"
                              "OCR 的误差是认错字。原 OCR 文本留作 .ocr.txt 对照。")
        replaced.append(k)
    if replaced:
        print("\n[override] %d 份 OCR 被 docx 替换：%s" % (len(replaced), replaced))

    json.dump(idx, open(INDEX, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    kinds = {}
    for v in idx.values():
        kinds[v.get("kind", "standard")] = kinds.get(v.get("kind", "standard"), 0) + 1
    print("\n合计 %d 份：%s" % (len(idx), kinds))
    miss = [k for k, v in idx.items() if not os.path.exists(os.path.join(OUT, v["file"]))]
    print("缺文件：", miss or "无")
    return 0


if __name__ == "__main__":
    main()
