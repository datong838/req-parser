# -*- coding: utf-8 -*-
"""兼容层（deprecated）：语义解释已并入知识库服务。

    from kb import get_kb
    get_kb().explain(token, item, items)

为什么还留着这个文件：`scripts/exp_semantic_77.py`、`scripts/make_review_pack*`
等脚本曾经 `import semantics`，直接删会让它们 ImportError。
这里只做转发，逻辑全在 `src/kb/semantic.py`（贴着知识库数据，零 IO）。

**新代码请直接用 `kb.get_kb().explain(...)`。**
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from kb import get_kb                        # noqa: E402
from kb.semantic import EXTRA, parse_frame    # noqa: E402,F401  兼容导出


def explain(token, item=None, items=None):
    """转发到知识库服务。返回 {kind, parts, frame, explain, context, unknown, basis}。"""
    return get_kb().explain(token, item, items)


if __name__ == "__main__":
    import json
    for t in (sys.argv[1:] or ["▽1 650.6±0.4", "⊕0.8 A B(M) C(M)", "C1", "10"]):
        r = explain(t)
        print("%-20r → [%s] %s" % (t, r["kind"], r["explain"]))
        if r.get("frame"):
            print("   frame:", json.dumps(r["frame"], ensure_ascii=False))
