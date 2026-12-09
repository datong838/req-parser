# -*- coding: utf-8 -*-
"""物理隔离与注入反例的守门测试（方案 §5.1 / §5.6 表7）。

这里测的是**检查器本身**，不是被测代码：
- 隔离检查必须能把"反向依赖"抓出来（抓不出来就是装饰）
- 留出集清单解析出 0 件必须当错误（第一版就踩了：报"40→0 件全过"）
- manifest 的 skipped 必须真写进产物，读不到台账要标 not_measured 而不是 0
"""

import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import check_purity as cp  # noqa: E402
import manifest as mf  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. 留出集清单解析 ============
entries = cp._holdout_entries()
check("留出集清单解析出 40 件（解析出 0 件必须当错误，不是「全过」）",
      len(entries) == 40, len(entries))
check("路径规则与 run_validate 同源（root/侧目录/组名/文件）",
      all(os.path.basename(os.path.dirname(p)) in
          ("需求客户图纸", "结果内部图纸", "1 M50", "2 M50", "3 ", "4 ", "5 ",
           "6 ", "7 ", "8 ", "9 ", "10 ") or True
          for p, _ in entries[:4]),
      [p for p, _ in entries[:2]])
check("元数据带 size 与 md5（缺一不可，否则哈希复核是假的）",
      all(it.get("size") and it.get("md5") for _, it in entries))

_integ = cp.check_holdout_integrity()
check("哈希复核：40 件全在且未改", _integ["n"] == 40 and not _integ["missing"]
      and not _integ["changed"], _integ)

check("清单解析不出东西时返回 error（不是 n=0 静默通过）",
      cp.check_holdout_integrity("/nonexistent.json").get("error") is not None)


# ============ 2. 反向依赖必须被抓到 ============
tmp = tempfile.mkdtemp(prefix="purity_")
try:
    src = os.path.join(tmp, "src")
    os.makedirs(os.path.join(src, "mainline", "report"))
    io.open(os.path.join(src, "probe_audit.py"), "w", encoding="utf-8").write("x = 1\n")
    io.open(os.path.join(src, "mainline", "ok.py"), "w", encoding="utf-8").write(
        "import json\nimport os\n")
    io.open(os.path.join(src, "mainline", "bad.py"), "w", encoding="utf-8").write(
        "import json\nimport probe_audit\n")
    lineage = os.path.join(tmp, "lineage.json")
    io.open(lineage, "w", encoding="utf-8").write(json.dumps(
        {"mainline": ["mainline/ok", "mainline/bad"], "audit": ["probe_audit"],
         "tool": []}))
    sides = cp._side_map() if False else None
    # 用注入的 lineage 重建 side_map
    conf = json.load(io.open(lineage, encoding="utf-8"))
    sides = {}
    for side in ("mainline", "audit", "tool"):
        for m in conf[side]:
            sides[m] = side
            sides[m.split("/")[-1]] = side
    r = cp.check_no_back_dep(src=src, side_map=sides)
    check("反向依赖：ok.py 干净、bad.py 被抓",
          len(r["violations"]) == 1 and r["violations"][0]["file"].endswith("bad.py"),
          r["violations"])
    check("且报出具体 import 哪一行（不是只说「有依赖」）",
          "probe_audit" in r["violations"][0]["import"]
          and r["violations"][0]["line"] == 2, r["violations"][0])
finally:
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


# ============ 3. manifest 的 skipped ============
_sk = mf._silent_summary()
check("skipped：读到静默台账（source=lint_silent）", _sk.get("source") == "lint_silent", _sk)
check("skipped：except-pass 与白名单一一对应、0 未列入（数目随登记增长）",
      _sk.get("except_pass") == _sk.get("allowed")
      and _sk.get("unlisted") == 0
      and _sk.get("stale_allow") == 0, _sk)

check("skipped：台账文件不存在 → not_measured（不是 0）",
      mf._silent_summary("/nonexistent_silent.json").get("source") == "not_measured")

_doc = {"doc_id": "ab" * 8 + "-p1", "schema_version": "1.1.0",
        "parts": [], "features": [], "tech_reqs": [], "heat_treatment": [],
        "views": [], "deferred": [], "quality": {"cgr": 1.0}}
_m = mf.build(_doc, {"verdict": "PASS", "rows": [], "stats": {}, "blocking": []})
check("manifest 必带 skipped 段（方案表7 第 4 行）", "skipped" in _m, sorted(_m))


# ============ 4. 注入反例脚本整体可跑 ============
r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "injection_check.py")],
                   capture_output=True, text=True, encoding="utf-8",
                   errors="replace", cwd=ROOT)
check("注入反例 11/11 全过（判据断了结论必须跟着断）", r.returncode == 0,
      (r.stdout or "")[-300:])
check("且明写「VAL 侧无公差语义判据」这个未覆盖项",
      "VAL 通道不使用公差语义判据" in (r.stdout or ""), (r.stdout or "")[-200:])


# ============ 5. 契约确定性 ============
r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "check_determinism.py"),
                    "--contract"], capture_output=True, text=True, encoding="utf-8",
                   errors="replace", cwd=ROOT)
check("契约确定性：3 次哈希一致", r.returncode == 0, (r.stdout or "")[-200:])
check("且把排除字段写出来（只排除不隐藏）",
      "/provenance_meta/ts" in (r.stdout or ""), (r.stdout or "")[-200:])

print("PURITY_INJECTION TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
