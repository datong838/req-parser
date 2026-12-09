# -*- coding: utf-8 -*-
"""并排跑 VER 与 VAL，让"跑通"遮不住"不对"。

为什么要并排
------------
| 维度 | VER（验证）            | VAL（确认）              |
|------|----------------------|------------------------|
| 问什么 | 按规格**建对了吗**        | 在真实新数据上**能用吗**     |
| 用什么 | tests/ 单元（我写的）      | 留出集（我开发时没见过）      |
| 什么时候 | 每次改代码都可跑          | 只在最后跑，跑一次就作废      |
| 典型骗局 | 912/912 全绿           | 真实图纸一张都读不出来        |

两者混在一起打印时，VER 的绿会盖住 VAL 的红。所以必须并排、必须分开计分。

退出码约定
----------
默认：VER 通过 → 0（VAL 红只打印，不阻断日常开发）
--strict：VER 与 VAL 都通过 → 0（发布前用）

用法
----
    python scripts/ci_all.py
    python scripts/ci_all.py --strict
"""

import argparse
import io
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PAT = re.compile(r"TOTAL\s+(\d+)/(\d+)")


def run_ver():
    p = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "run_all.py")],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=ROOT)
    out = (p.stdout or "") + (p.stderr or "")
    m = PAT.search(out)
    ok, alln = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    return {"ok": ok, "total": alln, "rc": p.returncode,
            "pass": bool(m) and ok == alln and p.returncode == 0,
            "tail": out.strip().splitlines()[-3:] if out else []}


def run_val():
    jf = os.path.join(ROOT, "tests", "validate", "val_report.json")
    p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "run_validate.py"),
                        "--json", jf],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=ROOT)
    out = (p.stdout or "") + (p.stderr or "")
    data = {}
    if os.path.exists(jf):
        try:
            with io.open(jf, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:                       # noqa: BLE001
            data = {}
    return {"rc": p.returncode, "data": data, "out": out,
            "ready": bool(data),
            "pass": p.returncode == 0 and bool(data),
            "files": data.get("files", 0),
            "usable": data.get("files_usable", 0),
            "groups": data.get("groups", 0),
            "groups_usable": data.get("groups_usable", 0),
            "hash_ok": data.get("hash_ok"),
            "verdict": data.get("verdict", "未就绪")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true",
                    help="VAL 未通过也返回非 0（发布前用）")
    args = ap.parse_args()

    print("跑 VER（单元回归）…")
    ver = run_ver()
    print("跑 VAL（留出集）…")
    val = run_val()

    width = 62
    print("")
    print("=" * width)
    print(" VER  验证（按规格建对了吗）")
    print("   %-8s %s" % ("%d/%d" % (ver["ok"], ver["total"]),
                        "✅ 通过" if ver["pass"] else "❌ 未通过"))
    if not ver["pass"]:
        for line in ver["tail"]:
            print("   %s" % line[:80])
    print("")
    print(" VAL  确认（真实新数据上能用吗）")
    if not val["ready"]:
        print("   %-8s ❌ 未就绪（没有 val_report.json）" % "—")
    else:
        print("   %-8s %s ｜ 结构可用 %d/%d 件 ｜ 整组可用 %d/%d"
              % ("%d/%d" % (val["usable"], val["files"]),
                 "✅ 通过" if val["pass"] else "❌ 未通过",
                 val["usable"], val["files"], val["groups_usable"], val["groups"]))
        print("   哈希校验：%s" % ("✅ 一致" if val["hash_ok"] else "❌ 有文件被替换"))
        print("   → %s" % val["verdict"])
    print("=" * width)

    if ver["pass"] and val["pass"]:
        print("结论：VER ✅ ｜ VAL ✅ —— 可以交付")
        code = 0
    elif ver["pass"]:
        print("结论：VER ✅ ｜ VAL ❌ —— **交付不可用**（单元测试通过不等于能用）")
        code = 1 if args.strict else 0
    else:
        print("结论：VER ❌ —— 先修回归，VAL 分数此时没有意义")
        code = 1

    jf = os.path.join(ROOT, "out", "ci_report.json")
    os.makedirs(os.path.dirname(jf), exist_ok=True)
    with io.open(jf, "w", encoding="utf-8") as f:
        json.dump({"ver": {k: ver[k] for k in ("ok", "total", "pass", "rc")},
                   "val": {k: val[k] for k in ("ready", "pass", "files", "usable",
                                               "groups", "groups_usable",
                                               "hash_ok", "verdict", "rc")},
                   "conclusion_code": code}, f, ensure_ascii=False, indent=2)
    print("报告：%s" % jf)
    print("")
    print("提示：以上是开发期双闸门（VER/VAL）。**发布前**还要跑：")
    print("      python scripts/release_gate.py --json out/release_gate.json")
    print("      它额外查契约覆盖度、TERR/HAR、未实现指标、主线占比（方案 §8.5 的第5条门禁）")
    return code


if __name__ == "__main__":
    sys.exit(main())
