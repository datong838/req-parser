# -*- coding: utf-8 -*-
"""m1b_verify.py — D1 验收：**生产** l0_router 与影子基线逐页对照。

与 `m1b_dryrun.py` 的区别：那个是影子运行（不动生产代码），这个跑的就是
`src/l0_router.route()` + `src/l0_textlayer`，即真正会上线的路径。
影子通过 ≠ 生产通过 —— 中间隔着"有没有接进去"。

判据（演练补强清单 D1，三条）：
  1. **27 页逐行一致**：与 `out/l0_pages.json` 的 `(file, page, cls)` 完全相同
  2. **21 件件级一致**：RICH 2 / PARTIAL 5 / RENDER 14
  3. **纯图像件仍靠 L2 分开**：三件 `DP13201-*` 结构指纹相同，靠图像字节区分

产出：
  out/m1b_v2_report.md        人读报告（差异逐行列出）
  tests/fixtures/m1b_golden.json  27 行固化，作为后续回归断言

用法：
  python scripts/m1b_verify.py [--dir "D:/work/projects/工程实例"] [--strict]
  --strict：任一行不一致即退出码 1（接进 CI 用）
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import l0_router  # noqa: E402

BASELINE = os.path.join(ROOT, "out", "l0_pages.json")
GOLDEN = os.path.join(ROOT, "tests", "fixtures", "m1b_golden.json")
REPORT = os.path.join(ROOT, "out", "m1b_v2_report.md")


def collect_pdfs(dirpath):
    """递归收集 PDF，去重 + 排除 macOS 资源叉（`__MACOSX/._x.pdf` 不是真文件）。"""
    seen, uniq = set(), []
    for pat in ("**/*.pdf", "**/*.PDF", "**/*.Pdf"):
        for p in glob.glob(os.path.join(dirpath, pat), recursive=True):
            k = os.path.normcase(os.path.abspath(p))
            if k in seen or "__MACOSX" in p:
                continue
            seen.add(k)
            uniq.append(p)
    return sorted(uniq, key=lambda x: os.path.basename(x))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=r"D:/work/projects/工程实例")
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args()

    if not os.path.exists(BASELINE):
        print("缺基线 %s，无法比对" % BASELINE, file=sys.stderr)
        return 2
    base = json.load(open(BASELINE, encoding="utf-8"))
    base_rows = {(r["file"], r["page"]): r for r in base["rows"]}

    files = collect_pdfs(a.dir)
    got_pages = []      # (file, page, cls, why, chars, rb)
    for p in files:
        r = l0_router.route(p)
        m = r["meta"]
        name = os.path.basename(p)
        if "page_stats" not in m:                  # DXF/STEP/图片/异常
            got_pages.append((name, 1, m.get("cls") or r["route"],
                              r["detail"], 0, 0))
            continue
        for i, ps in enumerate(m["page_stats"], 1):
            got_pages.append((name, i, ps["cls"], ps.get("cls", ""),
                              ps["text"], 0))

    # ---- 判据 1：逐页比对 ----
    diffs = []
    for name, page, cls, why, chars, _rb in got_pages:
        b = base_rows.get((name, page))
        if b is None:
            diffs.append((name, page, cls, "基线无此行", ""))
        elif b["cls"] != cls:
            diffs.append((name, page, cls, b["cls"], "%s | 基线:%s" % (why, b.get("why", ""))))
    missing = [k for k in base_rows if k not in {(n, p) for n, p, _c, _w, _ch, _r in got_pages}]

    # ---- 判据 2：件级汇总 ----
    file_cls = {}
    for p in files:
        r = l0_router.route(p)
        file_cls[os.path.basename(p)] = r["meta"].get("cls") or r["route"]
    got_counts = {}
    for c in file_cls.values():
        got_counts[c] = got_counts.get(c, 0) + 1
    want_counts = {"TEXT_RICH": 2, "TEXT_PARTIAL": 5, "RENDER_ONLY": 14}

    # ---- 判据 3：纯图像件靠 L2 图像字节区分（结构指纹在这类件上会塌陷）----
    pure_paths = [p for p in files
                  if os.path.basename(p).startswith("DP13201-")]
    ok3 = True
    pure_detail = "无纯图像件，跳过"
    if pure_paths:
        import dedup
        fps = [dedup.fingerprint(p, deep=True) for p in pure_paths]
        dups, sus = dedup.group(fps, deep=True)
        shas = {f["images"][0][0] for f in fps if f.get("images")}
        ok3 = (len(dups) == 0 and len(shas) == len(pure_paths))
        pure_detail = ("%d 件：真重复 %d 对，疑似 %d 对（结构指纹塌陷已降级），"
                       "图像字节互异 %d/%d"
                       % (len(pure_paths), len(dups), len(sus),
                          len(shas), len(pure_paths)))

    ok1 = not diffs and not missing
    ok2 = got_counts == want_counts
    print("切件 %d 件 / %d 页" % (len(files), len(got_pages)))
    print("判据1 27页逐行一致 : %s（差异 %d，基线缺 %d）"
          % ("PASS" if ok1 else "FAIL", len(diffs), len(missing)))
    print("判据2 件级汇总一致 : %s  实测 %s / 期望 %s"
          % ("PASS" if ok2 else "FAIL", got_counts, want_counts))
    print("判据3 纯图像件区分 : %s  %s" % ("PASS" if ok3 else "FAIL", pure_detail))
    if diffs:
        print("\n差异明细：")
        for d in diffs:
            print("  %-40s p%-3d 生产=%-13s 基线=%-13s %s" % d)
    if missing:
        print("\n基线有、本次没产出：")
        for k in missing:
            print("  %-40s p%d" % k)

    # ---- 固化 golden（回归断言用）----
    golden = {"_note": "D1 验收基线：生产 l0_router 在 21 件真实图纸上的逐页结论。"
                       "改动 L0 判据后必须重跑 scripts/m1b_verify.py 并解释每一行差异。",
              "n_files": len(files), "n_pages": len(got_pages),
              "rows": [{"file": n, "page": p, "cls": c, "why": w}
                       for n, p, c, w, _ch, _r in got_pages]}
    os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
    json.dump(golden, open(GOLDEN, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    # ---- 人读报告 ----
    lines = [
        "# M1b 验收：生产 L0 vs 影子基线",
        "",
        "> 工具 `scripts/m1b_verify.py`。跑的是**生产路径**（`src/l0_router` + "
        "`src/l0_textlayer`），不是影子运行。",
        "",
        "## 结论",
        "",
        "| 判据 | 结果 | 说明 |",
        "|---|---|---|",
        "| 27 页逐行一致 | %s | 差异 %d 行，基线缺 %d 行 |" % (
            "**PASS**" if ok1 else "**FAIL**", len(diffs), len(missing)),
        "| 21 件件级一致 | %s | 实测 %s |" % (
            "**PASS**" if ok2 else "**FAIL**",
            " / ".join("%s=%d" % (k, v) for k, v in sorted(got_counts.items()))),
        "| 纯图像件可区分 | %s | %s |" % ("**PASS**" if ok3 else "**FAIL**", pure_detail),
        "",
        "## 逐页明细",
        "",
        "| # | 文件 | 页 | cls | 说明 | 基线 |",
        "|---|---|---|---|---|---|",
    ]
    for i, (n, p, c, w, _ch, _r) in enumerate(got_pages, 1):
        b = base_rows.get((n, p))
        bcls = b["cls"] if b else "—"
        mark = "" if bcls in (c, "—") else " ⚠"
        lines.append("| %d | `%s` | %d | `%s` | %s | `%s`%s |"
                     % (i, n, p, c, w or "—", bcls, mark))
    if diffs:
        lines += ["", "## 差异（必须逐条解释）", ""]
        for d in diffs:
            lines.append("- `%s` p%d：生产 `%s` vs 基线 `%s` —— %s" % d)
    lines += ["", "## 复跑", "", "```bash", "python scripts/m1b_verify.py --strict", "```"]
    open(REPORT, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n报告 -> %s\ngolden -> %s" % (REPORT, GOLDEN))

    return 0 if (ok1 and ok2 and ok3) else (1 if a.strict else 0)


if __name__ == "__main__":
    sys.exit(main())
