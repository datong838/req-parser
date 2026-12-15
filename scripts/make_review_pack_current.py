# -*- coding: utf-8 -*-
"""make_review_pack_current.py — 生成「当前待人工」唯一资料包（一份，无旧版）。

输出 `docs/03-核查/待人工_2026-12-14/`：
  README.md          —— 当前 review_queue 全量（58 条）按需求分组的表
  <需求>_<ID>/       —— 每条一个目录：
      00_位置.jpg       整页定位（红框）
      01_裁剪.png       本条 + **pad 90px**（2026-12-14：pad=20 会把下方引线箭头/圆孔裁掉）
      02_放大.png       3x 笔画
      03_上下文.png     本条∪邻居 联合截图（pad 90）
      04_语义单元.png   语义单元全部成员 联合特写 600dpi
      说明.md           当前读数 / 为什么待人工 / 整体读 / **中文语义描述**

**已自动解决的 28 条不出现**（review_queue 已不含它们）。
直接读源 PDF 渲染，不依赖任何旧包。
"""
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import make_review_pack as V1          # noqa: E402  渲染/邻居
import semantic_unit as SU             # noqa: E402
from kb.semantic import describe       # noqa: E402 中文语义描述

DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
VERDICT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "close_review_86.json")
MANUAL = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "manual_corrections.json")
MANUAL = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "manual_corrections.json")
OUT = os.path.join(ROOT, "docs", "03-核查", "待人工_2026-12-14")

SHORT = {"10 L97": "L97", "2 M50": "M50", "3 G68": "G68", "4 Blanc": "Blanc",
         "5 H67A": "H67A", "6 H66A二排": "H66A二排", "7 H66A三排": "H66A三排",
         "8 557": "557", "9 761外管": "761"}


def dirname(req, iid, ctrn):
    short = SHORT.get(req, req.replace(" ", ""))
    if short == "G68":
        short = "G68_L1" if "-L-1" in ctrn else "G68_L2"
    return "%s_%s" % (short, iid)


