# -*- coding: utf-8 -*-
"""perf_run.py — 单件全链路执行 + 逐环节耗时/显存观测（边跑边记）。

为什么外部观测而不改 chain.py
------------------------------
- chain.py 日志已 flush，逐行读即可精确切分环节（M1b/L0/L1/L2-a/L3/互证/L4/交付）。
- 显存：WDDM 下 nvidia-smi 不按 pid 报（12-02 误报教训），但 GPU 是**串行租约**
  （一次只跑一个 VLM），故「环节时间窗 ↔ 总显存曲线」可归因到该环节在跑的引擎。
- 空闲基线 = 开跑前采样均值；环节占用 ≈ 窗口内峰值 - 基线。

不做 batch spawn：batch 模式 --workers 6 会让每个 worker 各自初始化 PaddleOCR，
叠加 GPU 串行租约，实测 11min 才 1 件，偏离基线（单件 40-100s）。本脚本单件串行。

用法
----
  python scripts/perf_run.py --pdf "path/to.pdf" --name "需求名" \
      --doc docs/02-执行/逐需求逐层性能观测_2026-12-07.md
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CHAIN = os.path.join(ROOT, "scripts", "chain.py")
NVIDIA = ["nvidia-smi", "--query-gpu=memory.used,utilization.gpu",
          "--format=csv,noheader,nounits"]

# 日志阶段标记 -> (环节名, 引擎/说明)
STAGE_MAP = {
    "[M1b]": ("M1b 入口拦截", "CPU"),
    "[L0]": ("L0 通道分流", "CPU"),
    "[L1]": ("L1 读数", "PaddleOCR / PDF文本层"),
    "[L2-a]": ("L2-a 读数", "HunyuanOCR (hunyuan_l2)"),
    "[L3]": ("L3 结构化", "TeleOCR (teleocr_l3)"),
    "[ground]": ("接地", "CPU"),
    "[coord]": ("坐标统一/审计", "CPU"),
    "[互证]": ("互证融合", "CPU"),
    "[STP]": ("STP 几何量测", "CPU"),
    "[L4]": ("L4 仲裁", "CPU + 规则"),
    "[字段]": ("字段投影", "CPU"),
    "[区间表]": ("区间表", "CPU"),
    "[公差自检]": ("公差自检", "CPU"),
    "[交付]": ("契约交付", "CPU"),
}


def sample_gpu(stop, samples):
    while not stop.is_set():
        try:
            out = subprocess.run(NVIDIA, capture_output=True, text=True, timeout=5).stdout.strip()
            first = out.splitlines()[0]
            mem, util = [x.strip() for x in first.split(",")[:2]]
            samples.append((time.time(), int(mem), int(util)))
        except Exception:
            pass
        stop.wait(0.4)


def baseline(samples, n=5):
    if not samples:
        return None
    return round(sum(s[1] for s in samples[-n:]) / min(n, len(samples)), 1)


def sec_from_line(line):
    """从日志行尾抽 X.Xs（环节自报耗时）。"""
    m = re.findall(r"(\d+\.\d+)s", line)
    return float(m[-1]) if m else None


def run(pdf, name, out_dir, doc, all_pages=False):
    os.makedirs(out_dir, exist_ok=True)
    samples = []
    stop = threading.Event()
    th = threading.Thread(target=sample_gpu, args=(stop, samples), daemon=True)
    th.start()
    time.sleep(1.2)                       # 采空闲基线
    idle = baseline(samples)

    cmd = [sys.executable, CHAIN, pdf, "--out", out_dir]
    cmd += ["--all-pages"] if all_pages else ["--page", "1"]
    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", bufsize=1)
    events = []                           # (elapsed_s, line)
    assert proc.stdout is not None
    for line in proc.stdout:
        events.append((round(time.time() - t0, 2), line.rstrip()))
    rc = proc.wait()
    wall = round(time.time() - t0, 1)
    stop.set()
    th.join(timeout=2)

    # 切分环节：[stage_start, next_stage_start) 的时间窗
    stages = []
    cur = None
    for t, line in events:
        tag = next((k for k in STAGE_MAP if line.startswith(k)), None)
        if tag:
            if cur:
                cur["window_end"] = t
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
        cur["window_end"] = events[-1][0] if events else cur["start"]
        stages.append(cur)

    # 原始采样先落盘（边跑边记的容错：汇总崩了也不丢数据）
    raw = os.path.join(out_dir, "gpu_samples.json")
    json.dump({"t0_epoch": t0, "idle_mib": idle,
               "samples": [[round(ts - t0, 2), mem, util] for (ts, mem, util) in samples],
               "events": [[t, ln] for (t, ln) in events]},
              open(raw, "w", encoding="utf-8"), ensure_ascii=False)

    # 环节窗口 ↔ 显存曲线：samples 为 (ts, mem, util)，相对 t0 对齐
    #
    # 归因修正（2026-12-07 批次2 实测踩到）：
    # 日志行是**环节结束时**才打印的，所以 `[L2-a]` 的时刻已包含 L2-a 的工作。
    # 若按 [本行时刻, 下一行时刻] 取窗，窗口实际覆盖的是**下一个环节**的工作
    # （实测 L2-a 窗口 68.6s 而自报 7.8s，L3 窗口 0s 而自报 68s）。
    # 正解：用自报耗时反推起点 a = 打点时刻 − self_sec，窗口取 [a, 打点时刻]。
    for s in stages:
        b = s["start"]
        ss = s.get("self_sec")
        if ss is not None:
            a = round(max(0.0, b - float(ss)), 2)
        else:
            # 无自报耗时（文本层直读等）：不做显存归因，避免窗口与下一环节重叠
            s["attributable"] = False
            s["wall_s"] = round(s["window_end"] - s["start"], 1)
            s["vram_peak_mib"] = None
            s["vram_delta_mib"] = None
            s["gpu_util_max_pct"] = None
            s["samples"] = 0
            continue
        win = [(mem, util) for (ts, mem, util) in samples if a <= ts - t0 <= b]
        vmax = max((m for m, _ in win), default=None)
        umax = max((u for _, u in win), default=None)
        s["wall_s"] = round(b - a, 1)
        s["window_start"], s["window_end_used"] = a, b
        s["vram_peak_mib"] = vmax
        s["vram_delta_mib"] = round(vmax - idle, 1) if (vmax is not None and idle) else None
        s["gpu_util_max_pct"] = umax
        s["samples"] = len(win)

    # 读 summary（若 chain 成功）
    summary = {}
    sf = os.path.join(out_dir, "summary.json")
    if os.path.exists(sf):
        summary = json.load(open(sf, encoding="utf-8"))

    result = {
        "demand": name, "pdf": os.path.basename(pdf), "pdf_path": pdf,
        "at": datetime.datetime.now().isoformat(timespec="seconds"),
        "returncode": rc, "wall_s": wall, "idle_vram_mib": idle,
        "gpu_total_mib": 16311, "samples_total": len(samples),
        "route": summary.get("route"), "cls": summary.get("cls"),
        "engines_reads": summary.get("engines"),
        "items": summary.get("items") or (summary.get("fused") or {}).get("items"),
        "review": summary.get("review"),
        "chain_summary_wall_s": summary.get("wall_s"),
        "stages": stages,
    }
    pf = os.path.join(out_dir, "perf.json")
    json.dump(result, open(pf, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # 追加到观测文档（边跑边记）
    write_doc(doc, result)
    return result


def write_doc(doc, r):
    new = not os.path.exists(doc)
    with open(doc, "a", encoding="utf-8") as f:
        if new:
            f.write("# 逐需求逐层性能观测（2026-12-07 边跑边记）\n\n")
            f.write("> 观测口径：单件串行执行（非 batch spawn）。耗时=环节日志自报 + 时间窗；"
                    "显存=环节时间窗内总显存峰值，增量=峰值−空闲基线。"
                    "WDDM 不按 pid 报显存，GPU 串行租约（一次一个 VLM）故可归因。"
                    "空闲基线为开跑前采样均值。\n\n")
        f.write("## %s — %s（%s）\n\n" % (r["demand"], r["pdf"], r["at"]))
        f.write("- 路由=%s / cls=%s；总耗时 **%ss**（chain 自报 %ss）；空闲显存 **%s MiB** / 16311 MiB\n"
                % (r["route"], r["cls"], r["wall_s"], r["chain_summary_wall_s"], r["idle_vram_mib"]))
        f.write("- 引擎读数：%s；items=%s / review=%s\n\n" %
                (json.dumps(r["engines_reads"], ensure_ascii=False), r["items"], r["review"]))
        f.write("| 环节 | 引擎 | 耗时(s) | 显存峰值(MiB) | 较空闲增量(MiB) | GPU利用率峰值 | 采样数 |\n")
        f.write("|---|---|---:|---:|---:|---:|---:|\n")
        for s in r["stages"]:
            f.write("| %s | %s | %s | %s | %s | %s%% | %d |\n" % (
                s["stage"], s["engine"],
                s["self_sec"] if s["self_sec"] is not None else s["wall_s"],
                s["vram_peak_mib"] if s["vram_peak_mib"] is not None else "-",
                s["vram_delta_mib"] if s["vram_delta_mib"] is not None else "-",
                s["gpu_util_max_pct"] if s["gpu_util_max_pct"] is not None else "-",
                s["samples"]))
        f.write("\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--all-pages", action="store_true")
    ap.add_argument("--doc", default=os.path.join(
        ROOT, "docs", "02-执行", "逐需求逐层性能观测_2026-12-07.md"))
    a = ap.parse_args()
    out = a.out or os.path.join(ROOT, "out", "perf", a.name)
    r = run(a.pdf, a.name, out, a.doc, all_pages=a.all_pages)
    print(json.dumps({"demand": r["demand"], "wall_s": r["wall_s"],
                      "idle": r["idle_vram_mib"], "stages": len(r["stages"]),
                      "out": out, "doc": a.doc}, ensure_ascii=False))
    return 0 if r["returncode"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
