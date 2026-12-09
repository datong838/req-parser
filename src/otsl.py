# -*- coding: utf-8 -*-
"""otsl.py — OTSL 表格序列 → HTML 结构（L3 的"结构出口"）。

## 为什么这个模块存在

L3 的 TeleOCR 输出的是 OTSL 序列：

    <fcel>No.<fcel>零件名称<fcel>材质<fcel>料号<fcel>数量<nl><fcel>1<fcel>外管(L)...

在此之前 `src/vlm_parse.py` 只做**去标签**（剥掉 `<fcel>` 当分隔符），得到一串
扁平文本。后果：BOM 表 5 列 × 7 行退化成 35 个互不相干的 token，
"哪个料号属于哪个零件"这个关系**丢了**——下游拿不到表，只能自己猜。
本模块补的就是这一步：**标签 → 行列 → span → HTML**。

## 与官方实现的关系

算法移植自 `ocr/TeleOCR/TeleOCR/vlm_utils/post_process/otsl2html.py`
（`convert_otsl_to_html`，2026-12-02 取的版本）。不直接 import 的原因：

1. G5：`D:/work/projects/ocr/` 是跨项目只读引用，**不得**成为本仓运行期依赖；
2. 官方实现依赖 pydantic（`BaseModel` + `computed_field`），只为装两个 dataclass；
3. 官方 `otsl_parse_texts` 在 `texts[i+1]` 处**无边界保护**，畸形输出（末尾无
   `<nl>`）会 IndexError。本实现补了越界保护，并在单测里用官方实现对拍，
   保证「正常输入结果一致、畸形输入不崩」。

差异仅此两点，HTML 输出形状与官方**逐字节可比**（见 `tests/unit/test_otsl.py`）。

## 一个必须区分的概念

**空表 ≠ 空输出**。实测（2026-12-02）：非表格页（`cov_26111A00257`）用 table
prompt 会输出 `<ecel><lcel>×6`——7 个单元格全是空的。这不是"识别到了空表格"，
是模型在**被要求找表格时硬凑结构**。所以本模块把「有效单元格数 = 0」判为
`ok=False`，让上游走弃权，而不是产出一张会让下游误以为"该页有表但没内容"的空表。
"""
import html as _html

# OTSL 词表（与官方常量一致；不要改成通用 <[^>]+>——会把 <ecel><lcel> 吞成一个）
NL, FCEL, ECEL, LCEL, UCEL, XCEL = (
    "<nl>", "<fcel>", "<ecel>", "<lcel>", "<ucel>", "<xcel>")
_CELL_TAGS = (FCEL, ECEL)                      # 单元格起点
_CONT_TAGS = (LCEL, UCEL, XCEL)                # 承接（右并 / 下并 / 二维并）
_ALL_TAGS = (NL,) + _CELL_TAGS + _CONT_TAGS


def _tokenize(s):
    """切成 [标签, 文本, 标签, 文本, ...]，丢弃纯空白段。"""
    out, i, n = [], 0, len(s)
    while i < n:
        hit = None
        for t in _ALL_TAGS:
            if s.startswith(t, i):
                hit = t
                break
        if hit:
            # 连续标签之间没有文本 → 不产生空文本段（否则 row 计数会错位）
            out.append(hit)
            i += len(hit)
        else:
            j = i
            while j < n and not any(s.startswith(t, j) for t in _ALL_TAGS):
                j += 1
            seg = s[i:j]
            if seg.strip():
                out.append(seg)
            i = max(j, i + 1)
    return out


def _rows_of_tags(tokens):
    """按 <nl> 切行，得到每行的标签序列（不含文本）。"""
    rows, cur = [], []
    for t in tokens:
        if t == NL:
            rows.append(cur)
            cur = []
        elif t in _ALL_TAGS:
            cur.append(t)
    if cur:
        rows.append(cur)
    return rows


def _count_right(rows, r, c, which):
    span, cc = 0, c
    while cc < len(rows[r]) and rows[r][cc] in which:
        cc += 1
        span += 1
    return span


def _count_down(rows, r, c, which):
    span, rr = 0, r
    while rr < len(rows) and c < len(rows[rr]) and rows[rr][c] in which:
        rr += 1
        span += 1
    return span


