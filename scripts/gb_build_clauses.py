# -*- coding: utf-8 -*-
"""23 份标准 → 条款级结果库（docs/04-国标知识库/clauses/）。

为什么是"条款级"而不是"页级"：
  用户要的是「整理成结果库」，而 conventions.json 里 20 份标准只有「第几页 + 一句话」，
  那是索引不是内容。标准正文本身就是条款编号结构（4 / 4.1 / 4.1.1），
  按条款切分，每一条都能独立检索、独立引用。

切分依据（实测，不靠猜）：
  目次行   `4 尺寸界线、尺寸线、尺寸数字 1`     ← 结尾是页码
  正文行   `4.1.1 尺寸界线用细实线绘制，并应由…`  ← 结尾不是纯数字
  用「结尾是否 1~3 位纯数字」区分目次与正文，比"找第二个同名标题"稳。

预处理（docx 文本的三个已知噪声）：
  ① `图\n4`   —— 图号被换行切断，先合并
  ② `图 1 0`  —— 两位图号的十位被空格分开，去空格
  ③ 页眉单独成行 `GB/T 4458.4—2003` —— 整行剔除，否则会插进条款正文
"""
import glob
import json
import os
import re

TEXT_DIR = r"D:/work/projects/国标/解析文本"
OUT_DIR = r"D:/work/projects/req-parser/docs/04-国标知识库/clauses"
INDEX = r"D:/work/projects/req-parser/docs/04-国标知识库/clauses_index.json"

RE_HEADER = re.compile(r"^GB/?T?\s*[\d.]+\s*[—\-－]+\s*\d{4}$")
# 目次行的页码可能紧贴标题（docx 实测："规范性引用文件1"），也可能有空格；
# 关键是标题部分**不以数字结尾**，否则正文条款会被误判成目次
RE_TOC = re.compile(r"^(附录\s*[A-Z]|\d+(?:\.\d+)?)\s+([\u4e00-\u9fff（(〔][^\n]*?[^\d\s])\s*(\d{1,3})$")
RE_CLAUSE = re.compile(r"^(附录\s*[A-Z]|\d+(?:\.\d+){0,3})\s+([\u4e00-\u9fff（(〔].*)$")
RE_FIG = re.compile(r"^图\s*([\d\s]{1,4}?)\s*([\u4e00-\u9fff（(].+)$")
RE_TABLE = re.compile(r"^表\s*([\d\s]{1,4}?)\s*([\u4e00-\u9fff（(].+)$")
RE_FIGREF = re.compile(r"图\s*(\d{1,3})")
# OCR 文本（1182/131/15754）的条款号单独占一行，标题在下一行：
#     372:17.2
#     373:直线度
RE_ONLY_NO = re.compile(r"^(附录\s*[A-Z]|\d{1,2}(?:\.\d{1,2}){0,3})$")


def norm_fig(t):
    t = re.sub(r"图\s*\n\s*(\d)", r"图\1", t)
    return re.sub(r"图\s*(\d)\s+(\d)(?!\d)", r"图\1\2", t)


def level_of(no):
    if no.startswith("附录"):
        return 1
    return no.count(".") + 1


def rejoin_clause_no(text):
    """把被换行拆开的条款号接回来。

    实测 1800.1：条款号「4.1」在文本层被拆成两行 —— 上行 "4."、下行 "1 总则"，
    结果条款号全变成 "1"。同类还有 "10." 被空格拆成 "1 0."。
    """
    # 行尾是 "4." 形式，下一行以数字+空格+汉字开头 → 接回去
    text = re.sub(r"\n(\d+)\.\s*\n(\d+)\s+(?=[\u4e00-\u9fff])", r"\n\1.\2 ", text)
    # 数字被空格拆开："1 0." → "10."
    text = re.sub(r"\n(\d)\s(\d)\.(?=\s)", r"\n\1\2.", text)
    return text


