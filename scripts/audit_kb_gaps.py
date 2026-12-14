# -*- coding: utf-8 -*-
"""知识库遗漏检查：把 23 份标准的正文、清点档案、知识库三方并排，逐份列出差距。

## 用户的要求（2026-12-14）

「你第一步是检查漏了没有，按照我刚才说的去做。」
「你从 国标/解析文本 和 国标/符号清点_待确认 里的信息一个个的过滤一遍，
看看是否已经在你的 04 知识库里。不允许遗漏。」

## 三方对照

| 源 | 是什么 |
|---|---|
| `解析文本/*.txt` | 标准正文（带 `===== PAGE n =====` 页标记），**能看出标准里到底有什么** |
| `符号清点_待确认/*/` | 已清点的条目（layout.json 的 rows 或 md 文件） |
| `docs/04-国标知识库/` | 已入库的条目（symbols.json + conventions.json，靠 evidence 反查） |

## 输出的三个数（每份标准一行）

  章节 N    正文里能识别的章节数（含「表 n」「图 n」）
  清点 M    清点档案覆盖了几条
  入库 K    知识库里有几条（evidence 指回该标准的清点档案）

  **M < N 就是清点阶段的遗漏**（标准里有、没做成条目）
  **K < M 就是入库阶段的遗漏**（清点了但没进知识库）

用法：python scripts/audit_kb_gaps.py
      python scripts/audit_kb_gaps.py --std 1182      # 只看一份的明细
"""
import argparse
import glob
import json
import os
import re

ROOT = r"D:/work/projects/req-parser"
KB = os.path.join(ROOT, "docs", "04-国标知识库")
RAW = r"D:/work/projects/国标"
INV = os.path.join(RAW, "符号清点_待确认")
TXT = os.path.join(RAW, "解析文本")

# 清点目录名 → 正文里的标准号（用于匹配 txt）
STD_ALIAS = {
    "GBT_4458.4-2003_机械制图_尺寸注法": ["4458.4"],
    "GB_T_1182-2018_产品几何技术规范（GPS）_几何公差": ["1182-2018"],
    "GB_T_131-2006_表面结构": ["131-2006"],
    "GB_T_15754-2025_圆锥标注": ["15754"],
    "GB_T_1800.1-2020_线性尺寸公差": ["1800.1"],
    "GB_T_24739-2009_倾斜结构": ["24739"],
    "GB_T_4457.2-2003_指引线与基准线": ["4457.2"],
    "GB_T_4457.4-2002_图线": ["4457.4"],
    "GB_T_4457.5-2013_剖面区域": ["4457.5"],
    "GB_T_4458.1-2002_视图": ["4458.1"],
    "GB_T_4458.2-2003_序号编排": ["4458.2"],
    "GB_T_4458.3-2013_轴测图": ["4458.3"],
    "GB_T_4458.5-2003_公差与配合注法": ["4458.5"],
    "GB_T_4458.6-2002_剖视图与断面图": ["4458.6"],
    "GB_T_4459.1-1995_螺纹": ["4459.1"],
    "GB_T_4459.2-2003_齿轮": ["4459.2"],
    "GB_T_4459.3-2000_花键": ["4459.3"],
    "GB_T_4459.4-2003_弹簧": ["4459.4"],
    "GB_T_4459.5-1999_中心孔": ["4459.5"],
    "GB_T_4459.7-2017_滚动轴承": ["4459.7"],
    "GB_T_4459.8-2009_动密封圈1": ["4459.8"],
    "GB_T_4459.9-2009_动密封圈2": ["4459.9"],
    "GB_T_4460-2013_机构运动简图符号": ["4460"],
    "GB／T+1804-2000+一般公差+未注公差的线性和角度尺寸的公差": ["1804"],
}


def find_txt(alist):
    for t in glob.glob(os.path.join(TXT, "*.txt")):
        base = os.path.basename(t)
        if base.endswith(".ocr.txt") or base.endswith(".faketext.txt"):
            continue
        if any(a in base for a in alist):
            return t
    return None


