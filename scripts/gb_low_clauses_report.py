# -*- coding: utf-8 -*-
"""3 份 low 条款库的单独核对包（给人逐条检查用）。

为什么单独出：
  这 3 份的源文本是 OCR，版面被打乱 —— 页码、表格内编号、图注都会被误判成条款号。
  我已经按规则清掉 44 条明显噪声（1182），但**清理规则是启发式的，会误删也会漏删**。
  所以不能混在 941 条里让人以为都一样可信，必须单独摊开、逐条带可疑标记。

可疑判定（每条都给出触发原因，不写"可疑"两个字了事）：
  S1 标题含页码/章名/PAGE/说明/续表  → 页码或表格注释被当成条款
  S2 正文 < 12 字                    → 可能切错行
  S3 条款号跳号                      → 可能漏条或错位
  S4 正文里混入 ===== PAGE n =====   → 页标记没清干净
"""
import json
import os
import re

SRC = r"D:/work/projects/req-parser/docs/04-国标知识库/clauses"
OUT = r"D:/work/projects/国标/符号清点_待确认/low条款核对"
LOW = ["11822018.json", "1312006.json", "157542025.json"]


def suspect(c, prev_no):
    tags = []
    t = c["title"]
    if re.search(r"章|页|PAGE|说明|续表|表\s*\d", t[:10]):
        tags.append("S1 标题像页码/表注")
    if len(c["text"]) < 12:
        tags.append("S2 正文过短（可能切错行）")
    if "===== PAGE" in c["text"]:
        tags.append("S4 残留页标记")
    if c["level"] == 1 and not c["text"].strip():
        tags.append("S0 疑似目次（1 级条款且无正文）")
    if prev_no:
        # 同层级跳号检查
        a, b = prev_no.split("."), c["no"].split(".")
        if len(a) == len(b) and a[:-1] == b[:-1] and a[-1].isdigit() and b[-1].isdigit():
            if int(b[-1]) - int(a[-1]) > 1:
                tags.append("S3 从 %s 跳到 %s" % (prev_no, c["no"]))
    return tags


def main():
    os.makedirs(OUT, exist_ok=True)
    tot = 0
    for fn in LOW:
        d = json.load(open(os.path.join(SRC, fn), encoding="utf-8"))
        lines = ["# %s · 条款核对（low）" % d["std"], "",
                 "> 源文本是 OCR，版面被打乱。这份表是**机器切出来的原始结果**，请逐条核。",
                 "> 共 %d 条。`可疑` 列的标记含义见 README。" % len(d["clauses"]), "",
                 "| # | 条款号 | 标题 | 正文（截断 80 字） | 可疑 | 确认 |",
                 "|---:|---|---|---|---|---|"]
        prev = None
        for i, c in enumerate(d["clauses"], 1):
            tags = suspect(c, prev)
            prev = c["no"]
            body = c["text"].replace("\n", " ")[:80].replace("|", "\\|")
            lines.append("| %d | `%s` | %s | %s | %s | ☐ |" % (
                i, c["no"], c["title"].replace("|", "\\|"), body,
                "；".join(tags) if tags else "—"))
        lines += ["", "## 统计", "",
                  "| 项 | 值 |", "|---|---:|",
                  "| 条款数 | %d |" % len(d["clauses"]),
                  "| 带可疑标记 | %d |" % sum(1 for i, c in enumerate(d["clauses"])
                                            if suspect(c, d["clauses"][i - 1]["no"] if i else None)),
                  "| 源文本 | `%s` |" % d.get("source_text"),
                  ""]
        name = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", d["std"]) + ".md"
        open(os.path.join(OUT, name), "w", encoding="utf-8").write("\n".join(lines))
        tot += len(d["clauses"])
        print("%-20s %3d 条 -> %s" % (d["std"], len(d["clauses"]), name))

    readme = """# low 条款核对包

这 3 份标准的源文本是 **OCR**（PDF 无文本层，也没有 docx），版面被打乱：
页码、表格内编号、图注会被误判成条款号。我已经清掉 44 条明显噪声，
但**清理规则是启发式的，会误删也会漏删**，所以单独摊开给你核。

## 可疑标记

| 标记 | 含义 | 常见成因 |
|---|---|---|
| **S0** | 疑似目次条目 | 1 级条款、正文为空 —— 1182 前 11 条全是这种 |
| **S1** | 标题像页码/表注 | 「1 第14章」「50 第10章」「8 附录B…」 |
| **S2** | 正文过短 | 条款只写了一行就被下一条截断 |
| **S3** | 条款号跳号 | 中间某条被清掉，或 OCR 漏行 |
| **S4** | 残留页标记 | `===== PAGE 18 =====` 混进正文 |

## 怎么核

只有两种结果：
- **留**：条款号对、标题对、正文是这条的内容；
- **删**：贴错位置，或本来就不是条款（表格内容/图注）。

## 三份的已知情况

| 标准 | 条款数 | 说明 |
|---|---:|---|
| GB/T 1182-2018 | 104 | 132 页，几何公差。**符号表（表1）的 19 行已单独建档**，不在这份里 |
| GB/T 131-2006 | 26 | 39 页，表面结构。图 1~图 6 已单独建档 |
| GB/T 15754-2025 | 16 | 27 页，圆锥标注 |

**这三份的符号已经单独做过（见 `docs/04-国标知识库/symbols.json`），
这里要核的是「条款正文」，别与符号混为一谈。**
"""
    open(os.path.join(OUT, "README.md"), "w", encoding="utf-8").write(readme)
    print("\n合计 %d 条 -> %s" % (tot, OUT))


if __name__ == "__main__":
    main()