def parse_one(path):
    raw = open(path, encoding="utf-8").read()
    raw = norm_fig(raw)
    raw = rejoin_clause_no(raw)
    lines = [l.strip() for l in raw.split("\n")]

    toc_ch, toc_fig, toc_tab = [], [], []
    clauses = []
    cur = None
    in_body = False
    pending_no = None

    for s in lines:
        if not s:
            continue
        if RE_HEADER.match(s):
            continue

        m = RE_TOC.match(s)
        if m and not in_body:
            toc_ch.append({"no": m.group(1), "title": m.group(2).strip(), "page": int(m.group(3))})
            continue

        mf = RE_FIG.match(s)
        if mf:
            no = mf.group(1).replace(" ", "")
            if not in_body:
                toc_fig.append({"no": no, "title": mf.group(2), "page": None})
            elif cur is not None:
                cur.setdefault("figs", []).append(no)
            continue

        mt = RE_TABLE.match(s)
        if mt:
            if not in_body:
                toc_tab.append({"no": mt.group(1).replace(" ", ""), "title": mt.group(2)})
            continue

        # 单独成行的条款号（OCR 文本）：记下来，下一行当标题
        mo = RE_ONLY_NO.match(s)
        if mo and not RE_CLAUSE.match(s):
            # 排除页码：只看 1~2 位整数且不是明显页码（页数一般 < 200，条款号也小，靠下一行校验）
            pending_no = mo.group(1)
            continue
        if pending_no and re.match(r"^[\u4e00-\u9fff（(〔]", s) and len(s) < 40:
            in_body = True
            cur = {"no": pending_no, "level": level_of(pending_no), "title": s,
                   "text": "", "figs": [], "tables": []}
            clauses.append(cur)
            pending_no = None
            continue
        pending_no = None

        mc = RE_CLAUSE.match(s)
        # 排除引用文献：形如「1 产品几何技术规范(GPS) 尺寸公差 第1部分:…(GB/T 38762.1)」
        # 这些是 [1][2] 编号的国际/国家标准清单，不是本标准条款
        if mc and re.search(r"GB/T\s*\d|ISO\s*\d|第\s*\d+\s*部分", mc.group(2)[:40]) \
                and not re.match(r"^\d+\.\d", mc.group(1)):
            mc = None
        if mc:
            in_body = True
            no, rest = mc.group(1), mc.group(2).strip()
            cur = {"no": no, "level": level_of(no), "title": "", "text": rest,
                   "figs": [], "tables": []}
            # 短且不带标点 → 当成标题（如「基本规则」）；否则是「标题+正文」同行的条
            if len(rest) <= 18 and not re.search(r"[。；，,（(]", rest):
                cur["title"] = rest
                cur["text"] = ""
            else:
                # 取前 18 字当标题摘要，完整内容留在 text
                cur["title"] = rest[:18]
            clauses.append(cur)
            continue

        if cur is not None:
            cur["text"] += ("\n" if cur["text"] else "") + s

    # 收尾：提取图引用、清理空标题
    for c in clauses:
        refs = sorted({int(x) for x in RE_FIGREF.findall(c["text"])})
        c["fig_refs"] = refs
        c["text"] = c["text"].strip()
        c.pop("figs", None) if c.get("figs") == [] else None

    return {"toc_chapters": toc_ch, "toc_figures": toc_fig, "toc_tables": toc_tab,
            "clauses": clauses}


def clean_clauses(d, is_ocr):
    """清掉明显误判的条目。

    OCR 文本（1182/131/15754）的版面被打乱：页码、表格内编号、图注都会被当成条款号。
    实测误判形态：「1 第14章」「50 第10章」「0.1 中」「2 说明：」「8 附录B…」。
    真文本层 / docx 没有这个问题（行结构完整），不做清理。
    """
    out = []
    for c in d["clauses"]:
        c["text"] = re.sub(r"===== PAGE \d+ =====", "", c["text"]).strip()
        c["title"] = c["title"].strip()
        if is_ocr:
            head = c["no"].split(".")[0]
            # 条款号首段必须是 1~20（章号），否则是页码/表内编号
            if not head.isdigit() or not (1 <= int(head) <= 20):
                continue
            # 标题里带页码、章名、说明 → 是页码或表格注释
            if re.search(r"章|页|PAGE|说明|续表|表\s*\d", c["title"][:8]):
                continue
            # 标题以数字/符号开头 → 是表格内容
            if re.match(r"^[\d\s.·—\-–]", c["title"]):
                continue
            if not c["title"] or len(c["title"]) > 40:
                continue
        out.append(c)
    d["clauses"] = out
    return d


