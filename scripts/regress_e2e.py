# -*- coding: utf-8 -*-
"""regress_e2e.py — 端到端指标回归闸门（G9：指标不得退化）。

设计纪律（用户 2026-11-25 要求"通用逻辑，不写死数据"）：
  - 样本清单来自 config/paths.json（settings.samples()），**本文件不含任何盘符路径**
  - 基线按样本名分别记录，加样本=改配置，不改代码
  - 判据严于"数字好看"：直采不减、单源不增、无人值守率不降、冲突不增、口径稳定

用法：
  python scripts/regress_e2e.py                     # 比对全部样本
  python scripts/regress_e2e.py --update-baseline    # 认可当前结果为新基线
  python scripts/regress_e2e.py --sample T01         # 只跑名字含 T01 的样本
"""
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import settings  # noqa: E402

BASELINE = os.path.join(ROOT, "tests", "regression_baseline.json")


def measure(pdf, page=1):
    import e2e_pipeline
    r = e2e_pipeline.run(pdf, page=page, use_l3=True, verbose=False)
    st = r["fused"]["stats"]
    rep = r["report"]
    return {
        "file": os.path.basename(pdf),
        "n_items": st["n_items"],
        "auto": st["auto"],
        "accept": st["accept"],
        "single": st["single"],
        "conflict": st["conflict"],
        "symbol_suspect": st.get("symbol_suspect", 0),
        "accept_zoom": st.get("accept_zoom", 0),
        "asym_tolerance": st.get("asym_tolerance", 0),
        "low_conf": st["low_conf"],
        "unattended_rate": rep["unattended_rate"],
        "review_count": rep["review_count"],
    }


def compare(cur, base):
    rows = []

    def ge(name, key):
        c, b = cur[key], base[key]
        rows.append((name, "ok" if c >= b else "fail", "%s → %s" % (b, c)))

    def le(name, key, tol=0):
        c, b = cur[key], base[key]
        rows.append((name, "ok" if c <= b + tol else "fail", "%s → %s" % (b, c)))

    ge("3/3 直采不减", "auto")
    ge("无人值守率不降", "unattended_rate")
    ge("高倍确认不减", "accept_zoom")
    ge("单侧公差识别不丢", "asym_tolerance")
    le("单源项不增", "single", tol=2)
    le("值冲突不增", "conflict")
    le("符号歧义不增", "symbol_suspect", tol=1)

    n0, n1 = base["n_items"], cur["n_items"]
    if n0 and abs(n1 - n0) / n0 > 0.20:
        rows.append(("总项数口径稳定", "fail",
                     "基线 %d → 当前 %d（变化 %.0f%%，需 --update-baseline 确认）"
                     % (n0, n1, abs(n1 - n0) / n0 * 100)))
    else:
        rows.append(("总项数口径稳定", "ok", "%d → %d" % (n0, n1)))
    return rows


def main():
    update = "--update-baseline" in sys.argv
    only = None
    if "--sample" in sys.argv:
        only = sys.argv[sys.argv.index("--sample") + 1]

    all_samples = settings.samples()
    if not all_samples:
        print("❌ 未找到可测样本，请检查 config/paths.json 的 samples / samples_root"
              "（或设置 REQ_PARSER_SAMPLES_ROOT）")
        return 1
    targets = [s for s in all_samples if not only or only.lower() in s["name"].lower()]
    if not targets:
        print("❌ --sample %r 未匹配（可用: %s）"
              % (only, [s["name"] for s in all_samples]))
        return 1

    base_all = {}
    if os.path.exists(BASELINE):
        raw = json.load(open(BASELINE, encoding="utf-8"))
        base_all = raw.get("files", {}) if "files" in raw else {"default": raw}

    bad = 0
    for s in targets:
        print("\n[regress] %s（约 60-120s）..." % s["name"])
        cur = measure(s["path"])
        key = s["name"]
        if update or key not in base_all:
            base_all[key] = cur
            print("[regress] 基线已记录 %s" % key)
            print(json.dumps(cur, ensure_ascii=False))
            continue
        for nm, verdict, detail in compare(cur, base_all[key]):
            print("%s %-18s %s" % ({"ok": "✅", "fail": "❌"}[verdict], nm, detail))
            if verdict == "fail":
                bad += 1
        print("  当前: %s" % json.dumps(cur, ensure_ascii=False))

    if update or bad == 0:
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump({"files": base_all}, f, ensure_ascii=False, indent=2)

    print("-" * 52)
    if bad:
        print("❌ 指标退化 %d 项 —— 不许合并" % bad)
        return 1
    print("✅ 指标无退化（%d 个样本）" % len(targets))
    return 0


if __name__ == "__main__":
    sys.exit(main())
