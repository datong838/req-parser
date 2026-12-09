# -*- coding: utf-8 -*-
"""perf_report.py — 从已落盘的 gpu_samples.json 重算"每引擎显存台阶"，生成干净观测报告。

归因方法（无需改 chain.py、无需重跑）
---------------------------------------
GPU 是串行租约：一次只起一个引擎的 llama-server，退出时显存回落到空闲基线。
因此把显存时间序列按"回落到基线"切段，每段 = 一个引擎会话；段内峰值 = 该引擎占用。
再按段时间与日志环节时刻对齐（环节日志在结束时打印），归属到 L1/L2-a/L3。
"""
import argparse
import datetime
import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def segments(samples, idle, tol=180):
    """按显存回落到基线切段，返回 [(start,end,peak,util_max,n)]。"""
    segs = []
    cur = None
    for t, mem, util in samples:
        near_idle = mem <= idle + tol
        if near_idle:
            if cur:
                segs.append(cur)
                cur = None
            continue
        if cur is None:
            cur = {"start": t, "end": t, "peak": mem, "util": util, "n": 1}
        else:
            cur["end"] = t
            cur["peak"] = max(cur["peak"], mem)
            cur["util"] = max(cur["util"], util)
            cur["n"] += 1
    if cur:
        segs.append(cur)
    return segs


def attribute(seg, events):
    """用段结束时刻找最近的环节日志行（环节日志在结束时打印）。"""
    best = None
    for t, ln in events:
        if t <= seg["end"] + 1.0:
            for tag in ("[L1]", "[L2-a]", "[L3]"):
                if ln.startswith(tag):
                    best = tag.strip("[]")
    return best or "?"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True, help="观测产物目录（含 gpu_samples.json/perf.json）")
    ap.add_argument("--name", default="")
    ap.add_argument("--doc", default=os.path.join(
        ROOT, "docs", "02-执行", "逐需求逐层性能观测_2026-12-07.md"))
    a = ap.parse_args()
    d = json.load(open(os.path.join(a.dir, "gpu_samples.json"), encoding="utf-8"))
    samples, events, idle = d["samples"], d["events"], d["idle_mib"]
    segs = segments(samples, idle)
    for s in segs:
        s["engine"] = attribute(s, events)
        s["delta"] = round(s["peak"] - idle, 1)

    # 顶层 merge summary（真实 items/review/route）
    top = {}
    tf = os.path.join(a.dir, "summary.json")
    if os.path.exists(tf):
        top = json.load(open(tf, encoding="utf-8"))
    per = top.get("per_page", []) or []

    lines = []
    lines.append("# 逐需求逐层性能观测（2026-12-07 边跑边记）\n")
    lines.append("> **口径**：单件串行（非 batch spawn，batch 6-worker 实测 11min/件偏离基线）。"
                 "耗时取环节日志自报 `X.Xs`（权威）；显存取 GPU 会话段内峰值——按\"显存回落到空闲基线\"切段，"
                 "每段=一次引擎 lease，段末最近环节日志归属到 L1/L2-a/L3。WDDM 不按 pid 报显存"
                 "（12-02 误报教训），故用总显存曲线 + 串行租约归因，不用 per-pid。\n")
    lines.append("> **设备**：RTX 5060 Ti 16311 MiB；空闲基线 %s MiB；采样 %d 点。\n" % (idle, len(samples)))
    lines.append("\n## %s — %s\n" % (a.name or os.path.basename(a.dir), top.get("file", "")))
    lines.append("- 页数 %d；items **%s** / 待人工 **%s** / 聚合 %s 组 / 跨页重复 %s / 表格 %s 区(可用 %s)" % (
        len(top.get("pages", []) or []), top.get("items"), top.get("review"),
        top.get("review_groups"), top.get("cross_page_repeats"),
        top.get("table_zones"), top.get("table_usable")))
    for p in per:
        lines.append("- p%s：route=%s / cls=%s / items=%s" % (
            p.get("page"), p.get("route"), p.get("cls"), p.get("items")))

    # 环节耗时表（从 events 抽日志自报）
    import re
    lines.append("\n### 逐环节耗时（日志自报，权威）\n")
    lines.append("| 页 | 环节 | 引擎/通道 | 耗时(s) | 关键输出 |")
    lines.append("|---|---|---|---:|---|")
    page = 0
    for t, ln in events:
        if ln.startswith("[M1b]"):
            page += 1
        m = re.findall(r"(\d+\.\d+)s", ln)
        sec = m[-1] if m else "-"
        for tag, engine in (("[L1]", "PaddleOCR / 文本层"), ("[L2-a]", "HunyuanOCR"),
                            ("[L3]", "TeleOCR"), ("[交付]", "契约(merge)")):
            if ln.startswith(tag):
                out = ln.split("]")[1].strip()[:50] if "]" in ln else ""
                lines.append("| p%d | %s | %s | %s | %s |" % (
                    page, tag.strip("[]"), engine, sec, out))
                break

    # 显存段表
    lines.append("\n### 逐引擎显存会话（按回落切段）\n")
    lines.append("| 段 | 归属环节 | 时段(s) | 峰值(MiB) | 较空闲增量(MiB) | GPU峰值% | 采样 |")
    lines.append("|---|---|---|---:|---:|---:|---:|")
    for i, s in enumerate(segs, 1):
        lines.append("| %d | %s | %.1f–%.1f | %d | %s | %d | %d |" % (
            i, s["engine"], s["start"], s["end"], s["peak"], s["delta"], s["util"], s["n"]))

    # 写文档（覆盖旧的三轮混乱记录）
    with open(a.doc, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("已写", a.doc)
    print("显存段:", [(s["engine"], s["peak"], s["delta"]) for s in segs])


if __name__ == "__main__":
    main()