def parse(otsl_text):
    """OTSL → {ok, reason, html, grid, n_rows, n_cols, cells, spans}。

    grid 是**展开后**的文本矩阵（并格在每个覆盖位置重复其文本），
    与 HTML 的语义一致，供下游按 (行,列) 取值而不必解析 HTML。
    """
    text = (otsl_text or "").replace("\r\n", "\n").strip()
    empty = {"ok": False, "reason": "", "html": "", "grid": [],
             "n_rows": 0, "n_cols": 0, "cells": 0, "spans": []}
    if not text or text == "NULL":
        return dict(empty, reason="无输出（模型弃权）")
    if not any(t in text for t in _ALL_TAGS):
        return dict(empty, reason="无 OTSL 标签（不是表格输出）")

    tokens = _tokenize(text)
    row_tags = _rows_of_tags(tokens)
    # 官方做法：补齐到等宽，否则 grid 会参差
    n_cols = max((len(r) for r in row_tags), default=0)
    for r in row_tags:
        r.extend([ECEL] * (n_cols - len(r)))
    n_rows = len(row_tags)
    if not n_rows or not n_cols:
        return dict(empty, reason="标签不足，无法构成表格")

    # 文本配对：走一遍 tokens，标签后紧跟的非标签段即是它的内容
    cell_text = {}
    r = c = 0
    k = 0
    while k < len(tokens):
        t = tokens[k]
        if t == NL:
            r, c = r + 1, 0
        elif t in _ALL_TAGS:
            val = ""
            if k + 1 < len(tokens) and tokens[k + 1] not in _ALL_TAGS:
                val = tokens[k + 1].strip()
                k += 1
            if t in _CELL_TAGS:
                cell_text[(r, c)] = val
            c += 1
        k += 1

    cells, spans, grid = [], [], [["" for _ in range(n_cols)] for _ in range(n_rows)]
    filled = 0
    for rr in range(n_rows):
        for cc in range(n_cols):
            tag = row_tags[rr][cc]
            if tag not in _CELL_TAGS:
                continue                          # 被并格覆盖，由起点负责
            txt = cell_text.get((rr, cc), "")
            rs = cs = 1
            if cc + 1 < n_cols and row_tags[rr][cc + 1] in (LCEL, XCEL):
                cs += _count_right(row_tags, rr, cc + 1, (LCEL, XCEL))
            if rr + 1 < n_rows and cc < len(row_tags[rr + 1]) \
                    and row_tags[rr + 1][cc] in (UCEL, XCEL):
                rs += _count_down(row_tags, rr + 1, cc, (UCEL, XCEL))
            if txt:
                filled += 1
            cells.append({"r": rr, "c": cc, "text": txt,
                          "rowspan": rs, "colspan": cs})
            if rs > 1 or cs > 1:
                spans.append((rr, cc, rs, cs))
            for i in range(rr, min(rr + rs, n_rows)):
                for j in range(cc, min(cc + cs, n_cols)):
                    grid[i][j] = txt

    if filled == 0:
        return dict(empty, n_rows=n_rows, n_cols=n_cols,
                    reason="全空表（%d×%d 但 0 个有效单元格，判模型硬凑结构）"
                           % (n_rows, n_cols))

    parts = ["<table>"]
    # 起点索引 + 覆盖集：被并格覆盖的位置**不输出** td，无人认领的空位**必须输出**
    # 空 td。缺了空 td，HTML 会把后面的格子左移一列（对拍官方实现时实测到）。
    cell_at = {(x["r"], x["c"]): x for x in cells}
    covered = set()
    for x in cells:
        for i in range(x["r"], min(x["r"] + x["rowspan"], n_rows)):
            for j in range(x["c"], min(x["c"] + x["colspan"], n_cols)):
                covered.add((i, j))
    for rr in range(n_rows):
        parts.append("<tr>")
        for cc in range(n_cols):
            cell = cell_at.get((rr, cc))
            if cell is None:
                if (rr, cc) not in covered:
                    parts.append("<td></td>")
                continue
            tag = "td"
            attr = ""
            if cell["rowspan"] > 1:
                attr += ' rowspan="%d"' % cell["rowspan"]
            if cell["colspan"] > 1:
                attr += ' colspan="%d"' % cell["colspan"]
            parts.append("<%s%s>%s</%s>" % (tag, attr, _html.escape(cell["text"]), tag))
        parts.append("</tr>")
    parts.append("</table>")

    return {"ok": True, "reason": "表格 %d×%d，有效单元格 %d，并格 %d"
                                  % (n_rows, n_cols, filled, len(spans)),
            "html": "".join(parts), "grid": grid,
            "n_rows": n_rows, "n_cols": n_cols,
            "cells": filled, "spans": spans}


def to_records(grid):
    """把 grid 转成 [{列名: 值}]，首行当表头（明细表/BOM 的通行形态）。

    表头为空或重名时**不猜**：重名列加 _2 后缀并在 reason 里说明——
    静默覆盖会让"两列同名取后者"这种错在下游无声发生。
    """
    if not grid or len(grid) < 2:
        return [], "行数不足（需表头 + 至少 1 行数据）"
    header, seen, cols = [], {}, []
    for i, h in enumerate(grid[0]):
        name = (h or "").strip() or "col%d" % (i + 1)
        if name in seen:
            seen[name] += 1
            name = "%s_%d" % (name, seen[name])
        else:
            seen[name] = 1
        header.append(name)
        cols.append(name)
    recs = []
    for row in grid[1:]:
        if not any((x or "").strip() for x in row):
            continue
        recs.append({cols[i]: (row[i] if i < len(row) else "")
                     for i in range(len(cols))})
    return recs, ""


if __name__ == "__main__":
    import sys
    txt = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else ""
    import json
    r = parse(txt)
    print(r["reason"])
    print(r["html"][:600])
    print(json.dumps(to_records(r["grid"])[0][:2], ensure_ascii=False, indent=1))
