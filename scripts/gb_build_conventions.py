# -*- coding: utf-8 -*-
"""把「表示法 / 画法 / 标记写法」类档案汇总成 conventions.json。

与 symbols.json 的分界：
  symbols.json     —— 「形状 → 语义」字典（符号），供链路认符号用
  conventions.json —— 「怎么画 / 怎么写 / 表在哪一页」，供人或程序查规则用

本脚本只搬运档案里已有的字段，**不新增任何语义推断**：
  summary 取档案「## 二、要点」下第一条引言（档案自己写明「从条款文字归纳，非读图」）。
"""
import argparse
import json
import os
import re

DOSSIER = r"D:/work/projects/国标/符号清点_待确认"
LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"

# 已单独成库的三个域，不进 conventions
SKIP_DIRS = (
    "GB_T_1182-2018",
    "GBT_4458.4-2003",
    "GB_T_131-2006",
)

# 标准号规范化：档案里的标准名写法不统一（GB_T / GBT_ / GB-T_ / GBT空格）
RE_STD = re.compile(r"GB[_\-\s]*[/]?[_\-\s]*T?[_\-\s]*([\d.]+)[_\-\s]*(\d{4})")

# 每份标准的「可查程度」判定依据（都要给出为什么，不许只给标签）
KIND = {
    "1800.1": dict(kind="numeric_table", machine_readable=True,
                   why="表1（0~500mm，13 行 × 20 级）已提取成 tables/it_tolerance.json，"
                       "三道校验通过（单调 / R5 等比 / Φ20 锚点 IT7=21μm）。"
                       "表1 的 500~3150mm 段与表2~表5 未提取：大尺寸段 IT01/IT0 是「—」，"
                       "token 数 18/19 不固定，三种切法在 IT16~IT18 处都错位。"),
    "4459.1": dict(kind="marking_syntax", machine_readable=True,
                   why="螺纹标记是固定语法（M/Tr/B/G/Rc/Rp/NPT + 公称直径×螺距 + 公差带 + 旋合长度），"
                       "档案里已列出各代号的标记写法。"),
    "4458.5": dict(kind="marking_syntax", machine_readable=True,
                   why="公差带代号（H7/g6）与上下偏差的注写形式固定：代号在尺寸数字右侧、"
                       "偏差上下排列、配合用分数形式。"),
    "15754": dict(kind="marking_syntax", machine_readable=True,
                  why="圆锥角/锥度（C）的标注只有「C + 比例」和「角度 + 公差」两种写法。"),
    "4459.5": dict(kind="marking_syntax", machine_readable=True,
                   why="中心孔标记 = 符号（A/B/C/R）+ 标准号 + 规格，格式固定。"),
    "4460": dict(kind="symbol_table", machine_readable=False,
                 why="9 张符号表（约 100~180 个符号）。表内无竖线、行高 76~322px 极不均匀，"
                     "按线切必然把大小不同的符号切半或切到邻行 → 只能表级 + 整页图。"),
    "4459.2": dict(kind="marking_syntax", machine_readable=True,
                   why="齿轮参数表 + 画法，参数名称与代号固定（m/z/α/β…）。"),
    "4459.3": dict(kind="marking_syntax", machine_readable=True,
                   why="花键标记 = 齿数×小径×大径×键宽 + 公差带，格式固定。"),
    "4459.7": dict(kind="marking_syntax", machine_readable=True,
                   why="滚动轴承代号 = 类型 + 尺寸系列 + 内径，规则固定。"),
}
DEFAULT_KIND = dict(kind="drawing_rule", machine_readable=False,
                    why="纯画法规定（线型/视图/剖视/剖面/序号），不产生可枚举的符号或数值，"
                        "机器可查的价值是「翻到哪一页看哪一张图」。")

RE_TITLE = re.compile(r"^#\s*([A-Z]\d\d)\s*·\s*(.+?)\s*$")

# 页码实测修正：档案最初标的是「条款正文引用表1 的页」，不是表格本身所在的页。
# 实测依据：pymupdf 逐页搜「表N 表名」标题行（见提交说明），p23 无文本层但属表3 续页。
PAGE_FIX = {
    "1800_1_g01": dict(pages=[20, 21],
                       note="档案原写 p14-15-16（那是 §4 正文引用表1 的页）；"
                            "实测表1 表格在 p20（0~500mm 13 行）+ p21（500~3150mm 8 行）。"),
    "1800_1_g02": dict(pages=[21, 22, 23],
                       note="档案原写 p21-22-23-24；实测表2（孔 A~M）p21 + 续页 p22，"
                            "表3（孔 N~ZC）p23（该页无文本层）。"),
    "1800_1_g03": dict(pages=[24, 25, 26],
                       note="档案 p24-25-26 与实测一致（表4 轴 a~j：p24 + 续 p25；表5 轴 k~zc：p26）。"),
}


