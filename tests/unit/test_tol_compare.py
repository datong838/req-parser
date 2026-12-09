# -*- coding: utf-8 -*-
"""公差语义等价比较器（src/tol_compare.py）单元测试。

重点全是**负向**用例——C① 之所以能全绿漏网，就是因为缺了
`assert not tol_eq("+0.6/-0", "±0.6")` 这一行。本文件把这类反例一次性补齐。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from tol_compare import Tol, parse, tol_eq  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


# ============ 1. 解析 ============
check("解析: ±0.6 → symmetric up=0.6 low=-0.6",
      parse("±0.6") == Tol("symmetric", up="0.6", low="-0.6"))
check("解析: +0.6/-0 → asymmetric up=0.6 low=0",
      parse("+0.6/-0") == Tol("asymmetric", up="0.6", low="0"))
check("解析: +0.6/-0.6 → asymmetric up=0.6 low=-0.6",
      parse("+0.6/-0.6") == Tol("asymmetric", up="0.6", low="-0.6"))
check("解析: H7 → letter 且保留大小写", parse("H7").code == "H7" and parse("h7").code == "h7")
check("解析: 单正号 +0.6 → asymmetric 且 low 缺失",
      parse("+0.6") == Tol("asymmetric", up="0.6", low=None))
check("解析: 空串 → none", parse("").kind == "none")
check("解析: 乱串 → unknown（不猜）", parse("?&%").kind == "unknown")

# ============ 2. 负向断言（C① 的元凶，必须全绿） ============
check("负向: +0.6/-0 ≠ ±0.6（下偏差 0 vs -0.6）",
      not tol_eq("+0.6/-0", "±0.6"))
check("负向: H7 ≠ h7（大小写敏感）", not tol_eq("H7", "h7"))
check("负向: H7 ≠ H8", not tol_eq("H7", "H8"))
check("负向: ±0.6 ≠ +0.6/-0.6（kind 不同，写法不同即不等）",
      not tol_eq("±0.6", "+0.6/-0.6"))
check("负向: 下偏差缺失 ≠ 任何数值（+0.6 ≠ +0.6/-0.6，low 缺失不得当 0）",
      not tol_eq("+0.6", "+0.6/-0.6"))
check("负向: 单正号两侧都缺下偏差也不得判等",
      not tol_eq("+0.6", "+0.6"))
check("负向: unknown 永不相等", not tol_eq("?&%", "?&%"))

# ============ 3. 正向断言（该等的必须等） ============
check("正向: ±0.6 == ±0.6", tol_eq("±0.6", "±0.6"))
check("正向: +0.6/-0.6 == +0.6/-0.6", tol_eq("+0.6/-0.6", "+0.6/-0.6"))
check("正向: H7 == H7（大小写一致才等）", tol_eq("H7", "H7"))
check("正向: 数值 0.60 与 0.6 等价（Decimal 归一）", tol_eq("±0.60", "±0.6"))
check("正向: 无公差 == 无公差", tol_eq("", ""))

# ============ 4. 与 Tol 对象直传兼容 ============
check("接口: Tol 对象与字符串可混用",
      tol_eq(Tol("symmetric", up="0.6", low="-0.6"), "±0.6")
      and not tol_eq(Tol("symmetric", up="0.6", low="-0.6"), "+0.6/-0"))

print("-" * 44)
print("TOLEQ TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                              "" if not _fail else "  失败: %s" % ", ".join(_fail)))
sys.exit(0 if not _fail else 1)