def parse_toc(txt_path, max_pages=6):
    """从正文前几页抓目录：返回 [(编号, 标题)]。

    标准目录页形如：
        5符号
        被测要素
        8
        6
        +
        7公差带…
    编号与标题常被 OCR 拆行，所以按「行内含数字+中文」与「纯数字行」两种都收，
    只保留能配上标题的项。
    """
    try:
        raw = open(txt_path, encoding="utf-8", errors="replace").read()
    except Exception:
        return []
    # 只取前 max_pages 页
    pages = re.split(r"===== PAGE (\d+) =====", raw)
    seg = []
    for i in range(1, len(pages), 2):
        if int(pages[i]) <= max_pages:
            seg.append(pages[i + 1])
    head = "\n".join(seg)
    if "目" not in head and "次" not in head:
        head = raw[:6000]

    out = []
    for line in head.splitlines():
        s = line.strip()
        if not s or len(s) > 40:
            continue
        # 形如 `5符号` / `7 公差带` / `8 附加标注`
        m = re.match(r"^(\d{1,2})\s*([\u4e00-\u9fff（(].{1,30})$", s)
        if m:
            out.append((int(m.group(1)), m.group(2).strip("… .")))
    # 去重保序
    seen = set()
    uniq = []
    for no, t in out:
        if (no, t) in seen:
            continue
        seen.add((no, t))
        uniq.append((no, t))
    return uniq


def count_tables_figures(txt_path):
    try:
        raw = open(txt_path, encoding="utf-8", errors="replace").read()
    except Exception:
        return 0, 0
    tbl = len(set(re.findall(r"表\s*(\d{1,2})", raw)))
    fig = len(set(re.findall(r"图\s*(\d{1,2})", raw)))
    return tbl, fig


def load_inventory():
    inv = {}
    for d in sorted(glob.glob(os.path.join(INV, "*"))):
        if not os.path.isdir(d):
            continue
        name = os.path.basename(d)
        lay = os.path.join(d, "layout.json")
        rows = []
        if os.path.exists(lay):
            try:
                j = json.load(open(lay, encoding="utf-8"))
                rows = [(r.get("code"), r.get("name") or r.get("ocr_name"))
                        for r in (j.get("rows") or [])]
            except Exception:
                pass
        if not rows:
            for m in glob.glob(os.path.join(d, "*.md")):
                b = os.path.basename(m)[:-3]
                if b.lower() == "readme":
                    continue
                rows.append((b.split("_")[0], b.split("_", 1)[-1]))
        inv[name] = rows
    return inv


def load_kb_by_std():
    """知识库条目按 evidence 的父目录名归到标准。"""
    out = {}
    for fn, key in (("symbols.json", "symbols"), ("conventions.json", "entries")):
        p = os.path.join(KB, fn)
        if not os.path.exists(p):
            continue
        d = json.load(open(p, encoding="utf-8"))
        for sid, v in (d.get(key) or {}).items():
            if not isinstance(v, dict):
                continue
            ev = (v.get("evidence") or "").replace("\\", "/")
            parent = ev.rstrip("/").split("/")[-2] if ev else ""
            out.setdefault(parent, []).append(sid)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--std", default=None, help="只看某个标准号")
    a = ap.parse_args()

    inv = load_inventory()
    kb = load_kb_by_std()

    print("标准 %d ｜ 清点档案 %d ｜ 知识库条目 %d" % (
        len(STD_ALIAS), sum(len(v) for v in inv.values()), sum(len(v) for v in kb.values())))
    print()
    print("%-30s %5s %5s %5s %6s %6s" % ("标准", "章节", "清点", "入库", "表数", "图数"))
    print("-" * 74)

    gaps = []
    for dname, aliases in STD_ALIAS.items():
        if a.std and a.std not in dname:
            continue
        txt = find_txt(aliases)
        toc = parse_toc(txt) if txt else []
        tbl, fig = count_tables_figures(txt) if txt else (0, 0)
        n_inv = len(inv.get(dname, []))
        n_kb = len(kb.get(dname, []))
        print("%-30s %5d %5d %5d %6d %6d%s" % (
            dname[:30], len(toc), n_inv, n_kb, tbl, fig,
            "" if n_inv >= n_kb else "  ❌入库缺%d" % (n_inv - n_kb)))
        if toc:
            gaps.append((dname, toc, inv.get(dname, []), n_kb))

    print()
    print("=== 清点阶段的覆盖（正文章节 vs 清点条目）===")
    print()
    for dname, toc, invrows, n_kb in gaps:
        inv_names = [str(n or "") for _c, n in invrows]
        covered, uncovered = [], []
        for no, title in toc:
            hit = any(title[:4] in x or x[:4] in title for x in inv_names if x)
            (covered if hit else uncovered).append("%d %s" % (no, title))
        if uncovered:
            print("[%s] 章节 %d：清点覆盖 %d，**未覆盖 %d**" % (
                dname[:44], len(toc), len(covered), len(uncovered)))
            for u in uncovered:
                print("     · %s" % u[:56])
            print()
    return 0


if __name__ == "__main__":
    main()
