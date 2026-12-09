# -*- coding: utf-8 -*-
"""跨线证据融合（src/merge_evidence.py）单元测试。

实测依据（T01）：DXF 看到 DIMENSION 72 缺失 + 3 圆缺失 + DIMENSION 110 多出；
PDF 看到 φ72 缺失 + 花键符号变化；110 因 OCR 漏读 PDF 看不到。
→ 72 两线印证，110 仅 DXF，花键符号仅 PDF。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import merge_evidence as me  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


# ============ 1. 数值提取：只从结构化字段 ============
f_dxf = {"check": "双版矢量差分", "text": "仅框架1有 DIMENSION @(320,169)",
         "detail": {"type": "DIMENSION", "measurement": 72.0}}
check("DXF 取值: 取 measurement", me.values_from_dxf_finding(f_dxf) == [72.0],
      str(me.values_from_dxf_finding(f_dxf)))
check("DXF 取值: **不把坐标当数值**（320/169 不入结果）",
      all(v not in (320.0, 169.0) for v in me.values_from_dxf_finding(f_dxf)),
      str(me.values_from_dxf_finding(f_dxf)))

f_rad = {"detail": {"radius": 36.0}}
check("DXF 取值: 取 radius", me.values_from_dxf_finding(f_rad) == [36.0])

f_vals = {"detail": {"values": [29.5, 31.0, 36.0]}}
check("DXF 取值: 取 values 列表",
      me.values_from_dxf_finding(f_vals) == [29.5, 31.0, 36.0],
      str(me.values_from_dxf_finding(f_vals)))

f_none = {"detail": {"type": "LINE"}}
check("DXF 取值: 无数值 → 空", me.values_from_dxf_finding(f_none) == [])

# ============ 2. PDF 侧数值（文本可正则） ============
check("PDF 取值: φ72 → 72", me.values_from_pdf_finding({"text": "φ72"}) == [72.0])
check("PDF 取值: φ42 H7 → 42,7",
      me.values_from_pdf_finding({"text": "φ42 H7"}) == [7.0, 42.0],
      str(me.values_from_pdf_finding({"text": "φ42 H7"})))
check("PDF 取值: 无数字 → 空",
      me.values_from_pdf_finding({"text": "技术要求"}) == [])

# ============ 3. 交叉匹配（T01 真实场景） ============
dxf_f = [
    {"check": "dxf", "text": "仅A有 DIMENSION 72", "detail": {"measurement": 72.0}},
    {"check": "dxf", "text": "仅A有 CIRCLE r=36", "detail": {"radius": 36.0}},
    {"check": "dxf", "text": "仅B有 DIMENSION 110", "detail": {"measurement": 110.0}},
]
pdf_f = [
    {"check": "pdf", "text": "φ72"},                       # 与 72 对应
    {"check": "pdf", "text": "□8×42×48×8 EQS"},            # 无数值对应（符号类）
]
m = me.cross_match(dxf_f, pdf_f)
check("匹配: 72 两线印证", len(m["cross"]) == 1 and m["cross"][0]["value"] == 72.0,
      str([(c["value"]) for c in m["cross"]]))
check("匹配: 110 只在 DXF（PDF 漏读）",
      any(o["values"] == [110.0] for o in m["dxf_only"]),
      str([o["values"] for o in m["dxf_only"]]))
check("匹配: 36 只在 DXF（圆缺失，PDF 看不到）",
      any(o["values"] == [36.0] for o in m["dxf_only"]))
check("匹配: 花键符号只在 PDF",
      any("8×42" in (o["finding"].get("text") or "") for o in m["pdf_only"]),
      str([o["finding"] for o in m["pdf_only"]]))

# 一条 PDF 发现只能被用一次
dxf_dup = [{"detail": {"measurement": 72.0}}, {"detail": {"measurement": 72.0}}]
pdf_one = [{"text": "φ72"}]
m2 = me.cross_match(dxf_dup, pdf_one)
check("匹配: 一对一（PDF 不被重复占用）",
      len(m2["cross"]) == 1 and len(m2["dxf_only"]) == 1,
      "cross=%d dxf_only=%d" % (len(m2["cross"]), len(m2["dxf_only"])))

# 无数字的发现不参与匹配，但也不丢
m3 = me.cross_match([{"detail": {"type": "LINE"}}], [{"text": "技术要求"}])
check("匹配: 无数字项全部保留（各归各的 only）",
      len(m3["dxf_only"]) == 1 and len(m3["pdf_only"]) == 1, str(m3))

# ============ 4. 容差 ============
m4 = me.cross_match([{"detail": {"measurement": 72.0}}], [{"text": "φ72.00"}])
check("容差: 72 与 72.00 视为相同", len(m4["cross"]) == 1, str(m4))
m5 = me.cross_match([{"detail": {"measurement": 72.0}}], [{"text": "φ73"}])
check("容差: 72 与 73 不匹配", len(m5["cross"]) == 0 and len(m5["dxf_only"]) == 1,
      str(m5["cross"]))

# ============ 5. 汇总 ============
s = me.summarize(m, {"noise": 15, "reliable": True})
check("汇总: 计数正确",
      s["n_cross"] == 1 and s["n_pdf_only"] == 1 and s["n_dxf_only"] == 2, str(s))
check("汇总: note 说明并列不覆盖", "不互相覆盖" in s["note"], s["note"])
check("汇总: 带上 PDF 噪声数", s["pdf_noise"] == 15, str(s["pdf_noise"]))

# ============ 6. 确定性 ============
check("确定性: 三次结果一致",
      len({str(me.cross_match(dxf_f, pdf_f)) for _ in range(3)}) == 1)

print("-" * 56)
print("MERGE_EVIDENCE TEST %d/%d" % (_n[0] - len(_fail), _n[0]))
if _fail:
    print("FAILED:", _fail)
    sys.exit(1)
