# -*- coding: utf-8 -*-
"""truth_candidates.py — 把本地 VLM 读数整理成**人眼复核表**（不读图、不下判定）。

用户 2026-12-08 纪律：AI 不下场读图，真值靠本地 VLM 批量跑 + 人眼终审。
本脚本只做文本搬运与保守清洗，绝不替人判"图上到底写了什么"。

输入：vlm_verify.py --json 的产物（tmp/g68_l1_vlm.json 等）。
输出：一张 Markdown 复核表，位置换算 mm，附一致性标记（OK/DIFF/EMPTY 原样保留）。

用法：
  python scripts/truth_candidates.py \
      --pairs "L-1=tmp/g68_l1_vlm.json,L-2=tmp/g68_l2_vlm.json" \
      --req "3 G68" --out 解析/真值候选_人工复核.md
"""
import argparse
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

# VLM 会把 PROMPT 原文抄回（"图中写了："、"照抄，一行写完"）。
# 这里只做**保守**清洗：去行首固定回抄前缀，绝不改数字/符号本身。
ECHO_PREFIX = [
    "图中写了以下文字和符号：", "图中写了如下文字和符号：",
    "图中写的字和符号是：", "图中写的字和符号是:",
    "图中写着：", "图中写了：", "图中写了:", "图中写了",
    "照抄，一行写完。", "照抄，一行写完", "照抄一行写完。",
    "图中写了以下文字：", "图中写了以下文字和符号:",
]
MARK = {"OK": "✅", "DIFF": "⚠", "EMPTY": "∅"}


def clean(s):
    s = (s or "").strip().replace("\n", " ")
    for _ in range(3):                      # 最多剥 3 层嵌套回抄
        hit = False
        for p in ECHO_PREFIX:
            if s.startswith(p):
                s = s[len(p):].strip()
                hit = True
                break
        if not hit:
            break
    return s.strip('"「」“” ') or "（无）"


def mm(bbox):
    b = bbox or [0, 0, 0, 0]
    if b[2] <= b[0] or b[3] <= b[1]:
        return "—"
    return "%.0f,%.0f" % ((b[0] + b[2]) / 2 / 300 * 25.4,
                          (b[1] + b[3]) / 2 / 300 * 25.4)


def esc(s):
    return str(s or "").replace("|", "/").replace("\n", " ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", required=True,
                    help="标签=路径,标签=路径（如 L-1=tmp/x.json,L-2=tmp/y.json）")
    ap.add_argument("--req", default="需求")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    pairs = []
    for item in a.pairs.split(","):
        if "=" not in item:
            continue
        label, path = item.split("=", 1)
        pairs.append((label.strip(), path.strip()))

    L = ["# %s · 本地 VLM 真值候选复核表" % a.req, "",
         "> 数据源：本地 VLM 批量读每条标注区，`scripts/vlm_verify.py` 生成。",
         "> AI 未读图、未下判定；下表是**候选**，请人眼终审。",
         "> VLM 读数已做保守清洗（去 `图中写了：` 等回抄前缀），原样见对应 JSON。",
         "> 口径：一处裁剪区可能对应多条契约（同名并列），VLM 读的是整个裁剪区。", ""]

    total = 0
    for label, path in pairs:
        if not os.path.exists(path):
            L += ["## %s（缺文件 %s）" % (label, path), ""]
            continue
        d = json.load(open(path, encoding="utf-8"))
        total += len(d)
        L += ["## %s（%d 处候选）" % (label, len(d)), "",
              "| # | 位置mm | 契约读数 | VLM 读数（候选） | 一致 |",
              "|---:|---|---|---|---|"]
        for i, r in enumerate(d, 1):
            mark = MARK.get(r.get("agree"), r.get("agree", "—"))
            L.append("| %d | %s | `%s` | %s | %s |" % (
                i, mm(r.get("bbox")), esc(r.get("contract"))[:40],
                esc(clean(r.get("vlm")))[:70], mark))
        L.append("")

    out = a.out or "真值候选复核.md"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("写出 %s（%d 行，%d 处候选）" % (out, len(L), total))


if __name__ == "__main__":
    main()