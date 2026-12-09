# -*- coding: utf-8 -*-
"""test_render_review.py — 复核清单 HTML 契约测试（纯逻辑，无 GPU）。

重点（都是会真出事的点）：
  - **转义**：token 含 `<`/`&`/引号时不得破相（也是注入面）
  - **零隐藏**：每个待人工项都必须出现在页面里（隐藏=丢项）
  - **缺图不崩**：裁剪图缺失要显示占位，行不能消失
  - **分组**：按语义区归类标题出现
"""
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import render_review as rr  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def mkdoc(items):
    return {
        "schema": "ParsedRequirement", "schema_version": "1.0",
        "source": {"file": "a<b>.pdf", "page": 1, "route": "L0_RENDER"},
        "items": items, "review_queue": [i for i in items if i["review_required"]],
        "metrics": {"capture_rate": 1.0, "unattended_rate": 0.5, "review_count": 1},
        "counts": {"items": len(items),
                   "review": sum(1 for i in items if i["review_required"]),
                   "by_status": {}},
        "engines": {}, "quality": {},
    }


tmp = tempfile.mkdtemp()
crop = os.path.join(tmp, "c.png")
from PIL import Image
Image.new("L", (40, 20), 200).save(crop)

items = [
    {"id": "I0001", "token": "<fcel>a&b", "status": "SINGLE", "review_required": True,
     "bbox": [1, 2, 3, 4], "page": 1, "sources": ["paddle_l1"],
     "votes": {"paddle_l1": "<fcel>a&b"}, "conf": 0.9,
     "note": "含特殊字符 <script>alert(1)</script>", "kind": "文字",
     "role": "main", "role_label": "主视图标注", "pos_group": "上部·左", "crop": crop,
     "dimension": {"nominal": None, "mode": "none"}},
    {"id": "I0002", "token": "792.2±0.6", "status": "ASYM_TOLERANCE",
     "review_required": True, "bbox": [5, 6, 7, 8], "page": 1,
     "sources": ["paddle_l1"], "votes": {"paddle_l1": "792.2±0.6"}, "conf": 0.99,
     "note": "疑为叠写非对称公差", "kind": "疑似畸形",
     "role": "tech_req", "role_label": "技术要求", "pos_group": "下部·右",
     "crop": os.path.join(tmp, "nope.png"),
     "dimension": {"nominal": "792.2", "mode": "sym", "upper": "+0.6",
                   "lower": "-0.6", "asym_suspected": True, "symbol_reliable": False}},
]
doc = mkdoc(items)
h = rr.render(doc)

# ===== 转义 =====
check("转义: <script> 被转义", "<script>alert(1)</script>" not in h)
check("转义: 出现 &lt;script&gt;", "&lt;script&gt;" in h)
check("转义: & 转义为 &amp;", "a&amp;b" in h)
check("转义: 文件名中的 <> 被转义", "a&lt;b&gt;.pdf" in h)
check("转义: 页面仍是合法结构", h.count("<html") == 1 and h.count("</html>") == 1)

# ===== 零隐藏 =====
for it in doc["review_queue"]:
    check("零隐藏: %s 在页面中" % it["id"], it["id"] in h)
check("零隐藏: 两项都出现", h.count("I0001") >= 1 and h.count("I0002") >= 1)

# ===== 缺图不崩 =====
check("缺图: 显示占位", "无裁剪图" in h)
check("缺图: 行未消失", "792.2±0.6" in h)
check("有图: 内嵌 data URI", "data:image/png;base64," in h)

# ===== 分组（按位置，事实）=====
check("分组: 出现位置区标题", "区（" in h)
check("分组: 上部·左 出现", "上部·左" in h, h[:200])
# 位置分组不依赖语义假设，换图也成立
items2 = [dict(items[0])]
items2[0]["pos_group"] = "下部·右"
items2[0].pop("role_label", None)
h2 = rr.render(mkdoc(items2))
check("分组: 无语义标签也能按位置分组", "下部·右" in h2)

# ===== 语义提示 =====
check("语义: 符号不可信被标出", "符号不可信" in h)
check("语义: 标称/上下偏差展示", "标称 792.2" in h and "+0.6" in h)

# ===== 指标卡 =====
check("指标: 捕获率显示", "100.0%" in h)
check("指标: 无人值守率显示", "50.0%" in h)

# ===== 落盘 =====
p = rr.dump(doc, os.path.join(tmp, "r.html"))
check("落盘: 文件存在且非空", os.path.exists(p) and os.path.getsize(p) > 500)
back = open(p, encoding="utf-8").read()
check("落盘: UTF-8 中文正常", "需求解析" in back and "复核" in back)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("RENDER_REVIEW TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