def main():
    v = json.load(open(VERDICT, encoding="utf-8"))
    vr = {(r["req"], r["id"]): r for r in v["rows"]}
    manual = {}
    if os.path.exists(MANUAL):
        for m in (json.load(open(MANUAL, encoding="utf-8")).get("rows") or []):
            manual[(m.get("req"), m.get("id"))] = m
    manual = {}
    if os.path.exists(MANUAL):
        for m in (json.load(open(MANUAL, encoding="utf-8")).get("rows") or []):
            manual[(m.get("req"), m.get("id"))] = m

    os.makedirs(OUT, exist_ok=True)

    now = []
    for cp in sorted(glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json"))):
        d = json.load(open(cp, encoding="utf-8"))
        ctr = os.path.dirname(cp)
        ctrn = os.path.basename(ctr)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr)))
        items = d.get("items") or []
        if not items:
            continue
        src = V1.find_source(req, ctr)
        c0 = items[0].get("coord") or {}
        page_size = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))
        units = SU.build_units(items)
        for x in (d.get("review_queue") or []):
            now.append((req, ctrn, x))
            iid = x["id"]
            b = x.get("bbox") or [0, 0, 0, 0]
            page = x.get("page") or 1
            r = vr.get((req, iid)) or {}
            why = (r.get("why") or "").replace("整体读与契约对不上", "整体读与当前读数对不上")
            read = r.get("best_read") or ""
            desc_read = describe(read) if read else ""
            man = manual.get((req, iid)) or {}
            desc = (man.get("semantic") or desc_read) if man else desc_read
            dn = dirname(req, iid, ctrn)
            idir = os.path.join(OUT, dn)
            os.makedirs(idir, exist_ok=True)

            unit = next((u for u in units if any(m.get("id") == iid for m in u["members"])), None)
            ub = (unit or {}).get("bbox") or b
            nb = V1.neighbors(items, b, exclude_id=iid) if src else []

            if src and b != [0, 0, 0, 0]:
                V1.render_page_with_box(src, page, b, os.path.join(idir, "00_位置.jpg"), page_size)
                # pad 20 → 90：把引线箭头、下游圆孔/形位框都带进来（用户 2026-12-14 指出）
                V1.render(src, page, b, os.path.join(idir, "01_裁剪.png"),
                          pad_px=90, dpi=300, page_size=page_size)
                V1.render(src, page, b, os.path.join(idir, "02_放大.png"),
                          pad_px=10, dpi=900, page_size=page_size)
                V1.render_semantic(src, page, b, nb, os.path.join(idir, "03_上下文.png"),
                                   page_size, pad=90, dpi=300, max_nb=4)
                V1.render_semantic(src, page, ub, [], os.path.join(idir, "04_语义单元.png"),
                                   page_size, pad=50, dpi=600, max_nb=0)

            votes = x.get("votes") or {}
            L = []
            L.append("# %s · %s\n" % (req, iid))
            L.append("## 各家读数（谁读的）\n")
            L.append("| 来源 | 读数 |")
            L.append("|---|---|")
            for _ek, _ev in votes.items():
                L.append("| %s | `%s` |" % (_ek, str(_ev).replace("|", "\\|")[:40]))
            L.append("")
            L.append("- 状态 `%s` · conf %s · kind %s" % (
                x.get("status"), x.get("conf"), x.get("kind") or "-"))
            L.append("- 为什么还待人工：%s" % why)
            L.append("")
            L.append("## 语义单元整体读（qwen）\n")
            L.append("`%s`\n" % read)
            if man:
                L.append("## 人工核对（%s）\n" % (man.get("by") or "用户"))
                if man.get("read"):
                    L.append("- 读数：`%s`" % man["read"])
                if man.get("target"):
                    L.append("- **这段读数/描述的对象（引线指向）**：%s" % man["target"])
                if man.get("semantic"):
                    L.append("- 中文语义描述：%s" % man["semantic"])
                L.append("")
            L.append("## 中文语义描述（从整体读）\n")
            L.append(desc_read or "（整体读未给出可描述的语义）")
            L.append("")
            L.append("> 读数 ≠ 真值：这是某一家引擎（上表左列）读到的字，"
                     "对不上不代表它错、对得上也不代表它对。")
            L.append("")
            L.append("## 看图")
            L.append("")
            L.append("| 文件 | 看什么 |")
            L.append("|---|---|")
            L.append("| `00_位置.jpg` | 整页 + 红框 |")
            L.append("| `01_裁剪.png` | 本条 pad 90px（含引线/箭头/邻近图形） |")
            L.append("| `02_放大.png` | 3× 笔画 |")
            L.append("| `03_上下文.png` | 本条 ∪ 邻居，红=本条，蓝=邻居 |")
            L.append("| `04_语义单元.png` | 语义单元全成员联合特写（600dpi） |")
            open(os.path.join(idir, "说明.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

    from collections import Counter, defaultdict
    cnt = Counter((vr.get((r, x["id"])) or {}).get("verdict", "?") for r, c, x in now)

    lines = []
    lines.append("# 当前待人工 · %d 条（2026-12-14）\n" % len(now))
    lines.append("> 这是**当前**待人工的全部。`review_queue` 已从 86 → %d（15 条整体读确认 ACCEPT、"
                 "13 条判为序号 seq_mark）—— **已解决的不在本包内**。\n" % len(now))
    lines.append("> **表里「当前读数」只是 votes 里某一家引擎的读数**（每条 `说明.md` 的「各家读数」表列了谁读的）；"
                 "它不是契约值、不是标准答案 —— 这一条正是因为「机器拿不准」才进待人工。\n")
    lines.append("")
    lines.append("| 判定 | 条数 | 含义 |")
    lines.append("|---|---:|---|")
    desc = {"NEEDS_HUMAN": "整体读与当前读数对不上 / 读不出 —— 需要看图定",
            "GEOM_CONFLICT": "**图纸读数与 STP 数模不符**（C014）—— 不是识别问题，是客户资料矛盾",
            "NOISE": "OCR 噪声碎片"}
    for k, c in cnt.most_common():
        lines.append("| `%s` | %d | %s |" % (k, c, desc.get(k, "")))
    lines.append("")
    lines.append("每条一个目录（`<需求>_<ID>/`），内有 5 张图 + `说明.md`（含当前读数 / 原因 / "
                 "整体读 / 中文语义描述）。\n")

    by_req = defaultdict(list)
    for req, ctrn, x in now:
        by_req[req].append((ctrn, x))
    for req in sorted(by_req):
        lines.append("\n## %s（%d 条）\n" % (req, len(by_req[req])))
        lines.append("| ID | 当前读数 | status | 为什么还待人工 | 看图 |")
        lines.append("|---|---|---|---|---|")
        for ctrn, x in sorted(by_req[req], key=lambda t: t[1]["id"]):
            iid = x["id"]
            r = vr.get((req, iid)) or {}
            why = (r.get("why") or "").replace("整体读与契约对不上", "整体读与当前读数对不上").replace("|", "\\|")
            dn = dirname(req, iid, ctrn)
            lines.append("| `%s` | `%s` | %s | %s | [`%s/`](%s/) |" % (
                iid, (x.get("token") or "")[:26], x.get("status"), why, dn, dn))
        lines.append("")

    open(os.path.join(OUT, "README.md"), "w", encoding="utf-8").write("\n".join(lines))
    print("写出 %s：%d 条" % (OUT, len(now)))
    print("分布:", dict(cnt))


if __name__ == "__main__":
    main()
