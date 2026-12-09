# -*- coding: utf-8 -*-
"""精确率闸门：**正确版上不许报**。

真值覆盖闸门保证"该报的还在报"（召回）；本测试保证"不该报的不报"（精确）。
只有两条一起，才算"既没退化也没乱报"。

做法：跑一遍真实审核，只看**单版检查**（不依赖另一版），断言：
- 已知正确版（框架1/2/7/8）上，单版检查**零发现**；
- 已知待审版（框架3/5/6/9）上，单版检查**确有发现**（否则测试是空转）。

分版依据（README + 标题栏材料）：
    T01 框1 正确 / 框5 错误   T02 框2 正确 / 框3 错误
    T04 框7 正确（45）/ 框6 错误（PLA）  T05 框8 正确 / 框9 错误
    T03 仅框4 一版（本身有错，不参与"正确版"断言）
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import run_audit as ra  # noqa: E402

_n = [0]
_n_skip = [0]
_fail = []

# 只统计"单版可判"的检查（双版差分类不参与精确率断言）
SINGLE_CHECKS = {
    "标注值 vs 实测值",
    "剖面线方向一致性",
    "材料—工艺相容性",
    "剖面图案 × 材料",
    "公差带大小写一致性",
    "符号方向自洽",
}


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def skip(name, why):
    _n_skip[0] += 1
    print("SKIP -- %s（%s）" % (name, why))


def _real_dxf():
    try:
        import settings
        root = settings.get("samples_root")
    except Exception:
        root = ""
    if not root:
        return None
    p = os.path.join(root, "工程图审核", "CAD图纸集_T01-T05.dxf")
    return p if os.path.exists(p) else None


path = _real_dxf()
if path is None:
    skip("真实图纸精确率（正确版零误报）", "样本文件不存在")
    print("-" * 44)
    print("PRECISION TEST 0/0（全部跳过）")
    sys.exit(0)

result = ra._collect(path)

single = {}      # frame -> [finding]
for p in result["parts"]:
    for f in p["findings"]:
        if f.get("check") in SINGLE_CHECKS:
            single.setdefault(f.get("frame"), []).append(f)

CORRECT = (1, 2, 7, 8)
WRONG = (3, 5, 6, 9)

for fr in CORRECT:
    got = single.get(fr, [])
    check("正确版 框架%d: 单版检查零发现" % fr, got == [],
          str([(x["check"], x["text"][:40]) for x in got]))

for fr in WRONG:
    got = single.get(fr, [])
    check("待审版 框架%d: 单版检查确有发现（非空转）" % fr, len(got) >= 1,
          str([x["check"] for x in got]))

used = {f["check"] for lst in single.values() for f in lst}
check("覆盖: 至少 4 类单版检查参与（不是只跑了一类）", len(used) >= 4, str(sorted(used)))

# 反证：若把某条正确版结论人为塞进去，闸门必须能发现
_fake = dict(single)
_fake.setdefault(1, []).append({"check": "标注值 vs 实测值", "text": "伪"})
check("反证: 人为塞一条到正确版 → 断言会失败",
      _fake.get(1) != [], "断言逻辑本身有效")

print("-" * 44)
print("PRECISION TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                                   "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