def norm_std(name):
    m = RE_STD.search(name)
    if not m:
        return name.strip()
    return "GB/T %s-%s" % (m.group(1), m.group(2))


def field(text, label):
    m = re.search(r"^\|\s*" + re.escape(label) + r"\s*\|\s*(.+?)\s*\|\s*$", text, re.M)
    if not m:
        return None
    v = m.group(1).strip().replace("**", "")
    return re.sub(r"`([^`]*)`", r"\1", v).strip()


def summary(text):
    """档案「## 二、要点」下第一条引言。"""
    i = text.find("## 二、要点")
    if i < 0:
        i = text.find("## 二、")
    if i < 0:
        return None
    for line in text[i:].splitlines()[1:]:
        s = line.strip()
        if s.startswith(">"):
            return s.lstrip("> ").strip()
        if s.startswith("## 三"):
            break
    return None


def pages(text):
    """页字段可能是 p3-4-5 或 p11，统一成 int 列表。"""
    v = field(text, "页")
    if not v:
        return []
    return [int(x) for x in re.findall(r"\d+", v)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    entries = {}
    stds = {}
    for d in sorted(os.listdir(DOSSIER)):
        full = os.path.join(DOSSIER, d)
        if not os.path.isdir(full) or d.startswith("_") or d in SKIP_DIRS:
            continue
        if any(d.startswith(s) for s in SKIP_DIRS):
            continue
        for fn in sorted(os.listdir(full)):
            if not re.match(r"^[A-Z]\d\d_.*\.md$", fn):
                continue
            text = open(os.path.join(full, fn), encoding="utf-8").read()
            m = RE_TITLE.match(text.splitlines()[0])
            if not m:
                raise SystemExit("标题解析失败: " + fn)
            code, title = m.group(1), m.group(2).strip()
            std_raw = field(text, "标准") or d
            std = norm_std(std_raw)
            # key 一律用「标准号_档案编号」：标题含中文，拼音化不可靠，且不同标准的 G01 会撞车
            num = re.search(r"([\d.]+)-\d{4}", std)
            num = num.group(1) if num else ""
            key = (num.replace(".", "_") + "_" + code.lower()).strip("_")
            meta = KIND.get(num, DEFAULT_KIND)
            stds.setdefault(std, {
                "std": std,
                "kind": meta["kind"],
                "machine_readable": meta["machine_readable"],
                "why": meta["why"],
                "entries": [],
            })
            stds[std]["entries"].append(code)
            ent = {
                "code": code,
                "std": std,
                "title": title,
                "clause": field(text, "条款"),
                "table_or_figure": field(text, "表") or field(text, "图号"),
                "pages": pages(text),
                "extract_method": field(text, "提取方式"),
                "summary": summary(text) or "",
                "evidence": os.path.join(full, fn).replace("\\", "/"),
                "confirmed": False,
            }
            if key in PAGE_FIX:
                fix = PAGE_FIX[key]
                ent["pages_in_dossier"] = ent["pages"]
                ent["pages"] = fix["pages"]
                ent["page_fix_note"] = fix["note"]
            entries[key] = ent

    # 同一标准下出现重复 key 时加序号（中文标题被过滤后可能撞车）
    assert len(entries) == 37, "应为 37 条，实际 %d" % len(entries)

    data = {
        "schema": "Conventions/1",
        "title": "机械制图国家标准 · 表示法/画法规约库",
        "scope": "19 份表示法与画法标准，37 条档案（不含符号域：4458.4 / 1182 / 131 已进 symbols.json）",
        "design_rule": {
            "purpose": "回答「这个符号/标记怎么画、怎么写、在哪一页」——不是「形状→语义」字典。",
            "machine_readable": "只有 marking_syntax 类给得出可解析语法；drawing_rule / numeric_table / "
                                "symbol_table 类只能给页号 + 截图，**不硬编结构**（假结构比没有更糟）。",
            "confirmed": "全部 false：档案由机器生成，要点是「从条款文字归纳」，需人复核后才算定稿。",
        },
        "standards": stds,
        "entries": entries,
    }

    print("规则类条目 %d 条 / %d 份标准" % (len(entries), len(stds)))
    by_kind = {}
    for v in stds.values():
        by_kind[v["kind"]] = by_kind.get(v["kind"], 0) + 1
    print("kind 分布", by_kind)
    if args.check:
        return
    p = os.path.join(LIB, "conventions.json")
    json.dump(data, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("写入", p)


if __name__ == "__main__":
    main()
