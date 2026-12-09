# -*- coding: utf-8 -*-
"""test_vlm_score.py — 引擎可靠性评分（数值层面）。

要点：
  1. 采纳率只在**可交叉验证**项上算（单源项没有对错，不能计入分母）
  2. 几何权威项（C013）是唯一外部真值样本，单独统计
  3. 排序按采纳率，不按读得多
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import vlm_score as vs  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def item(token, votes, status="ACCEPT", l4=None, conf=None):
    return {"token": token, "votes": votes, "status": status, "l4": l4 or {}, "conf": conf}


items = [
    # 两家一致 → 都算采纳
    item("φ48", {"paddle_l1": "φ48", "hunyuan_l2": "48"}),
    # 冲突，L4 按几何选了 ∅4.2（C013）→ 只有 L2-a 对
    item("704.2±0.1", {"paddle_l1": "704.2±0.1", "hunyuan_l2": "∅4.2±0.1"},
         status="CONFLICT",
         l4={"decision": "accept", "chosen": "∅4.2±0.1",
             "reason_code": "C013_GEOM_AUTHORITY_MATCH"}),
    # 单源：不计入分母
    item("仅L3", {"teleocr_l3": "仅L3"}, status="SINGLE"),
    # 噪声
    item("碎片", {"paddle_l1": "碎片"}, status="OCR_NOISE"),
]
sc = vs.score_items(items)

check("L1 参与 3 项", sc["paddle_l1"]["n"] == 3, str(sc["paddle_l1"]["n"]))
check("L1 唯一项 1（噪声那条）", sc["paddle_l1"]["unique"] == 1, str(sc["paddle_l1"]["unique"]))
check("L1 可交叉验证 2（单源项不计入分母）", sc["paddle_l1"]["multi"] == 2,
      str(sc["paddle_l1"]["multi"]))
check("L1 采纳 1/2 = 50%", sc["paddle_l1"]["agree_rate"] == 0.5, str(sc["paddle_l1"]))
check("L2-a 采纳 2/2（φ48 vs 48 属写法差异，不算错）",
      sc["hunyuan_l2"]["agree_rate"] == 1.0 and sc["hunyuan_l2"]["multi"] == 2,
      str(sc["hunyuan_l2"]))
check("L3 全是单源 → 采纳率为 None（不虚报）", sc["teleocr_l3"]["agree_rate"] is None,
      str(sc["teleocr_l3"]))
check("L1 噪声计数 1", sc["paddle_l1"]["noise"] == 1, str(sc["paddle_l1"]["noise"]))
check("几何项样本只算 C013 那条", sc["paddle_l1"]["geom_multi"] == 1
      and sc["hunyuan_l2"]["geom_multi"] == 1, str(sc["paddle_l1"].get("geom_multi")))
check("几何项上 L1 = 0/1（读错被记下）", sc["paddle_l1"]["geom_agree_rate"] == 0.0)
check("几何项上 L2-a = 1/1", sc["hunyuan_l2"]["geom_agree_rate"] == 1.0)

order = [e for e, _ in vs.rank(sc) if sc[e]["agree_rate"] is not None]
check("排序：采纳率高的在前", order == ["hunyuan_l2", "paddle_l1"], str(order))
check("结论句包含采纳率", "采纳率" in vs.verdict(sc), vs.verdict(sc)[:40])

md = "\n".join(vs.md_table(sc, {"paddle_l1": {"peak_mib": 4670, "delta_mib": 3217}}))
check("表里带几何项列", "几何项采纳" in md)
check("表里带显存列", "显存峰值" in md)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("VLM SCORE TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
