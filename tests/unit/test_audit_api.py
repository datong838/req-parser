# -*- coding: utf-8 -*-
"""审计模块的公开接口（2026-11-26 解耦，D-001 的前置）。

为什么这条要被测
----------------
`score_val`（留出集打分）和 `check_truth`（真值交叉校验）都需要"跑一次审查"。
之前它们调的是 `run_audit._collect` —— 一个下划线开头的私有函数。
私有名一旦被跨模块引用，就变成了事实上的公开契约：

- 改个参数：两个验收脚本一起断，而且断在很晚才发现（跑 VAL 时才炸）
- 改个名字：同上
- 重构内部：每次都要 grep 谁在外面用

现在的约定：**对外只有 `collect` / `run` / `render_*`**，其余都是私有。
测试用"源码里不再出现 `_collect`"来钉住这条——不是靠人记。

另外：解耦之后"D-001 该不该退役"才有条件判断。在那之前，
说自己能安全移除审计侧是不成立的——主线还挂在它的私有函数上。
"""

import io
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import run_audit as ra  # noqa: E402

n_ok = n_all = 0


def json_dump(x):
    import json
    return json.dumps(x, ensure_ascii=False, sort_keys=True, default=str)


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. 公开面 ============
check("存在公开入口 collect", callable(getattr(ra, "collect", None)))
check("collect 就是 _collect（别名，不是第二份实现）", ra.collect is ra._collect)
check("__all__ 已声明", isinstance(getattr(ra, "__all__", None), list))
check("__all__ 里没有下划线开头的名字（公开面不许混私有）",
      all(not n.startswith("_") for n in ra.__all__), str(ra.__all__))
for name in ("collect", "run", "render_text", "render_html"):
    check("__all__ 含 %s" % name, name in ra.__all__)

# ============ 2. 调用方不再碰私有名 ============
for fn in ("score_val.py", "check_truth.py"):
    p = os.path.join(ROOT, "scripts", fn)
    if not os.path.exists(p):
        check("%s 不存在（跳过）" % fn, True)
        continue
    src = io.open(p, encoding="utf-8").read()
    hits = [l for l in src.splitlines()
            if "_collect" in l and not l.strip().startswith("#")]
    check("%s 不再引用 _collect（改为 collect）" % fn, hits == [], str(hits[:2]))
    check("%s 使用的是公开名 ra.collect" % fn,
          bool(re.search(r"ra\.collect\(", src)), "未找到 ra.collect(")

# ============ 3. 返回值形状稳定 ============
SAMPLE = os.path.join(ROOT, "..", "工程实例", "工程图审核", "CAD图纸集_T01-T05.dxf")
SAMPLE = os.path.normpath(SAMPLE)
if os.path.exists(SAMPLE):
    r = ra.collect(SAMPLE)
    check("collect 返回 dict 且含 parts / counts", isinstance(r, dict)
          and "parts" in r and "counts" in r, str(list(r))[:120])
    check("parts 元素含 findings 列表（下游靠它取证据）",
          all("findings" in p for p in r["parts"]))
    check("counts 里有 total（报告与 CSV 都依赖它）", "total" in r.get("counts", {}))
    check("collect 不写文件（纯读：再调一次结果一致）",
          json_dump(r) == json_dump(ra.collect(SAMPLE)))
else:
    check("样本 DXF 不存在（跳过形状检查）", True)


# ============ 4. RETIRED 与模块可用性一致 ============
check("模块都在时 RETIRED 为空（退役机制不误报）", ra.RETIRED == [], str(ra.RETIRED))
check("CHECKS 里没有『已退役』字样（因为还没退役）",
      not any("退役" in st for _n, st, _k, _d in ra.CHECKS) or bool(ra.RETIRED))

print("AUDIT_API TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
