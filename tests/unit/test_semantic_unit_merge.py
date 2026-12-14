# -*- coding: utf-8 -*-
"""semantic_unit.build_units 的合并回归（2026-12-14）。

用户指出 I0013 的上下文截图不对 —— 追到根因：`build_units` 的并集尺寸上限
`MAX_H=260` 把同一处标注的两家读数（IoU=0.86）拒掉了（合并框高 265.96）。
而函数自己的 docstring 写着「IoU ≥ 0.5 → 同一处被读成多条，**必**合并」。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import semantic_unit as SU   # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  ❌ %-46s %s" % (name, detail if detail is not None else ""))


def main():
    # I0013 / I0015 的真实框（10 L97, page 1）
    i13 = {"id": "I0013", "bbox": [1129.0, 328.0, 1230.0, 585.0], "page": 1,
           "review_required": True}
    i15 = {"id": "I0015", "bbox": [1135.6, 339.12, 1228.9, 593.96], "page": 1}
    u = SU.build_units([i13, i15])
    check("IoU 0.86 的两条必须合并（不再被 MAX_H 260 挡）",
          len(u) == 1 and {m["id"] for m in u[0]["members"]} == {"I0013", "I0015"}, u)

    # 反例：IoU 远小于 0.5、且并集超上限的两条不应合并（防链式扩张）
    a = {"id": "A", "bbox": [0, 0, 100, 200], "page": 1}
    b = {"id": "B", "bbox": [0, 250, 100, 450], "page": 1}   # 垂直 gap 50，合并高 450>260
    check("超上限且不重叠 → 不合并（防链式）", len(SU.build_units([a, b])) == 2,
          SU.build_units([a, b]))

    # 页不同不合并
    c = {"id": "C", "bbox": [1129.0, 328.0, 1230.0, 585.0], "page": 2}
    check("跨页不合并", len(SU.build_units([i13, c])) == 2)

    print("SEMANTIC_UNIT_MERGE TEST %d/%d" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
