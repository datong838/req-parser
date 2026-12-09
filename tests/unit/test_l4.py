# -*- coding: utf-8 -*-
"""test_l4.py — L4 有界仲裁：只裁"拿不定的"，且不改读数、不造新值。

不加载模型、不占 GPU。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import l4_arbitrate as l4  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def item(token, status, votes=None, conf=None):
    return {"token": token, "status": status, "bbox": [0, 0, 10, 10], "page": 1,
            "sources": list((votes or {}).keys()), "votes": votes or {}, "conf": conf}


# R0 不该叫它的时候不插嘴
d = l4.arbitrate(item("φ48", "AUTO_PASS", {"a": "φ48", "b": "φ48", "c": "φ48"}))
check("AUTO_PASS 不仲裁", d["decision"] == l4.DEC_SKIP, d["decision"])

# R1 全无输出 → fail-closed 转人工
d = l4.arbitrate(item("", "NO_EVIDENCE", {}))
check("无候选转人工", d["decision"] == l4.DEC_CONFIRM and d["reason_code"] == l4.R_NO_DECISION,
      d["reason_code"])

# R2 归一后同值（φ48 vs Ø48）→ 判写法差异，不改读数
d = l4.arbitrate(item("φ48", "CONFLICT", {"a": "φ48", "b": "Ø48"}))
check("写法差异可裁", d["decision"] == l4.DEC_ACCEPT and d["reason_code"] == l4.R_TWO_NO_ARB,
      d["reason_code"])
check("裁决值来自候选池（不造新值）", d["chosen"] in d["candidates"], str(d["chosen"]))

# R3 易混字符（0/O）→ 可裁
d = l4.arbitrate(item("φO.8", "CONFLICT", {"a": "φO.8", "b": "φ0.8"}))
check("易混字符可裁", d["decision"] == l4.DEC_ACCEPT and d["reason_code"] == l4.R_OCR_GAP,
      d["reason_code"])

# R4 符号补全：φ48 与 48（长度不同也必须认出来）
d = l4.arbitrate(item("φ48", "CONFLICT", {"a": "φ48", "b": "48"}))
check("符号补全可裁", d["decision"] == l4.DEC_ACCEPT and d["chosen"] == "φ48", str(d["chosen"]))

# R5 真冲突（48 vs 46）→ 不许挑一个信
d = l4.arbitrate(item("48", "CONFLICT", {"a": "48", "b": "46"}))
check("真冲突转人工", d["decision"] == l4.DEC_CONFIRM and d["reason_code"] == l4.R_CONTRADICT,
      d["reason_code"])

# R6 单源 → 不升格
d = l4.arbitrate(item("φ48", "SINGLE", {"a": "φ48"}))
check("单源不升格", d["decision"] == l4.DEC_CONFIRM and d["reason_code"] == l4.R_SINGLE,
      d["reason_code"])

# R7 非对称公差 → 下偏差必须人工
d = l4.arbitrate(item("48 +0.1", "ASYM_TOLERANCE", {"a": "48 +0.1", "b": "48"}))
check("非对称公差转人工", d["decision"] == l4.DEC_CONFIRM and d["reason_code"] == l4.R_OFFSET,
      d["reason_code"])

# 有界性：候选池之外的值永远不可能被选中
d = l4.arbitrate(item("48", "CONFLICT", {"a": "48", "b": "46"}), candidates=["48", "46"])
check("裁决不超出候选池", d["chosen"] in (None, "48", "46"), str(d["chosen"]))
check("预裁决标记存在", d["provisional"] is True)

# 依据可追溯：每条结论带投票来源
d = l4.arbitrate(item("φ48", "CONFLICT", {"a": "φ48", "b": "48"}))
check("带依据（引擎+文本+bbox）",
      d["basis"] and all({"engine", "text", "bbox"} <= set(b) for b in d["basis"]),
      str(d["basis"]))

# 批量
batch = l4.arbitrate_items([item("φ48", "AUTO_PASS", {"a": "φ48"}),
                            item("48", "CONFLICT", {"a": "48", "b": "46"}),
                            item("φ48", "SINGLE", {"a": "φ48"})])
check("批量统计正确",
      batch["stats"][l4.DEC_SKIP] == 1 and batch["stats"][l4.DEC_CONFIRM] == 2,
      str(batch["stats"]))
check("未决清单只含 need_confirm", all(x["decision"] == l4.DEC_CONFIRM
                                       for x in batch["unresolved"]))



# ---- R10 粒度差异（2026-12-07 用户裁决：取细粒度那条）----
_it = {"token": "文件编号", "status": "CONFLICT", "bbox": [1, 1, 2, 2], "page": 1,
       "domain": "text",
       "votes": {"paddle_l1": "文件编号", "hunyuan_l2": "文件编号 FM-RD-049"}}
_d = l4.arbitrate(_it)
check("R10 子串粒度差异 → accept 细粒度", _d["decision"] == "accept" and _d["chosen"] == "文件编号",
      str((_d["decision"], _d.get("chosen"))))
check("R10 原因码 C015", _d["reason_code"] == "C015_GRANULARITY_DIFF", str(_d["reason_code"]))

_it2 = {"token": "8.7", "status": "CONFLICT", "bbox": [1, 1, 2, 2], "page": 1,
        "domain": "dimension",
        "votes": {"paddle_l1": "8.7±0.1", "hunyuan_l2": "8.7"}}
_d2 = l4.arbitrate(_it2)
check("R10 数值粒度取完整形式（8.7 → 8.7±0.1，用户 2026-12-07 裁决）",
      _d2["reason_code"] == "C015_GRANULARITY_DIFF" and _d2["chosen"] == "8.7±0.1",
      str((_d2["reason_code"], _d2.get("chosen"))))

_it3 = {"token": "8.7", "status": "CONFLICT", "bbox": [1, 1, 2, 2], "page": 1,
        "domain": "dimension",
        "votes": {"paddle_l1": "8.7", "hunyuan_l2": "8.7±0.1"}}
_d3 = l4.arbitrate(_it3)
check("R10-b 数值粒度 → 取带公差的完整形式",
      _d3["decision"] == "accept" and _d3["chosen"] == "8.7±0.1",
      str((_d3["decision"], _d3.get("chosen"))))

_it4 = {"token": "0.1", "status": "CONFLICT", "bbox": [1, 1, 2, 2], "page": 1,
        "domain": "dimension",
        "votes": {"paddle_l1": "0.1", "hunyuan_l2": "8.7±0.1"}}
_d4 = l4.arbitrate(_it4)
check("R10-b 首数不同不许取超集（0.1 vs 8.7±0.1）",
      _d4["reason_code"] != "C015_GRANULARITY_DIFF", str(_d4["reason_code"]))

def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("L4 TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
