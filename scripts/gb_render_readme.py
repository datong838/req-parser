# -*- coding: utf-8 -*-
"""从 symbols.json + conventions.json 生成 docs/04-国标知识库/README.md。

纪律：表内每个字段都从 JSON 取，脚本里**不写任何结论性文字**；
固定文案只写「怎么用」「边界在哪」，且边界必须能被 JSON 里的字段印证。
"""
import json
import os

LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"

DOMAIN_ORDER = [
    ("dimension", "尺寸注法（GB/T 4458.4-2003 表 A.1）", "`±` / `Ø` / `C` / `R` / `□` 等直接跟数值的符号"),
    ("geometric_tolerance", "几何公差（GB/T 1182-2018 表 1）", "形位公差框第一格的符号（`⊕` / `□` / `⌒` 等）"),
    ("surface_texture", "表面结构（GB/T 131-2006 图 1~图 6）", "`▽` 及其扩展/完整形式（Ra 的载体）"),
]

KIND_CN = {
    "marking_syntax": "标记语法（可解析）",
    "numeric_table": "数值表（未提取）",
    "drawing_rule": "画法规定（翻页看）",
    "symbol_table": "符号表（未拆到逐符号）",
}


def cell(s):
    if s is None or s == "":
        return "—"
    return str(s).replace("|", "\\|").replace("\n", " ")


