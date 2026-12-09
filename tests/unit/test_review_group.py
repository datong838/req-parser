# -*- coding: utf-8 -*-
"""test_review_group.py — 复核队列按值聚合（只改计数方式，不删项）。

为什么值得测：这个函数直接决定"给人看多少条"，一旦把不同值合并、
或者把明细丢了，都是在偷偷改变交付口径。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import output_contract as oc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def item(i, token, domain, status="SINGLE"):
    return {"id": "I%04d" % i, "token": token, "domain": domain, "status": status,
            "bbox": [0, 0, 1, 1], "page": 1, "sources": ["pdf_text"]}


review = [item(1, "±0.2", "tolerance"), item(2, "±0.2", "tolerance"),
          item(3, "±0.2", "tolerance"), item(4, "48", "dimension"),
          item(5, "48", "tolerance")]

g = oc.group_review(review)
check("同域同值合并成一组", len(g) == 3, str([(x["domain"], x["token"], x["count"]) for x in g]))
top = [x for x in g if x["token"] == "±0.2"][0]
check("组内计数正确", top["count"] == 3, str(top["count"]))
check("组内保留逐处明细", len(top["occurrences"]) == 3, str(len(top["occurrences"])))
check("明细带 id 与 bbox", all("id" in o and "bbox" in o for o in top["occurrences"]))
check("同值不同域不合并",
      len([x for x in g if x["token"] == "48"]) == 2,
      str([(x["domain"], x["token"]) for x in g]))

# 组内状态取"最需要人看的"
mixed = [item(1, "M6", "symbol", "SINGLE"), item(2, "M6", "symbol", "CONFLICT"),
         item(3, "M6", "symbol", "SYMBOL_SUSPECT")]
gm = oc.group_review(mixed)[0]
check("组状态取最严重（CONFLICT 优先）", gm["status"] == "CONFLICT", gm["status"])

# 空队列不炸
check("空复核队列返回空组", oc.group_review([]) == [])

# 明细总量守恒：分组不丢项
check("分组后总计数 = 原项数",
      sum(x["count"] for x in g) == len(review), str(sum(x["count"] for x in g)))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("REVIEW_GROUP TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
