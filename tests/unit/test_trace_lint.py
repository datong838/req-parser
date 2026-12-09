# -*- coding: utf-8 -*-
"""trace_lint 单测（D-007 还清的守门件）。

三条边界 + 一条悬空引用：
  1. 有 VER 无 VAL 且未声明 n/a → 孤儿，红
  2. 声明 n/a 但 val_case 非空 → 矛盾，红
  3. waiting 但 note 空 → 在等什么说不清，红
  4. ver_case 指向不存在的文件 → 悬空引用，红
  5. 真实 tests/trace.csv → 必须无违规（本文件自身是 REQ-TRACE 的 VER 用例）

为什么 trace.csv 要测：它是 REQ 体系的**单一事实源**——
trace_lint 检查它，单测检查 trace_lint 和它，链才闭环。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
import trace_lint  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s   %s" % (name, info))


HDR = ("req_id,field,ver_case,val_case,val_status,note\n")

print("trace_lint 单测")
print("=" * 60)

# 1. 孤儿 REQ：有 VER 无 VAL 未声明 n/a
with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                  encoding="utf-8") as f:
    f.write(HDR + "REQ-X-1,字段,tests/unit/test_evidence.py,—,,\n")
    p1 = f.name
v, n, _ = trace_lint.lint(p1)
check("孤儿 REQ（无 VAL 未声明 n/a）→ 红", len(v) == 1 and "无 VAL" in v[0], str(v))
os.unlink(p1)

# 2. n/a 但 val_case 非空 → 矛盾
with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                  encoding="utf-8") as f:
    f.write(HDR + "REQ-X-2,字段,tests/unit/test_evidence.py,scripts/run_validate.py,not_applicable,\n")
    p2 = f.name
v, n, _ = trace_lint.lint(p2)
check("n/a 但 val_case 非空 → 红（矛盾）", any("矛盾" in x for x in v), str(v))
os.unlink(p2)

# 3. waiting 无 note
with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                  encoding="utf-8") as f:
    f.write(HDR + "REQ-X-3,字段,tests/unit/test_evidence.py,scripts/run_validate.py,waiting,\n")
    p3 = f.name
v, n, _ = trace_lint.lint(p3)
check("waiting 无 note → 红（在等什么必须写明）", any("note 空" in x for x in v), str(v))
os.unlink(p3)

# 4. 悬空引用
with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                  encoding="utf-8") as f:
    f.write(HDR + "REQ-X-4,字段,tests/unit/__no_such__.py,scripts/run_validate.py,covered,ok\n")
    p4 = f.name
v, n, _ = trace_lint.lint(p4)
check("VER 文件不存在 → 悬空引用红", any("不存在" in x for x in v), str(v))
os.unlink(p4)

# 5. 合法 waiting（带 note）→ 绿
with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                  encoding="utf-8") as f:
    f.write(HDR + "REQ-X-5,字段,tests/unit/test_evidence.py,scripts/run_validate.py,waiting,等 truth_pack 回填\n")
    p5 = f.name
v, n, _ = trace_lint.lint(p5)
check("waiting 带 note → 绿", v == [], str(v))
os.unlink(p5)

# 6. 真实 trace.csv → 无违规
real = os.path.join(os.path.dirname(__file__), "..", "..", "tests", "trace.csv")
v, n, rows = trace_lint.lint(real)
check("真实 trace.csv：无违规（%d 条 REQ）" % n, v == [] and n >= 20, str(v[:3]))

# 7. req_id 格式
with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                  encoding="utf-8") as f:
    f.write(HDR + "X-1,字段,tests/unit/test_evidence.py,scripts/run_validate.py,covered,ok\n")
    p7 = f.name
v, n, _ = trace_lint.lint(p7)
check("req_id 无 REQ- 前缀 → 红", any("前缀" in x for x in v), str(v))
os.unlink(p7)

print("=" * 60)
print("TRACE LINT TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