def std_no_from_name(name):
    # 标准号位数不一：4458.4 是 4 位带小数、131 是 3 位、15754 是 5 位
    m = re.search(r"(\d{3,5}(?:\.\d)?)\s*[-—]\s*(\d{4})", name)
    return ("GB/T %s-%s" % (m.group(1), m.group(2))) if m else name


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    idx = {}
    total = 0
    for f in sorted(glob.glob(os.path.join(TEXT_DIR, "*.txt"))):
        name = os.path.basename(f)
        if name.startswith(("word_", "解读_", "_")) or name.endswith(".ocr.txt"):
            continue
        std = std_no_from_name(name)
        d = parse_one(f)
        is_ocr = "ocr" in name or "1182" in name or "131" in name or "15754" in name
        d = clean_clauses(d, is_ocr)
        d["std"] = std
        d["extraction_quality"] = "low（OCR 文本，版面被打乱，条款号需人工核）" if is_ocr else "high"
        d["source_text"] = name
        key = re.sub(r"[^\d]+", "", std.replace("GB/T", "")) or name[:12]
        out = os.path.join(OUT_DIR, key + ".json")
        # 幂等保护：人工复核过的条目（confirmed=true）重跑时必须保留，
        # 不能被自动提取覆盖。这是治理第 5 条（重跑不覆盖人工修正）。
        prev = {}
        if os.path.exists(out):
            try:
                old = json.load(open(out, encoding="utf-8"))
                prev = {c["no"]: c for c in old.get("clauses", []) if c.get("confirmed")}
                d["reviewed_at"] = old.get("reviewed_at")
            except Exception:
                prev = {}
        d["clauses"] = [prev.get(c["no"], c) for c in d["clauses"]] + \
                       [c for c in prev.values() if c["no"] not in {x["no"] for x in d["clauses"]}]
        for c in d["clauses"]:
            c.setdefault("confirmed", False)
        # 质量等级：看条款号唯一性。重复率高 = 切分错了（引用文献编号、被换行拆开的条款号
        # 都会变成假的条款号）。宁可标废，不假装 934 条都能用。
        _n = len(d["clauses"]); _u = len({c["no"] for c in d["clauses"]})
        _r = (_n - _u) / _n if _n else 0
        d["clause_quality"] = "good" if _r <= 0.15 else ("low" if _r <= 0.35 else "void")
        d["dup_ratio"] = round(_r, 3)
        d["clause_note"] = {"good": "条款号唯一性 ≥85%，可用",
                            "low": "条款号重复 15~35%，条款号需人工核，正文可用",
                            "void": "条款号重复 >35%，切分错误，**不可用于检索**"}[d["clause_quality"]]
        d["auto_extracted"] = True
        d["status"] = "机器自动切分，未经人工复核（auto_extracted=true, confirmed=false）"
        json.dump(d, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        n = len(d["clauses"])
        total += n
        idx[key] = {"std": std, "file": os.path.basename(out), "clauses": n,
                    "clause_quality": d["clause_quality"], "dup_ratio": d["dup_ratio"],
                    "toc_chapters": len(d["toc_chapters"]), "toc_figures": len(d["toc_figures"]),
                    "extraction_quality": d["extraction_quality"],
                    "auto_extracted": True, "confirmed": 0}
        print("%-22s 条款 %3d  目次章 %2d  目次图 %2d  %s" % (
            std, n, len(d["toc_chapters"]), len(d["toc_figures"]), os.path.basename(out)))

    low = [v["std"] for v in idx.values() if "low" in v["extraction_quality"]]
    qc = {q: sum(1 for v in idx.values() if v["clause_quality"] == q) for q in ("good", "low", "void")}
    qn = {q: sum(v["clauses"] for v in idx.values() if v["clause_quality"] == q)
          for q in ("good", "low", "void")}
    json.dump({"count": len(idx), "total_clauses": total,
               "quality_high": len(idx) - len(low), "quality_low": len(low),
               "low_standards": low,
               "clause_quality": {"份数": qc, "条款数": qn,
                                  "说明": "按条款号唯一性判：good≥85% 可用；low 15~35% 需人工核；"
                                          "void<65% 切分错误不可检索"},
               "governance": {
                   "status": "全部 auto_extracted=true / confirmed=false —— 机器切分，未复核",
                   "high": "真文本层或 docx，行结构完整，条款号可信",
                   "low": "OCR 文本，版面被打乱；已清掉页码/表内编号误判，仍可能有残留；1 级章名不可信",
                   "idempotent": "重跑保留 confirmed=true 的条目，不覆盖人工修正",
               },
               "standards": idx},
              open(INDEX, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n合计 %d 份 / %d 条条款" % (len(idx), total))
    return 0


if __name__ == "__main__":
    main()
