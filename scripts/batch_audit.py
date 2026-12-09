# -*- coding: utf-8 -*-
"""批量审核：一个目录里的所有 DXF → 每份报告 + 一张汇总索引。

用法：
    python scripts/batch_audit.py <目录> [--outdir DIR] [--ext .dxf]

产出（默认 out/batch_<目录名>/）：
    index.html      汇总表（文件 / 图框 / 零件 / 发现 / 确定 / 差异 / 需确认 / 链接）
    index.csv       同表 CSV（给 Excel）
    summary.json    机器可读汇总（含失败清单）
    <文件名>/        每个 DXF 的 audit.html / audit.json / audit.txt / findings.csv

三条纪律：
1. **失败不许静默跳过**：单个文件抛异常 → 记进 `errors`，索引里标红，进程退出码 1。
2. **非 DXF 文件显式计数**（PDF、图片、临时文件），报告里写"已跳过 N 个"，
   避免用户以为"整个目录都审过了"。
3. **顺序确定**：文件列表排序后再跑，索引与 CSV 的顺序每次一致。
"""

import html
import io
import json
import os
import sys
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import export_csv as ec  # noqa: E402

_SKIP_DIRS = ("__MACOSX",)
_SKIP_PREFIX = (".", "~$")


def _esc(s):
    return html.escape(str(s if s is not None else ""))


def iter_dxf(root, ext=".dxf"):
    """列出目录下所有 DXF（递归），跳过系统/临时目录。返回 (files, n_skipped)。

    `n_skipped` 只统计"像图纸但被跳过"的文件（非目标扩展名 + 跳过的目录内文件），
    用于在报告里显式交代覆盖面（盲区 15）。
    """
    ext = ext.lower()
    files, n_skipped = [], 0
    for cur, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for name in sorted(names):
            if name.startswith(_SKIP_PREFIX):
                n_skipped += 1
                continue
            low = name.lower()
            if low.endswith(ext):
                files.append(os.path.join(cur, name))
            elif low.endswith((".dxf", ".dwg", ".pdf", ".png", ".jpg", ".jpeg")):
                n_skipped += 1
    return sorted(files), n_skipped


def _depth_name(path, root):
    rel = os.path.relpath(path, root)
    return os.path.splitext(rel)[0].replace(os.sep, "__")


def run_batch(root, outdir=None, runner=None, ext=".dxf"):
    """跑目录内全部 DXF。返回汇总 dict。

    `runner(path, outdir)` 默认 `run_audit.run`；测试可注入假实现。
    """
    if runner is None:
        import run_audit as ra
        runner = lambda p, o: ra.run(p, o)   # noqa: E731

    files, n_skipped = iter_dxf(root, ext=ext)
    name = os.path.basename(os.path.abspath(root)) or "batch"
    outdir = outdir or os.path.join(ROOT, "out", "batch_%s" % name)
    os.makedirs(outdir, exist_ok=True)

    entries, errors = [], []
    for path in files:
        sub = os.path.join(outdir, _depth_name(path, root))
        try:
            r = runner(path, sub)
            res = (r or {}).get("result") or {}
            counts = res.get("counts") or {}
            entries.append({
                "file": os.path.relpath(path, root),
                "dir": os.path.basename(sub),
                "n_frames": res.get("n_frames", 0),
                "n_parts": res.get("n_parts", 0),
                "total": counts.get("total", 0),
                "high": counts.get("high", 0),
                "diff": counts.get("diff", 0),
                "medium": counts.get("medium", 0),
                "info": counts.get("info", 0),
                "ok": True,
            })
        except Exception as ex:   # noqa: BLE001 —— 批量场景必须"记下并继续"
            last = traceback.format_exc().strip().splitlines()[-1]
            errors.append({"file": os.path.relpath(path, root),
                           "error": "%s: %s" % (type(ex).__name__, last)})
            entries.append({"file": os.path.relpath(path, root),
                            "dir": os.path.basename(sub), "ok": False})

    # 导出账本：total 数输入清单，written/failed 数结果——两侧独立来源，
    # 中间若有 `continue` 丢行，恒等式立刻破（方案表15 R04）。
    manifest = ec.build_manifest(
        total_targets=len(files),
        written_keys=[e["file"] for e in entries if e["ok"]],
        failed_items=errors,
        skipped_non_target=n_skipped)
    summary = {"root": os.path.abspath(root), "outdir": outdir,
               "n_files": len(files), "n_ok": sum(1 for e in entries if e["ok"]),
               "n_failed": len(errors), "n_skipped": n_skipped,
               "entries": entries, "errors": errors,
               "manifest": manifest}
    _write_summary(summary)
    ec.write_manifest(manifest, os.path.join(outdir, "manifest.json"))
    return summary


