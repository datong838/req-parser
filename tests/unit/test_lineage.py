# -*- coding: utf-8 -*-
"""占比统计的两个防刷规则（方案 §8.5 主线占比 ≥75%）。

为什么要测统计脚本本身
----------------------
"占比"是个容易被自己骗的数。v1 只扫 `src/*.py`，不递归子目录 ——
把代码挪进 `src/mainline/` 就能让它从分母里消失，占比立刻好看，代码一行没少。
方案 §8.5 恰好要求"export_csv 升为 src/mainline/report/"，一挪就触发。
所以这里锁三件事：
  1. 递归统计（子目录模块必须出现在 rows 里）
  2. 未登记模块 → 未分类（不许默认算主线）
  3. 同名模块双路径 → 明确告警（防复制一份到主线目录）
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. 兼容层与真模块必须是同一个对象 ============
import export_csv as old_path  # noqa: E402
import mainline.report.export_csv as new_path  # noqa: E402

check("旧路径（shim）与 mainline/report 指向同一实现",
      old_path.write_csv is new_path.write_csv
      and old_path.build_manifest is new_path.build_manifest
      and old_path.ManifestMismatch is new_path.ManifestMismatch)
check("shim 不是空壳（常量也导出了）",
      old_path.MANIFEST_SCHEMA == new_path.MANIFEST_SCHEMA == "ExportManifest/1")

# ============ 2. 递归统计 ============
tmp = tempfile.mkdtemp(prefix="lineage_")
try:
    jp = os.path.join(tmp, "lineage.json")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "lineage_ratio.py"),
                        "--json", jp], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=ROOT)
    d = json.load(io.open(jp, encoding="utf-8"))
    mods = {x["module"] for x in d["rows"]}
    check("递归统计：子目录模块出现在 rows 里（mainline/report/export_csv）",
          "mainline/report/export_csv" in mods, str(sorted(mods)[:5]))
    check("子目录模块按路径登记为 mainline",
          next((x["side"] for x in d["rows"]
                if x["module"] == "mainline/report/export_csv"), None) == "mainline")
    check("未登记模块为 0（新模块不许默认算主线）", d["unclassified"] == [],
          str(d["unclassified"]))
    check("占比与 LOC 自洽（mainline/total == ratio）",
          abs(d["totals"]["mainline"] / float(d["total"]) - d["mainline_ratio"]) < 1e-3)
    check("同名模块被告警（export_csv 的 shim 与真模块）",
          "export_csv" in (d.get("duplicate_basenames") or {}),
          str(list((d.get("duplicate_basenames") or {}).keys())))

    # 反例：v1 的实现会漏掉子目录模块。这里用"子目录 LOC 是否计入合计"来反证。
    sub_loc = next(x["loc"] for x in d["rows"]
                   if x["module"] == "mainline/report/export_csv")
    check("子目录模块的 LOC 计入合计（不是被漏掉）",
          sub_loc > 0 and d["totals"]["mainline"] >= sub_loc, str(sub_loc))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 3. 未登记就该红 ============
_conf = json.load(io.open(os.path.join(ROOT, "config", "lineage.json"), encoding="utf-8"))
tmpd = tempfile.mkdtemp(prefix="lineage_bad_")
try:
    bad = json.loads(json.dumps(_conf))
    bad["mainline"] = [m for m in bad["mainline"] if m != "guards"]
    bp = os.path.join(tmpd, "bad_lineage.json")
    io.open(bp, "w", encoding="utf-8").write(json.dumps(bad, ensure_ascii=False))
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "lineage_ratio.py"),
                        "--config", bp], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=ROOT)
    check("配置漏登 guards → 退出码 1", r.returncode == 1, str(r.returncode))
    check("且明确报出未分类模块名（不是静默归主线）",
          "guards" in r.stdout and "未分类" in r.stdout, r.stdout[-200:])
finally:
    shutil.rmtree(tmpd, ignore_errors=True)

print("LINEAGE TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
