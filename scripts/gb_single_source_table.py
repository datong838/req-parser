# -*- coding: utf-8 -*-
"""把 62 条单源逐条做聚焦重读，输出人可看的对照表。

只做诊断：调 probe_single_source（hunyuan_l2 + qwen_l2b 各读一次，pad30/3x），
把「契约 token / hunyuan 读数 / qwen 读数 / 数值是否一致」并排列出。

**不改契约、不改判定**。表交给人判断哪条能双源确认。

为什么 3x + pad30：与 symbol_refill 同口径（D-14 验证过这个裁剪参数最稳）。
"""
import glob
import json
import os
import subprocess
import sys

ROOT = r"D:/work/projects/req-parser"
DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT = os.path.join(ROOT, "docs", "02-执行", "单源62条重读对照_2026-12-14.md")


def norm_num(s):
    """只比数字序列，忽略文字描述差异（模型会说"图中写了…"）。"""
    import re
    return re.findall(r"\d+(?:\.\d+)?", s or "")


def main():
    rows = []
    for d in sorted(glob.glob(os.path.join(DEMAND, "*", "解析", "*"))):
        if not os.path.isdir(d):
            continue
        cf = os.path.join(d, "contract.json")
        if not os.path.exists(cf):
            continue
        try:
            doc = json.load(open(cf, encoding="utf-8"))
        except Exception:
            continue
        n_single = sum(1 for x in (doc.get("review_queue") or [])
                       if x.get("status") == "SINGLE")
        if not n_single:
            continue
        print("[%s] 单源 %d 条，重读中…" % (os.path.basename(d)[:28], n_single), flush=True)
        r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "probe_single_source.py"),
                            "--run", d, "--limit", str(n_single), "--json"],
                           capture_output=True, text=True, encoding="utf-8", errors="ignore")
        try:
            data = json.loads(r.stdout[r.stdout.index("["):])
        except Exception:
            print("   解析失败: %s" % (r.stdout[-200:] or r.stderr[-200:]))
            continue
        req = os.path.basename(os.path.dirname(os.path.dirname(d)))
        for x in data:
            tk = norm_num(x.get("token"))
            h = norm_num(x.get("hunyuan"))
            q = norm_num(x.get("qwen"))
            # 严格口径：契约 token 的数字序列，必须**完整出现**在两家重读里，且两家一致。
            # 不用 probe 自带的 num_agree —— 它只要"有交集"就算一致，
            # 实测 `28` vs `288`、`1` vs `1/20` 都被判成一致（虚高）。
            # 正确口径：契约里的数字序列必须**连续出现**在两家重读里（允许前后带前缀，
            # 那是图上的符号编号，golden 里明确写着"三角内 1 是焊接符号编号"）。
            # 完全相等会误杀（pad=0 重读仍是 `√34-5.2±0.1`，因为 √3 就在 bbox 内）；
            # probe 的"有交集"又太松（`28` vs `288` 也算过）。
            def has_sub(seq, sub):
                if not sub:
                    return False
                n = len(sub)
                return any(seq[i:i + n] == sub for i in range(len(seq) - n + 1))
            strict = bool(tk) and has_sub(h, tk) and has_sub(q, tk)
            loose = x.get("num_agree")
            rows.append({"req": req, "page": x.get("page"), "token": x.get("token"),
                         "hunyuan": x.get("hunyuan"), "qwen": x.get("qwen"),
                         "agree": strict, "loose": loose})

    ok = sum(1 for x in rows if x["agree"])
    L = ["# 单源条目聚焦重读对照（2026-12-14）", "",
         "> **只做诊断**：契约 token / hunyuan_l2 重读 / qwen_l2b 重读 三者并列。",
         "> 裁剪口径 pad30 + 3x（与 symbol_refill 一致）。**未改契约、未改判定。**", "",
         "## 汇总", "",
         "| 项 | 值 |", "|---|---:|",
         "| 单源条目 | %d |" % len(rows),
         "| **可佐证**（契约数字序列连续出现在两家重读里） | **%d（%.0f%%）** |" % (
             ok, ok / len(rows) * 100 if rows else 0),
         "| 仅宽松一致（probe 原口径，有交集即算） | %d |" % sum(
             1 for x in rows if x.get("loose") and not x["agree"]),
         "| 不一致 | %d |" % (len(rows) - ok), "",
         "> **为什么不用 probe 自带的 num_agree**：它的口径是「数字有交集」——",
         "> `28` vs `288`、`1` vs `1/20` 都会被判一致。本表改为「契约 token 的数字序列",
         "> 必须完整出现在两家重读里，且两家相同」。", "",
         "## 逐条", "",
         "| 需求 | 页 | 契约 token | hunyuan 重读 | qwen 重读 | 一致 |",
         "|---|---|---|---|---|---|"]
    for x in sorted(rows, key=lambda y: (y["req"], y["page"], y["token"])):
        L.append("| %s | %s | `%s` | %s | %s | %s |" % (
            x["req"][:12], x["page"], x["token"],
            (x["hunyuan"] or "").replace("|", "/")[:34],
            (x["qwen"] or "").replace("|", "/")[:34],
            "✅" if x["agree"] else "⚠"))
    L += ["", "## 怎么用这张表", "",
          "- ✅ 的：两家独立读到同一数值 → 可作双源确认的依据（仍需人过一眼原文）",
          "- ⚠ 的：两家不一致或模型说\"图里没有\" → 保持待人工",
          "- **注意**：重读内容常带前缀（如契约 `4-5.2±0.1`、重读 `34-5.2±0.1`），",
          "  那是图上相邻的符号编号，不是尺寸的一部分。比对看**数字序列**，不看前缀。"]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "w", encoding="utf-8").write("\n".join(L))
    print("\n结果 %d 条，一致 %d 条 → %s" % (len(rows), ok, OUT))


if __name__ == "__main__":
    main()