def _write_summary(summary):
    outdir = summary["outdir"]
    with io.open(os.path.join(outdir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    # index.csv
    with io.open(os.path.join(outdir, "index.csv"), "w",
                 encoding="utf-8-sig", newline="") as f:
        import csv
        w = csv.writer(f)
        w.writerow(["文件", "图框", "零件", "发现", "确定", "差异", "需确认", "提示", "状态"])
        for e in summary["entries"]:
            if not e["ok"]:
                w.writerow([e["file"], "", "", "", "", "", "", "", "失败"])
            else:
                w.writerow([e["file"], e["n_frames"], e["n_parts"], e["total"],
                            e["high"], e["diff"], e["medium"], e["info"], "完成"])

    # index.html
    P = ["<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
         "<title>批量审核汇总</title><style>"
         "body{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;"
         "margin:0;padding:26px 30px;color:#1f2328;background:#f6f8fa}"
         "h1{font-size:21px;margin:0 0 4px}"
         ".sub{color:#656d76;font-size:13px;margin-bottom:16px}"
         "table{border-collapse:collapse;width:100%;background:#fff;"
         "box-shadow:0 1px 3px rgba(0,0,0,.07)}"
         "th,td{border:1px solid #d8dee4;padding:8px 10px;font-size:13px;text-align:left}"
         "th{background:#eef2f6}"
         ".bad{color:#b93a3a;font-weight:600}"
         ".ok{color:#1a7f37}"
         "a{color:#4a6fa5}</style></head><body>"]
    P.append("<h1>批量审核汇总</h1>")
    P.append("<div class='sub'>目录 %s ｜ 成功 %d / 失败 %d ｜ 跳过非 DXF %d 个</div>"
             % (_esc(summary["root"]), summary["n_ok"],
                summary["n_failed"], summary["n_skipped"]))
    P.append("<table><tr><th>文件</th><th>图框</th><th>零件</th><th>发现</th>"
             "<th>确定</th><th>差异</th><th>需确认</th><th>提示</th><th>报告</th></tr>")
    for e in summary["entries"]:
        if not e["ok"]:
            P.append("<tr><td class='bad'>%s</td><td colspan='7' class='bad'>处理失败</td>"
                     "<td>—</td></tr>" % _esc(e["file"]))
            continue
        P.append("<tr><td>%s</td><td>%d</td><td>%d</td><td>%d</td>"
                 "<td>%d</td><td>%d</td><td>%d</td><td>%d</td>"
                 "<td><a href='%s/audit.html'>audit.html</a></td></tr>"
                 % (_esc(e["file"]), e["n_frames"], e["n_parts"], e["total"],
                    e["high"], e["diff"], e["medium"], e["info"], _esc(e["dir"])))
    if summary["errors"]:
        P.append("</table><h2 style='font-size:16px;margin-top:18px'>失败明细</h2><table>"
                 "<tr><th style='width:320px'>文件</th><th>错误</th></tr>")
        for x in summary["errors"]:
            P.append("<tr><td>%s</td><td>%s</td></tr>"
                     % (_esc(x["file"]), _esc(x["error"])))
    P.append("</table></body></html>")
    with io.open(os.path.join(outdir, "index.html"), "w", encoding="utf-8") as f:
        f.write("".join(P))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 2
    root = argv[0]
    outdir = argv[argv.index("--outdir") + 1] if "--outdir" in argv else None
    ext = argv[argv.index("--ext") + 1] if "--ext" in argv else ".dxf"
    s = run_batch(root, outdir=outdir, ext=ext)
    print("目录：%s" % s["root"])
    print("成功 %d / 失败 %d ｜ 跳过非 DXF %d 个" % (s["n_ok"], s["n_failed"], s["n_skipped"]))
    for e in s["entries"]:
        if e["ok"]:
            print("  ✅ %-40s 图框 %d 零件 %d 发现 %d"
                  % (e["file"], e["n_frames"], e["n_parts"], e["total"]))
        else:
            print("  ❌ %-40s 处理失败" % e["file"])
    for x in s["errors"]:
        print("     ↳ %s: %s" % (x["file"], x["error"]))
    m = s.get("manifest") or {}
    print("\n[账本] 目标 %s ｜ 成功 %s ｜ 失败 %s ｜ 跳过非目标 %s ｜ 恒等式 %s"
          % (m.get("total_targets"), m.get("written"), m.get("failed"),
             m.get("skipped_non_target"),
             "✅" if m.get("identity_ok") else "❌ 有行没进账"))
    print("[交付] %s\n  index.html / index.csv / summary.json / manifest.json" % s["outdir"])
    if not m.get("identity_ok", True):
        return 2          # 账对不上：比"有失败"严重，单独一个退出码
    return 0 if s["n_failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
