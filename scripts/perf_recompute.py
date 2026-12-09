# -*- coding: utf-8 -*-
"""perf_recompute.py — 用已落盘的 gpu_samples.json 重算逐段显存，不用重跑 GPU。

为什么需要
----------
`perf_run.py` 早期按「本行时刻 → 下一行时刻」取窗，而日志行是**环节结束时**才打印的，
于是窗口整体错位一格：L2-a 的窗吞掉了 L3 的工作（实测 L2-a 窗 68.6s / 自报 7.8s，
L3 窗 0s / 自报 68s），显存峰值也归到了错的引擎头上。

原始采样（0.4s 一条）落在 `gpu_samples.json` 里，没丢——所以可以**离线重算**：
按 `a = 打点时刻 − self_sec` 取窗，再对窗内采样求峰值。

用法：
  python scripts/perf_recompute.py --root "D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
  python scripts/perf_recompute.py --root ... --dry-run
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from perf_run import STAGE_MAP, sec_from_line  # noqa: E402


def rebuild(perf, raw):
    """按修正后的窗口重算 stages 的 wall/vram/util。返回新 stages 列表。"""
    samples = raw.get("samples") or []
    events = [(float(t), ln) for t, ln in (raw.get("events") or [])]
    idle = raw.get("idle_mib") or perf.get("idle_vram_mib")

    # 先按事件重建 stage 骨架（与 perf_run 一致的打点逻辑）
    stages, cur = [], None
    for t, line in events:
        tag = next((k for k in STAGE_MAP if line.startswith(k)), None)
        if tag:
            if cur:
                cur["_next"] = t
                stages.append(cur)
            label, engine = STAGE_MAP[tag]
            cur = {"stage": label, "engine": engine, "start": t,
                   "self_sec": sec_from_line(line), "lines": [line]}
        elif cur:
            cur["lines"].append(line)
            ss = sec_from_line(line)
            if ss is not None:
                cur["self_sec"] = ss
    if cur:
        cur["_next"] = events[-1][0] if events else cur["start"]
        stages.append(cur)

    for s in stages:
        b = s["start"]
        ss = s.get("self_sec")
        if ss is not None:
            a = round(max(0.0, b - float(ss)), 2)
        else:
            # 无自报耗时（如 TEXT_RICH 页的文本层直读）：**不做显存归因**，
            # 否则窗口会与下一环节重叠，把别人的模型加载算到它头上（实测误报 4.6G）。
            a, b = s["start"], s["_next"]
            s["window_start"], s["window_end"] = a, b
            s["wall_s"] = round(b - a, 1)
            s["vram_peak_mib"] = None
            s["vram_delta_mib"] = None
            s["gpu_util_max_pct"] = None
            s["samples"] = 0
            s["attributable"] = False
            s.pop("_next", None)
            continue
        win = [(mem, util) for (ts, mem, util) in samples if a <= ts <= b]
        vmax = max((m for m, _ in win), default=None)
        umax = max((u for _, u in win), default=None)
        s["window_start"], s["window_end"] = a, b
        s["wall_s"] = round(b - a, 1)
        s["vram_peak_mib"] = vmax
        s["vram_delta_mib"] = round(vmax - idle, 1) if (vmax is not None and idle) else None
        s["gpu_util_max_pct"] = umax
        s["samples"] = len(win)
        s.pop("_next", None)
    return stages


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--backup", action="store_true", help="把旧 perf.json 存成 perf_old.json")
    args = ap.parse_args()

    n = 0
    for pj in sorted(glob.glob(os.path.join(args.root, "**", "perf.json"), recursive=True)):
        d = os.path.dirname(pj)
        rj = os.path.join(d, "gpu_samples.json")
        if not os.path.exists(rj):
            print("  - 跳过（无采样）：%s" % pj)
            continue
        perf = json.load(open(pj, encoding="utf-8"))
        raw = json.load(open(rj, encoding="utf-8"))
        old = {s["stage"]: (s.get("self_sec"), s.get("vram_peak_mib")) for s in perf.get("stages") or []}
        perf["stages"] = rebuild(perf, raw)
        changed = [(s["stage"], old.get(s["stage"], (None, None))[1], s.get("vram_peak_mib"))
                   for s in perf["stages"] if s["stage"] in ("L1 读数", "L2-a 读数", "L3 结构化")]
        print("  %s" % os.path.relpath(pj, args.root))
        for name, o, nw in changed:
            print("     %-8s 峰值 %s → %s MiB" % (name, o, nw))
        if not args.dry_run:
            if args.backup and not os.path.exists(os.path.join(d, "perf_old.json")):
                with open(os.path.join(d, "perf_old.json"), "w", encoding="utf-8") as fh:
                    json.dump({**perf, "stages": None}, fh, ensure_ascii=False)
            with open(pj, "w", encoding="utf-8") as fh:
                json.dump(perf, fh, ensure_ascii=False, indent=1)
        n += 1
    print("重算完成：%d 件%s" % (n, "（dry-run，未写盘）" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
