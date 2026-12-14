# -*- coding: utf-8 -*-
"""make_review_pack_current.py — 生成「当前待人工」唯一资料包（一份，无旧版）。

输出 `docs/03-核查/待人工_2026-12-14/`：
  README.md          —— 58 条总表（按需求分组）+ 每条为什么还待人工
  <需求>_<ID>/       —— 每条的图（00_位置/01_裁剪/02_放大/03_上下文/04_语义单元）

图源：旧包 待人工86_2026-12-14/ 里逐组截好（28MB），按条复制过来；
生成后旧包（86 / 58 两个目录）由调用方删除 —— 只留这一份最新的。

**已自动解决的 28 条不出现**（review_queue 已不含它们）。
"""
import csv
import glob
import json
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OLD = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14")
VERDICT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "close_review_86.json")
OUT = os.path.join(ROOT, "docs", "03-核查", "待人工_2026-12-14")

IMGS = ("00_位置.jpg", "01_裁剪.png", "02_放大.png", "03_上下文.png", "04_语义单元.png")


def old_map():
    """(需求, id) → 旧组子目录（相对 OLD）。"""
    m = {}
    for r in csv.DictReader(open(os.path.join(OLD, "总览.csv"), encoding="utf-8-sig")):
        for iid in r["ID"].split("+"):
            m[(r["需求"], iid)] = r["子目录"]
    return m


def dirname(req, iid, ctr):
    """每条一个目录名：需求简写 + ID（G68 两个契约用 L1/L2 区分）。"""
    short = {"10 L97": "L97", "2 M50": "M50", "3 G68": "G68", "4 Blanc": "Blanc",
             "5 H67A": "H67A", "6 H66A二排": "H66A二排", "7 H66A三排": "H66A三排",
             "8 557": "557", "9 761外管": "761"}.get(req, req.replace(" ", ""))
    if short == "G68":
        short = "G68_L1" if "-L-1" in ctr else "G68_L2"
    return "%s_%s" % (short, iid)


def main():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    v = json.load(open(VERDICT, encoding="utf-8"))
    vr = {(r["req"], r["id"]): r for r in v["rows"]}
    old = old_map()

    now = []
    for cp in sorted(glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json"))):
        d = json.load(open(cp, encoding="utf-8"))
        ctr = os.path.basename(os.path.dirname(cp))
        req = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(cp))))
        for x in (d.get("review_queue") or []):
            now.append((req, ctr, x))

    from collections import Counter, defaultdict
    cnt = Counter()
    for req, ctr, x in now:
        cnt[(vr.get((req, x["id"])) or {}).get("verdict", "?")] += 1

    lines = []
    lines.append("# 当前待人工 · %d 条（2026-12-14）\n" % len(now))
    lines.append("> 这是**当前**待人工的全部。\n")
    lines.append("> `review_queue` 已从 86 → %d：15 条整体读确认（ACCEPT）、13 条判为序号（seq_mark，进 aux）"
                 " —— **已解决的不在本包内**。\n" % len(now))
    lines.append("")
    lines.append("| 判定 | 条数 | 含义 |")
    lines.append("|---|---:|---|")
    desc = {
        "NEEDS_HUMAN": "整体读与契约对不上 / 读不出 —— 需要看图定",
        "GEOM_CONFLICT": "**图纸读数与 STP 数模不符**（C014）—— 不是识别问题，是客户资料矛盾",
        "NOISE": "OCR 噪声碎片",
    }
    for k, c in cnt.most_common():
        lines.append("| `%s` | %d | %s |" % (k, c, desc.get(k, "")))
    lines.append("")
    lines.append("每条一个目录（`<需求>_<ID>/`），看图：`00_位置` 整页定位 / `01_裁剪` 原样 / "
                 "`02_放大` 笔画 / `03_上下文` 本条+邻居 / `04_语义单元` 联合特写。\n")

    by_req = defaultdict(list)
    for req, ctr, x in now:
        by_req[req].append((ctr, x))

    n_copied = 0
    for req in sorted(by_req):
        lines.append("\n## %s（%d 条）\n" % (req, len(by_req[req])))
        lines.append("| ID | 契约 token | status | 为什么还待人工 | 看图 |")
        lines.append("|---|---|---|---|---|")
        for ctr, x in sorted(by_req[req], key=lambda t: t[1]["id"]):
            iid = x["id"]
            r = vr.get((req, iid)) or {}
            why = (r.get("why") or "").replace("|", "\\|")
            dn = dirname(req, iid, ctr)
            sub = old.get((req, iid))
            dpath = os.path.join(OUT, dn)
            os.makedirs(dpath, exist_ok=True)
            got = []
            if sub:
                src = os.path.join(OLD, sub)
                for f in IMGS:
                    sp = os.path.join(src, f)
                    if os.path.exists(sp):
                        shutil.copy2(sp, os.path.join(dpath, f))
                        got.append(f)
            n_copied += len(got)
            lines.append("| `%s` | `%s` | %s | %s | [%s/](%s/) |" % (
                iid, (x.get("token") or "")[:26], x.get("status"), why,
                dn, dn))
        lines.append("")

    open(os.path.join(OUT, "README.md"), "w", encoding="utf-8").write("\n".join(lines))
    print("写出 %s：%d 条，复制图片 %d 张" % (OUT, len(now), n_copied))
    print("分布:", dict(cnt))


if __name__ == "__main__":
    main()
