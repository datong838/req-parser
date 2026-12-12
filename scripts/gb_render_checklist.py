# -*- coding: utf-8 -*-
"""生成「逐条复核清单」——给人一次性点头用的一页纸。

放在过程目录（D:/work/projects/国标/符号清点_待确认/），**不进 docs/04-国标知识库**。
格式参照 docs/03-剩余问题详查/03-待人工90条：一条一行，带中文名 + 截图 + 确认框。
"""
import json
import os

LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"
OUT_DIR = r"D:/work/projects/国标/符号清点_待确认"

DOMAIN_ORDER = [
    ("dimension", "尺寸注法（GB/T 4458.4-2003 表 A.1）"),
    ("geometric_tolerance", "几何公差（GB/T 1182-2018 表 1）"),
    ("surface_texture", "表面结构（GB/T 131-2006 图 1~图 6）"),
]


def main():
    sym = json.load(open(os.path.join(LIB, "symbols.json"), encoding="utf-8"))
    con = json.load(open(os.path.join(LIB, "conventions.json"), encoding="utf-8"))

    L = []
    L.append("# 国标知识库 · 逐条复核清单")
    L.append("")
    L.append("> 用途：**一次点头，把 `confirmed: false` 全部改 true**。")
    L.append("> 机器只给「几何位置 + 截图 + 从条款转写的描述」，**不对形状叫什么下最终结论**。")
    L.append("> 你只需要做一件事：看截图，判断「中文名对不对、几何描述对不对」。")
    L.append("")
    L.append("## 怎么确认")
    L.append("")
    L.append("每行末尾有 `☐`，改法三种：")
    L.append("")
    L.append("- `☑` = 对，直接确认；")
    L.append("- `✎ 改成：xxx` = 中文名或描述要改；")
    L.append("- `✗` = 这条不该收（重复 / 不属于符号）。")
    L.append("")
    L.append("截图在 `docs/04-国标知识库/figures/` 下，文件名与下表「图」列一致。")
    L.append("")

    total = 0
    for dom, title in DOMAIN_ORDER:
        items = [(k, v) for k, v in sym["symbols"].items() if v.get("domain") == dom]
        L.append("## %s —— %d 条" % (title, len(items)))
        L.append("")
        if dom == "dimension":
            L.append("| # | 中文名 | 有字符 | 几何描述（机器草案） | 图 | 确认 |")
            L.append("|---:|---|---|---|---|---|")
            for i, (k, v) in enumerate(sorted(items, key=lambda x: x[1]["figure"]), 1):
                L.append("| %d | **%s** | %s | %s | `%s` | ☐ |" % (
                    i, v["cn_name"], "是 `%s`" % (v.get("canonical") or "") if v["has_char"] else "**否**",
                    v["geometry"], os.path.basename(v["figure"])))
        elif dom == "geometric_tolerance":
            L.append("| # | 中文名 | 组 | 条款 | 几何描述（机器草案） | 图 | 确认 |")
            L.append("|---:|---|---|---|---|---|---|")
            for i, (k, v) in enumerate(sorted(items, key=lambda x: x[1]["figure"]), 1):
                cl = v["source"]["clause"]
                if v.get("clause_note"):
                    cl += " ⚠"
                L.append("| %d | **%s** | %s | `%s` | %s | `%s` | ☐ |" % (
                    i, v["cn_name"], v["group_cn"].split("（")[0], cl,
                    v["geometry"], os.path.basename(v["figure"])))
        else:
            L.append("| # | 中文名 | 图号 | 几何描述（转写自条款原文） | 图 | 确认 |")
            L.append("|---:|---|---|---|---|---|")
            for i, (k, v) in enumerate(sorted(items, key=lambda x: x[1].get("figure_no", "")), 1):
                L.append("| %d | **%s** | %s | %s | `%s` | ☐ |" % (
                    i, v["cn_name"], v["figure_no"], v["geometry"],
                    os.path.basename(v["figure"])))
        L.append("")
        total += len(items)

    # 需要特别留意的（歧义 / 条款待核 / 同形）
    L.append("## 需要你多看一眼的 %d 条" % sum(
        1 for v in sym["symbols"].values() if v.get("ambiguity") or v.get("clause_note") or v.get("same_shape_as")))
    L.append("")
    L.append("| 中文名 | 为什么特殊 |")
    L.append("|---|---|")
    for k, v in sym["symbols"].items():
        why = []
        if v.get("ambiguity"):
            why.append("歧义：" + v["ambiguity"])
        if v.get("clause_note"):
            why.append("条款号待核：" + v["clause_note"])
        if v.get("same_shape_as"):
            why.append("与 `%s` 同形（标准在三组各列一次）" % v["same_shape_as"])
        if why:
            L.append("| **%s** | %s |" % (v["cn_name"], " ／ ".join(why)))
    L.append("")

    # 规约库
    L.append("## 表示法 / 画法规约 —— %d 条（只需确认「页号对不对」）" % len(con["entries"]))
    L.append("")
    L.append("这 %d 条不是符号，是「去哪一页看规则」。你只需要抽查页号，不用逐条核语义。" % len(con["entries"]))
    L.append("")
    L.append("| 编号 | 中文名 | 标准 | 页 | 确认 |")
    L.append("|---|---|---|---|---|")
    for k, v in con["entries"].items():
        pg = ", ".join(str(p) for p in v["pages"])
        # 只有页码真的变了才标「已修正」；G03 核对后与原值一致，不标
        changed = v.get("page_fix_note") and v["pages"] != v.get("pages_in_dossier")
        mark = " ⚠已修正" if changed else ""
        L.append("| `%s` | %s | %s | p%s%s | ☐ |" % (
            v["code"], v["title"], v["std"], pg, mark))
    L.append("")
    L.append("**已修正的页码（3 条）**：")
    L.append("")
    for k, v in con["entries"].items():
        if v.get("page_fix_note"):
            L.append("- `%s`：原写 p%s → 实测 p%s。%s" % (
                v["code"], ",".join(str(p) for p in v["pages_in_dossier"]),
                ",".join(str(p) for p in v["pages"]), v["page_fix_note"]))
    L.append("")
    L.append("## 合计")
    L.append("")
    L.append("| 项 | 数 |")
    L.append("|---|---:|")
    L.append("| 符号（逐条看图确认） | %d |" % total)
    L.append("| 规约（只需抽查页号） | %d |" % len(con["entries"]))
    L.append("| 合计待确认 | **%d** |" % (total + len(con["entries"])))

    out = os.path.join(OUT_DIR, "逐条复核清单.md")
    open(out, "w", encoding="utf-8").write("\n".join(L))
    print("写入", out, "| 符号", total, "规约", len(con["entries"]))


if __name__ == "__main__":
    main()
