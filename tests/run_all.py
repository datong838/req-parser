# -*- coding: utf-8 -*-
"""run_all.py — 单元回归总闸门（每波必过）。

用法：
  python tests/run_all.py            # 跑全部单元测试，任一失败即非 0 退出
  python tests/run_all.py -v         # 显示每个用例的失败详情

设计原则（对应自检清单盲区 1）：
  - 失败必须"红"，不能打印个总结就放过
  - 每套测试自己报告 "XXX TEST n/m"，本脚本据此判定
  - 不依赖 GPU/模型（GPU 相关在 scripts/regress_e2e.py）
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
UNIT = os.path.join(HERE, "unit")

PAT = re.compile(r"([A-Z0-9_]+ TEST)\s+(\d+)/(\d+)")


def main():
    verbose = "-v" in sys.argv
    files = sorted(f for f in os.listdir(UNIT) if f.startswith("test_") and f.endswith(".py"))
    if not files:
        print("[regress] 未发现单元测试")
        return 1

    total_ok = total_all = 0
    failed = []
    for fn in files:
        path = os.path.join(UNIT, fn)
        p = subprocess.run([sys.executable, path], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", cwd=ROOT)
        out = (p.stdout or "") + (p.stderr or "")
        m = PAT.search(out)
        if m:
            ok, alln = int(m.group(2)), int(m.group(3))
            total_ok += ok
            total_all += alln
            mark = "✅" if ok == alln and p.returncode == 0 else "❌"
            print("%s %-26s %2d/%2d" % (mark, m.group(1).replace(" TEST", ""), ok, alln))
            if ok != alln or p.returncode != 0:
                failed.append(fn)
        else:
            print("❌ %-26s 未报告结果 (rc=%s)" % (fn, p.returncode))
            failed.append(fn)

        if verbose and (failed and failed[-1] == fn):
            for line in out.splitlines():
                if "FAIL" in line:
                    print("      %s" % line.strip()[:200])

    print("-" * 44)
    print("TOTAL %d/%d%s" % (total_ok, total_all,
                             "" if not failed else "  ❌ 失败: %s" % ", ".join(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
