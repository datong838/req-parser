# -*- coding: utf-8 -*-
"""make_review_pack_v3.py — 生成「剩余待人工」核查包。

86 条 → write 回 28 条（15 ACCEPT + 13 序号改域）→ 剩 58 条。

产出目录 docs/03-核查/待人工58_2026-12-14/：
  README.md —— 总表：需求/ID/token/status/为什么还留着/旧包截图在哪
  （图片不重复拷贝：旧包 77 组已逐条截好，README 里给相对路径）

用法：
    python scripts/make_review_pack_v3.py
"""
import csv
import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
VERDICT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "close_review_86.json")
OLD_DIR = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14")
OUT_DIR = os.path.join(ROOT, "docs", "03-核查", "待人工58_2026-12-14")

# 旧包总览：id → 子目录
def old_index():
    m = {}
    p = os.path.join(OLD_DIR, "总览.csv")
    for r in csv.DictReader(open(p, encoding="utf-8-sig")):
        for iid in r["ID"].split("+"):
            m[(r["需求"], iid)] = r["子目录"]
    return m


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    v = json.load(open(VERDICT, encoding="utf-8"))
    rows = { (r["req"], r["id"]): r for r in v["rows"] }
    old = old_index()

    # 当前契约里仍在 review_queue 的
    now = []
    for cp in sorted(glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json"))):
        d = json.load(open(cp, encoding="utf-8"))
        ctr = os.path.basename(os.path.dirname(cp))
        req = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(cp))))
        for x in (d.get("review_queue") or []):
            now.append((req, ctr, x))

    lines = []
    lines.append("# 剩余待人工 · 58 条（2026-12-14）\n")
    lines.append("> 86 条已自动定 28 条（15 条整体读确认 ACCEPT，13 条判为序号 seq_mark），剩 58 条需要你看。\n")
    lines.append("> 每条都给了「为什么机器还定不了」，图沿用 `../待人工86_2026-12-14/` 的裁剪（同一张图不重复放）。\n")
    lines.append("")

    from collections import Counter, defaultdict
    cnt = Counter()
    for req, ctr, x in now:
        r = rows.get((req, x["id"])) or {}
        cnt[r.get("verdict", "?")] += 1

    lines.append("## 总览\n")
    lines.append("| 判定 | 条数 | 含义 |")
    lines.append("|---|---:|---|")
    desc = {
        "NEEDS_HUMAN": "整体读与契约对不上 / 读不出 —— 需要你看图定",
        "GEOM_CONFLICT": "**图纸读数与 STP 数模不符**（C014）—— 不是识别问题，是客户资料矛盾",
        "NOISE": "OCR 噪声碎片",
    }
    for k, c in cnt.most_common():
        lines.append("| `%s` | %d | %s |" % (k, c, desc.get(k, "")))
    lines.append("")

    # 按需求分组
    by_req = defaultdict(list)
    for req, ctr, x in now:
        by_req[req].append((ctr, x))

    for req in sorted(by_req):
        lines.append("\n## %s（%d 条）\n" % (req, len(by_req[req])))
        lines.append("| ID | 契约 token | status | 为什么还待人工 | 看哪张图 |")
        lines.append("|---|---|---|---|---|")
        for ctr, x in sorted(by_req[req], key=lambda t: t[1]["id"]):
            r = rows.get((req, x["id"])) or {}
            why = (r.get("why") or "").replace("|", "\\|")
            sub = old.get((req, x["id"]))
            if sub:
                link = "../待人工86_2026-12-14/%s/" % sub
                see = "[图目录](%s)" % link
            else:
                see = "(旧包无)"
            lines.append("| `%s` | `%s` | %s | %s | %s |" % (
                x["id"], (x.get("token") or "")[:26], x.get("status"), why, see))
        lines.append("")

    lines.append("\n---\n")
    lines.append("## 已自动定的 28 条（不用你看）\n")
    lines.append("| verdict | 条数 | 做法 |")
    lines.append("|---|---:|---|")
    lines.append("| CONFIRMED_UNIT_READ | 10 | 整体读里抽到**同签名**（kind/nominal/count/tol 全等）→ 加 `qwen_l2b#unitread` 票 → ACCEPT |")
    lines.append("| CONFIRMED_LOOSE | 5 | 同值异写（`3/8-∅5.8±0.2`↔`38-∅5.8±0.2`、`4-5.2±0.1`↔`3/4-5.2±0.1`）→ ACCEPT |")
    lines.append("| SEQ_INDEX | 13 | 整体读里是「序号+值」结构 → domain→`seq_mark`（进 aux_queue，不占标注队列） |")
    lines.append("")
    lines.append("落地：`review_queue` **86 → 58**；`scripts/apply_review_verdict.py`；依据 `tables/close_review_86.json`。\n")

    p = os.path.join(OUT_DIR, "README.md")
    open(p, "w", encoding="utf-8").write("\n".join(lines))
    print("写出 %s（%d 条）" % (p, len(now)))
    print("分布:", dict(cnt))


if __name__ == "__main__":
    main()
