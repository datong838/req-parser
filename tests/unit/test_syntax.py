# -*- coding: utf-8 -*-
"""全库语法门禁：`src/`、`scripts/`、`tests/` 下每个 .py 必须能 `ast.parse`。

为什么这条比设计文档便宜
------------------------
2026-11-26 实测：`run_validate.py` 和 `build_review_pack.py` 各有一处
`SyntaxError`（`try:` 里只剩 import，正文掉出了 try 块），来源是同一次批量替换。
它们**一直没被发现**，因为：

- `release_gate --skip-slow` 跳过 G1/G2，日常门禁跑不到；
- `run_validate` 只在跑 VAL 时执行，上次跑 VAL 是替换**之前**；
- 全量单测只覆盖被测模块，不覆盖 `scripts/` 下的入口脚本。

也就是说：**改了代码但没跑过它，就等于没改对**。这条扫描 0.2 秒就能拦住一整类。

为什么不用 `compileall`
----------------------
`compileall` 会写 `__pycache__`，而且默认跳过时间戳未变的文件——一旦踩到缓存，
"改了没生效"又会变成新的假绿。`ast.parse` 只读不写，每次都真解析。
"""

import ast
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

DIRS = ("src", "scripts", "tests")
SKIP_DIRS = {"__pycache__", ".git", "archive", "node_modules"}

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def walk_py(dirs=DIRS):
    out = []
    for d in dirs:
        base = os.path.join(ROOT, d)
        for dirpath, dirnames, files in os.walk(base):
            dirnames[:] = [x for x in dirnames if x not in SKIP_DIRS]
            for fn in sorted(files):
                if fn.endswith(".py"):
                    out.append(os.path.join(dirpath, fn))
    return out


files = walk_py()
errors = []
for p in files:
    try:
        ast.parse(io.open(p, encoding="utf-8", errors="replace").read(), filename=p)
    except SyntaxError as e:
        errors.append({"file": os.path.relpath(p, ROOT), "line": e.lineno,
                       "msg": e.msg})

check("扫描到足够多的 .py（防止扫空导致假绿）", len(files) >= 80, len(files))
check("全部 .py 语法合法", errors == [],
      "\n".join("      %s:%s %s" % (e["file"], e["line"], e["msg"])
                for e in errors[:8]))

# 入口脚本必须可执行：有 __main__ 守卫（防止"模块能 import 但脚本跑不起来"）
import re  # noqa: E402

entries = [p for p in files
           if os.path.relpath(p, ROOT).replace("\\", "/").startswith("scripts/")]
no_main = []
for p in entries:
    text = io.open(p, encoding="utf-8", errors="replace").read()
    if "def main(" in text and not re.search(r'if __name__\s*==\s*[\'"]__main__[\'"]', text):
        no_main.append(os.path.relpath(p, ROOT))
check("scripts/ 下有 main() 的都必须有 __main__ 守卫", no_main == [], no_main)

print("SYNTAX TEST %d/%d（扫描 %d 个文件）" % (n_ok, n_all, len(files)))
sys.exit(0 if n_ok == n_all else 1)