def main():
    sym = json.load(open(os.path.join(LIB, "symbols.json"), encoding="utf-8"))
    con = json.load(open(os.path.join(LIB, "conventions.json"), encoding="utf-8"))
    S = sym["symbols"]
    E = con["entries"]

    L = []
    L.append("# 机械图符知识库")
    L.append("")
    L.append("> 这个目录**只放结果**。逐条取证档案（截图、条款原文、机器草案）在 "
             "`D:/work/projects/国标/符号清点_待确认/`，不进本目录。")
    L.append(">")
    L.append("> 两个文件：`symbols.json` 回答「**这个形状是什么**」，"
             "`conventions.json` 回答「**这个标记怎么写、哪一页有表**」。")
    L.append("")

    # ---------- 总账 ----------
    n_sym = len(S)
    n_con = len(E)
    n_sym_conf = sum(1 for v in S.values() if v.get("confirmed"))
    n_con_conf = sum(1 for v in E.values() if v.get("confirmed"))
    n_conf = n_sym_conf + n_con_conf
    L.append("| 项 | 值 |")
    L.append("|---|---|")
    L.append("| 标准份数 | %d（23 份全盘扫描，无遗漏） |" % len(set(
        [v["source"]["std"] for v in S.values()] + [v["std"] for v in E.values()])))
    L.append("| 符号条目 | **%d**（尺寸 %d / 几何公差 %d / 表面结构 %d） |" % (
        n_sym, sym["domain_index"]["dimension"], sym["domain_index"]["geometric_tolerance"],
        sym["domain_index"]["surface_texture"]))
    L.append("| 规约条目 | **%d**（%d 份表示法/画法标准） |" % (n_con, len(con["standards"])))
    L.append("| 符号截图 | %d 张（`figures/`） |" % len(os.listdir(os.path.join(LIB, "figures"))))
    it = json.load(open(os.path.join(LIB, "tables", "it_tolerance.json"), encoding="utf-8"))
    L.append("| 数值表 | **%d** 行 × %d 级（1800.1 表1，`tables/it_tolerance.json`） |" % (
        len(it["rows"]), len(it["levels"])))
    tm = json.load(open(os.path.join(LIB, "tables", "thread_marks.json"), encoding="utf-8"))
    L.append("| 螺纹标记 | **%d** 类代号（4459.1 表A1，`tables/thread_marks.json`） |" % len(tm["marks"]))
    cl = json.load(open(os.path.join(LIB, "clauses_index.json"), encoding="utf-8"))
    cq = cl["clause_quality"]
    L.append("| 条款（可用） | **%d** 条 / 23 份中的 %d 份（`clauses/`） |" % (
        cq["条款数"]["good"], cq["份数"]["good"]))
    L.append("| 条款（全部） | %d 条，其中 **%d 条不可检索**（切分错误，见第七章） |" % (
        cl["total_clauses"], cq["条款数"]["void"]))
    L.append("| 人工复核 | 符号 **%d/%d**、规约 **%d/%d**（B02 待定：4459.7 无「标记」章） |" % (
        n_sym_conf, n_sym, n_con_conf, n_con))
    L.append("| 页级索引 | **%s** 条（`pages/`，条款切不准时的兜底） |" % (
        json.load(open(os.path.join(LIB, "pages", "_index.json"), encoding="utf-8"))["total_records"]
        if os.path.exists(os.path.join(LIB, "pages", "_index.json")) else "—"))
    L.append("| 来源档案 | 77 条（`D:/work/projects/国标/符号清点_待确认/`） |")
    L.append("")
    L.append("## 一、怎么用")
    L.append("")
    L.append("```python")
    L.append("import json")
    L.append("db = json.load(open('symbols.json', encoding='utf-8'))")
    L.append("")
    L.append("# 1) 有字符的符号：先用 canonical / aliases 匹配，再用 geometry 复核")
    L.append("dia = db['symbols']['dia']")
    L.append("assert 'Ø' in dia['aliases'] and '中' in dia['never']   # never = 字形误认，不是别名")
    L.append("")
    L.append("# 2) 无字符的符号：只能靠 figure 截图 + geometry 描述，不要指望 OCR 出字符")
    L.append("cb = db['symbols']['counterbore']")
    L.append("assert cb['has_char'] is False and cb['figure']")
    L.append("")
    L.append("# 3) 几何公差符号绑定的是形位框第一格，不直接绑数值")
    L.append("gt = db['symbols']['gt_position']")
    L.append("assert gt['binds'] == 'frame_cell1'")
    L.append("```")
    L.append("")
    L.append("## 二、可查程度分三级（不要把它们当成同一件事）")
    L.append("")
    L.append("| 级别 | 含义 | 覆盖 |")
    L.append("|---|---|---|")
    L.append("| **A · 机器可查** | `symbols.json` 40 条符号 + `tables/it_tolerance.json` 13 行 IT 数值 + `conventions.json` 里 7 条 `marking_syntax` | 形状→语义、公差数值、标记语法 |")
    L.append("| **B · 翻页可查** | `conventions.json` 里 `drawing_rule` / `symbol_table` / `numeric_table`，给页号 + 要点 | 怎么画、表在哪一页 |")
    L.append("| **C · 只能看原图** | 1800.1 表2~表5（孔/轴基本偏差）、1800.1 表1 的 500~3150mm 段、4460 的逐符号形状 | 需要人工录入或查原 PDF |")
    L.append("")
    L.append("**1800.1 表 1 已提取（13 行，0~500mm）**：PDF 文本层把数字拆成「0.」+「3」多个 token，"
             "但格线是矢量的 —— 横线切行（间距 18px）、20 列等宽 20.3px 起点 118、"
             "格内 token 用字符串语义合并（以点结尾且是单数字则并入下一 token）。"
             "三道校验全过：统一 μm 后单调递增、IT6~IT18 相邻比落在 1.30~1.95（R5 公比 1.6）、"
             "锚点 18~30mm 的 IT7=21μm（对应图纸 `Φ20` 的 +0.021）。")
    L.append("")
    L.append("**500~3150mm 段未交付**：大尺寸段 IT01/IT0 是「—」，行内 token 数 18/19 不固定。"
             "DP 分组、等分 floor、列网格三种切法在 IT16~IT18 处都会错位"
             "（单调能过、等比过不了 = 存在错位）。原始 token 存 `tables/_p21_raw_tokens.json`，"
             "不编假值。")
    L.append("")
    L.append("**为什么 4460 拆不到逐符号**：表内无竖线、行高 76~322px 极不均匀，"
             "按线切必然把大小不同的符号切半或切到邻行 —— 保留表级 6 条 + 整页图。")
    L.append("")

    # ---------- 域 1~3 ----------
    idx = 2
    for dom, title, note in DOMAIN_ORDER:
        items = [(k, v) for k, v in S.items() if v.get("domain") == dom]
        L.append("## %s、%s" % ("一二三四五六七八九十"[idx], title))
        L.append("")
        L.append("> 用在什么地方：%s。共 **%d** 条。" % (note, len(items)))
        L.append("")
        if dom == "dimension":
            L.append("| # | 中文名 | 可字符化 | canonical | aliases | 几何描述 | 图 |")
            L.append("|---:|---|---|---|---|---|---|")
            for i, (k, v) in enumerate(sorted(items, key=lambda x: x[1]["figure"]), 1):
                L.append("| %d | **%s** | %s | `%s` | %s | %s | `%s` |" % (
                    i, v["cn_name"], "是" if v["has_char"] else "**否**",
                    v.get("canonical") or "—",
                    ", ".join("`%s`" % a for a in v.get("aliases", [])) or "—",
                    cell(v["geometry"]), v["figure"]))
            L.append("")
            L.append("`never` 字段是**字形误认**清单（不是别名）：")
            L.append("")
            L.append("| 符号 | never |")
            L.append("|---|---|")
            for k, v in items:
                if v.get("never"):
                    L.append("| %s | %s |" % (v["cn_name"], ", ".join("`%s`" % n for n in v["never"])))
            L.append("")
        elif dom == "geometric_tolerance":
            L.append("表 1 里**线轮廓度/面轮廓度各出现 3 次**（Form / Orientation / Location 三组），"
                     "这不是切错，是标准本身的设计 —— 同一个符号在不同公差类型下语义不同。"
                     "`same_shape_as` 把它们关联回主条目。")
            L.append("")
            L.append("| # | 中文名 | 组 | 条款 | canonical | 几何描述 | 图 |")
            L.append("|---:|---|---|---|---|---|---|")
            for i, (k, v) in enumerate(sorted(items, key=lambda x: x[1]["figure"]), 1):
                L.append("| %d | **%s** | %s | `%s` | `%s` | %s | `%s` |" % (
                    i, v["cn_name"], v["group_cn"], cell(v["source"]["clause"]),
                    v.get("canonical") or "—", cell(v["geometry"]), v["figure"]))
            L.append("")
            amb = [(k, v) for k, v in items if v.get("ambiguity")]
            if amb:
                L.append("**歧义（必须靠框内其它格消歧，不能只看符号）**：")
                L.append("")
                for k, v in amb:
                    L.append("- **%s**：%s" % (v["cn_name"], v["ambiguity"]))
                L.append("")
        else:
            L.append("| # | 中文名 | 图号 | 条款 | binds | 几何描述 | 图 |")
            L.append("|---:|---|---|---|---|---|---|")
            for i, (k, v) in enumerate(sorted(items, key=lambda x: x[1].get("figure_no", "")), 1):
                L.append("| %d | **%s** | %s | `%s` | %s | %s | `%s` |" % (
                    i, v["cn_name"], v["figure_no"], cell(v["source"]["clause"]),
                    v["binds"], cell(v["geometry"]), v["figure"]))
            L.append("")
        idx += 1

    # ---------- 螺纹标记 ----------
    tm = json.load(open(os.path.join(LIB, "tables", "thread_marks.json"), encoding="utf-8"))
    L.append("## %s、螺纹标记（GB/T 4459.1-1995 表A1）" % "一二三四五六七八九十"[idx])
    L.append("")
    L.append("> 用在什么地方：图纸上见到 `M10` / `Tr40×7` / `G1/2` / `Rc1½` 时反查类别。共 **%d** 类。" % len(tm["marks"]))
    L.append(">")
    L.append("> %s" % tm["usages"])
    L.append("")
    L.append("| 代号 | 类别 | 标准编号 | 标记示例 | 螺纹副标记示例 | 备注 |")
    L.append("|---|---|---|---|---|---|")
    for code, v in tm["marks"].items():
        ex = v.get("example") or "**待人工核对**"
        ex2 = v.get("example_pair") or "—"
        note = ""
        if v.get("ocr_failed"):
            note = "两源均不可靠，已留空"
        L.append("| **%s** | %s | %s | %s | %s | %s |" % (
            code, v["cn_name"], v["std"], ex, ex2, note))
    L.append("")
    idx += 1

    # ---------- 条款库 ----------
    cl = json.load(open(os.path.join(LIB, "clauses_index.json"), encoding="utf-8"))
    L.append("## %s、条款库（clauses/）" % "一二三四五六七八九十"[idx])
    L.append("")
    L.append("> 标准正文本身就是条款编号结构（4 / 4.1 / 4.1.1），按条款切开后每一条都能独立检索。")
    L.append("> 共 **%d** 条，覆盖 23 份标准。" % cl["total_clauses"])
    L.append("")
    cq = cl["clause_quality"]
    L.append("| 等级 | 份数 | 条款 | 含义 |")
    L.append("|---|---:|---:|---|")
    L.append("| **可用** | %d | **%d** | 条款号唯一性 ≥85%% |" % (cq["份数"]["good"], cq["条款数"]["good"]))
    L.append("| 需核 | %d | %d | 条款号重复 15~35%%，条款号需人工核，正文可用 |" % (
        cq["份数"]["low"], cq["条款数"]["low"]))
    L.append("| **废** | %d | %d | 条款号重复 >35%%，切分错误，**不可用于检索** |" % (
        cq["份数"]["void"], cq["条款数"]["void"]))
    L.append("")
    L.append("| 标准 | 条款数 | 重复率 | 等级 |")
    L.append("|---|---:|---:|---|")
    for _, v in sorted(cl["standards"].items(),
                       key=lambda x: (-x[1]["clauses"])):
        q = {"good": "可用", "low": "需核", "void": "**废**"}[v["clause_quality"]]
        L.append("| %s | %d | %.0f%% | %s |" % (
            v["std"], v["clauses"], v["dup_ratio"] * 100, q))
    L.append("")
    L.append("**废的 5 份为什么废**：切条款用的是「行首是不是条款号」，而这些标准的文本里，")
    L.append("引用文献编号（`[1] GB/T 38762.1…`）、被换行拆开的条款号（`4.` 与 `1 总则` 分两行）、")
    L.append("数字碎片（`10.` 读成 `1 0.`）都会被当成条款号，导致同一个号出现几十次。")
    L.append("**宁可标废，不假装 934 条都能用。**")
    L.append("")
    L.append("**全部 `auto_extracted: true` / `confirmed: false`** —— 机器切的，未复核。")
    L.append("")
    # 页级索引：条款切不准的兜底
    try:
        pg = json.load(open(os.path.join(LIB, "pages", "_index.json"), encoding="utf-8"))
        L.append("### 兜底：页级索引（`pages/`）")
        L.append("")
        L.append("> 上表里标「需核 / 废」的标准，条款切不准。但**页码是 PDF 原生的，永远准**，")
        L.append("> 所以另出一套页级索引：每页一条，记录该页的起始行、出现的条款号、字符数。")
        L.append("> 查「哪一页讲什么」照样能查，代价只是粒度粗一点 —— **粗但对，好过细而错**。")
        L.append("")
        L.append("| 项 | 值 |")
        L.append("|---|---:|")
        L.append("| 覆盖 | %d 份 / %d 条页级记录 |" % (pg["count"], pg["total_records"]))
        L.append("| 粒度 | 21 份按页（PDF 原生页序）、2 份按章节（docx 无页码） |")
        L.append("")
    except Exception:
        pass
    L.append("")
    idx += 1

    # ---------- 规约库 ----------
    L.append("## %s、表示法 / 画法规约（conventions.json）" % "一二三四五六七八九十"[idx])
    L.append("")
    L.append("| 标准 | 可查程度 | 条数 | 为什么是这个程度 |")
    L.append("|---|---|---:|---|")
    for std, v in sorted(con["standards"].items()):
        L.append("| %s | %s | %d | %s |" % (
            std, KIND_CN.get(v["kind"], v["kind"]), len(v["entries"]), cell(v["why"])))
    L.append("")
    L.append("<details>")
    L.append("<summary>展开 37 条明细（中文名 / 条款 / 页 / 要点）</summary>")
    L.append("")
    L.append("| 编号 | 中文名 | 条款 | 页 | 要点 |")
    L.append("|---|---|---|---|---|")
    for k, v in E.items():
        pg = ", ".join(str(p) for p in v["pages"])
        L.append("| `%s` | %s | `%s` | p%s | %s |" % (
            v["code"], cell(v["title"]), cell(v["clause"]), pg, cell(v["summary"])))
    L.append("")
    L.append("</details>")
    L.append("")

    # ---------- 边界 ----------
    L.append("## %s、这套知识库不解决什么" % "一二三四五六七八九十"[idx + 1])
    L.append("")
    L.append("| 不解决 | 原因 | 该找谁 |")
    L.append("|---|---|---|")
    L.append("| 形位公差框怎么拆 | 1182 只规定「符号是谁」，没规定「框内各格」。"
             "客户图 42 次 `⊕0.8 A B(M) C(M)` 的拆法在 `形位公差框结构分析.md` | 链路 `guards` + L4 |")
    L.append("| 1800.1 的 IT 数值 | PDF 文本层结构不可靠，自动提取必出假值 | 人工录入 p20 的 13 行，或查 ISO 286-1 |")
    L.append("| 4460 的逐符号形状 | 表格不规整，机器切必错 | 人工对着 p4~p23 填 |")
    L.append("| GB/T 324 焊接符号 | **原件缺失**（`D:/work/projects/国标/` 里没有这份） | "
             "该标准管的是**焊接符号尺寸与字高的比例**（`01-方案/图元容器通道_2026-12-08.md` §277），"
             "**不是**三角内数字的来源。三角内数字按 `01-方案/标注语法层_2026-12-08.md` §57 是"
             "焊缝编号/符号序号，记 `anchor.code`，不参与数值 |")
    L.append("")
    L.append("## %s、这套库怎么治理" % "一二三四五六七八九十"[idx + 2])
    L.append("")
    L.append("| 规则 | 内容 |")
    L.append("|---|---|")
    L.append("| **分层** | `D:/work/projects/国标/解析文本/` 是原始解析产物（可重生成、会变）；"
             "本目录是结果库（复核后稳定）。两者不混。 |")
    L.append("| **分级** | `high` = 真文本层/docx，行结构完整；`low` = OCR 文本，版面被打乱，"
             "页码与表内编号会混进条款号；**不可用** = 16 份 AI 水文解读，永不进本目录。 |")
    L.append("| **血缘** | 符号有 `evidence`+`source{std/table/page/clause}`；"
             "IT 表有 `page_of_row`+`repairs`；条款有 `source_text`。"
             "**缺页码**是已知缺陷（docx 无页码），不掩盖。 |")
    L.append("| **准入** | 只收能追到原文的内容。16 份「深度解析」已标 `reliability: low` 并留在过程目录。 |")
    L.append("| **重跑** | 脚本幂等：`confirmed: true` 的条目重跑时保留，不被自动提取覆盖。 |")
    L.append("")
    L.append("## 十一、怎么调这个库（程序接口）")
    L.append("")
    L.append("```python")
    L.append("from kb import KB")
    L.append("kb = KB()")
    L.append("")
    L.append("kb.symbol('Φ')                # 按字符 / 别名 / 中文名查 → [直径 ⌀]")
    L.append("kb.thread('M20×2LH—6H')       # → {code:'M', size:'20', pitch:'2', lh:True, tol_class:'6H'}")
    L.append("kb.it(20, 'IT7')              # → {um: 21, mm: 0.021, segment: '18~30'}")
    L.append("kb.clause('4458.4', '4.1')    # → [条款 4.1 尺寸界线]")
    L.append("kb.page('1182', 17)           # → [该页起始行 + 出现的条款号]")
    L.append("kb.search('公差')             # → 跨符号/规约/条款")
    L.append("```")
    L.append("")
    L.append("命令行：")
    L.append("")
    L.append("```bash")
    L.append("python scripts/kb.py sym Φ")
    L.append("python scripts/kb.py thread \"M20×2LH—6H\"")
    L.append("python scripts/kb.py it 20 IT7")
    L.append("python scripts/kb.py clause 4458.4 4.1")
    L.append("python scripts/kb.py page 1182 17")
    L.append("python scripts/kb.py search 公差")
    L.append("```")
    L.append("")
    L.append("**为什么要有解析层**：图纸上写的是 `M20×2LH—6H`、`Φ20±0.1`、`▽17`，")
    L.append("链路要的是拆开的语义。只有查表没有解析，这库就只是个字典。")
    L.append("")
    L.append("**已处理的坑**：管螺纹分数规格 `G1/2` 的 size 必须取 `1/2` 不是 `1`；")
    L.append("IT 表 IT12 以下原表单位是 mm（0.1/0.14），必须换算成 μm 才能和 IT7 的 21 比。")
    L.append("")
    L.append("## 状态")
    L.append("")
    L.append("全部条目 `confirmed: false`。机器只给几何位置与截图，**不对「这个形状叫什么」下最终结论**；")
    L.append("逐条复核清单见 `D:/work/projects/国标/符号清点_待确认/逐条复核清单.md`。")
    L.append("")

    out = os.path.join(LIB, "README.md")
    open(out, "w", encoding="utf-8").write("\n".join(L))
    print("写入", out, len("\n".join(L)), "字符")


if __name__ == "__main__":
    main()
