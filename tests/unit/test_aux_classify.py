# -*- coding: utf-8 -*-
"""形态判据（aux_classify）单元回归。

样本全部取自 2026-12-10 批次2 契约的**真实 token**，逐条注明来源，
其中「v1 误杀段」是当天废弃的第一版判据踩过的真坑，永久留作回归。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import aux_classify as A  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def it(tok, bbox=(0, 0, 10, 10), page=1, dom="dimension", rev=True, **kw):
    d = {"token": tok, "bbox": list(bbox), "page": page, "domain": dom,
         "status": "SINGLE", "review_required": rev, "l4": {}}
    d.update(kw)
    return d


# ================================================================ v1 误杀段（永久回归）
print("[1] v1 误杀回归：带公差语义绝不许判日期/垃圾")
for t in ("1650.6±0.4", "1482.4±0.3"):
    check("%s 必须 SAFE" % t, A.classify_token(t) is None, str(A.classify_token(t)))

print("[2] 合法小数绝不许当前导零垃圾（v1 把 0.8/0.2/0.5 判废）")
for t in ("0.8", "0.2", "0.5", "0.75", "1.25"):
    check("%s 必须 SAFE" % t, A.classify_token(t) is None, str(A.classify_token(t)))

print("[3] 真实尺寸全形态必须 SAFE")
for t in ("4-5.2±0.1", "2-Ø3.3±0.1", "583±0.3", "1022 ±0.1", "615+0.30",
          "4-6+0.1", "19±0.2", "24(h)", "2.4", "570.9±0.3", "16-0.5", "R5"):
    check("%s 必须 SAFE" % t, A.classify_token(t) is None, str(A.classify_token(t)))

# ================================================================ 正例
print("[4] C027 孤立公差残片（只有偏差无主值）")
for t in ("+0.20", "-0.1", "+00.5", "+0.50", "+00.25"):
    v = A.classify_token(t)
    check("%s -> C027/aux" % t,
          v and v["reason"] == A.REASON_ORPHAN and v["domain"] == "aux", str(v))

print("[5] C025 整句说明文字 -> text")
for t in ("6.每条刮伤长度<50m", "3、未标示尺寸请参考3D数模。", "1、△A为关键",
          "0.6两端深度90mm", "6.8mm 1166A二排侧窗遮阳帘"):
    v = A.classify_token(t)
    check("%s -> C025/text" % t,
          v and v["reason"] == A.REASON_TEXT and v["domain"] == "text", str(v))

print("[6] C026 日期 / 零件号 / 发行章 -> aux")
for t in ("2026.0", "2026-10", "2026.10.20", "CA02-02-2024", "CB07-01-2022",
          "2026.10.20发行章"):
    v = A.classify_token(t)
    check("%s -> C026/aux" % t,
          v and v["reason"] == A.REASON_META and v["domain"] == "aux", str(v))

print("[7] C023 前导零 / 纯符号 -> NOISE")
for t in ("02", "0315", "⊕"):
    v = A.classify_token(t)
    check("%s -> C023/NOISE" % t,
          v and v["reason"] == A.REASON_NOISE and v["status"] == "NOISE", str(v))

print("[8] 裸零本模块不越权（既有判据按短边 25px 判定）")
for t in ("0", "0.0", "00"):
    check("%s 不动" % t, A.classify_token(t) is None, str(A.classify_token(t)))

print("[9] 极短中文不误判（单字标注）")
for t in ("材", "料", "孔"):
    check("%s 不动" % t, A.classify_token(t) is None, str(A.classify_token(t)))

# ================================================================ classify() 行为
print("[10] classify 只动标注域 + review_required")
items = [
    it("2026.0"),                                  # 动
    it("⊕"),                                       # 动
    it("2026.0", dom="text"),                      # 域不对，不动
    it("2026.0", rev=False),                       # 非待人工，不动
    it("2026.0", status="ACCEPT", dom="dimension"),  # 已定论，不动
    it("2026.0", dom="seq_mark"),                  # 已重判，不动
    it("583±0.3"),                                 # 真尺寸，不动
]
n_before = len(items)
r = A.classify(items)
check("只移 2 条", len(r["moved"]) == 2, str(r["counts"]))
check("零丢弃：条目数不变", len(items) == n_before)
check("被动过的条目仍 review_required",
      all(items[k]["review_required"] for k in (0, 1)), str([items[k]["review_required"] for k in (0, 1)]))
check("text 域条目原样", items[2]["domain"] == "text" and "aux_classify" not in items[2])
check("ACCEPT 条目原样", items[4]["status"] == "ACCEPT" and "aux_classify" not in items[4])
check("seq_mark 条目原样", items[5]["domain"] == "seq_mark")
check("真尺寸原样", "aux_classify" not in items[6])

print("[11] 留痕字段完整（token/page/bbox/old_domain/new_domain/reason）")
m = r["moved"][0]
check("留痕含全部字段",
      {"token", "page", "bbox", "old_domain", "new_domain", "reason", "why"} <= set(m), str(m))
check("原域记下来了", m["old_domain"] == "dimension", str(m))
check("l4.reason_code 同步", items[0]["l4"].get("reason_code") == A.REASON_META,
      str(items[0]["l4"]))

print("[12] AUX_CLASSIFY=0 可整体回退")
os.environ["AUX_CLASSIFY"] = "0"
import importlib
importlib.reload(A)
items2 = [it("2026.0")]
r2 = A.classify(items2)
check("回退后一条不动", len(r2["moved"]) == 0 and "aux_classify" not in items2[0])
os.environ["AUX_CLASSIFY"] = "1"
importlib.reload(A)

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("FAIL %s  %s" % (name, detail))
print("AUX_CLASSIFY TEST %d/%d" % (len(results) - len(bad), len(results)))
sys.exit(1 if bad else 0)
