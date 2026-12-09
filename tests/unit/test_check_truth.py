# -*- coding: utf-8 -*-
"""真值基线校验（scripts/check_truth.py）单元测试。

只测"校验逻辑"本身（结构校验、分源交叉校验），不依赖真实 DXF/PDF。
真实数据的校验在 `python scripts/check_truth.py --with-pdf` 里跑。

设计要点（实测教训）：
- detected 条目必须带 expect（否则无法防退化）
- expect 必须带 expect_source（dxf/pdf）——否则 DXF-only 模式会误报
  "能力退化"（实测：T01-3/T01-8 的证据只在 PDF 侧）
- 未跑的来源要**显式跳过并提示**，不能静默当通过
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import check_truth as ct  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def mk_items():
    """造一份合法的 32 条（T01×8 + 其余各 6）。"""
    items = []
    for i in range(1, 9):
        items.append({"drawing": "T01", "no": str(i), "desc": "d%d" % i,
                      "status": "detected", "expect": "E%d" % i,
                      "expect_source": "dxf", "evidence": "ev"})
    for d in ("T02", "T03", "T04", "T05"):
        for i in range(1, 7):
            items.append({"drawing": d, "no": str(i), "desc": "d",
                          "status": "missed", "evidence": "why"})
    return items


# ============ 1. 结构校验：合法文档 ============
doc_ok = {"items": mk_items()}
check("结构: 32 条合法文档无错", ct.validate_structure(doc_ok) == [],
      str(ct.validate_structure(doc_ok)[:3]))

# ============ 2. 结构校验：各类错误必须报 ============
d = {"items": mk_items()[:-1]}
check("结构: 条数不足要报", any("32" in e for e in ct.validate_structure(d)),
      str(ct.validate_structure(d)[:2]))

d = {"items": mk_items()}
d["items"][0]["status"] = "ok"          # 非法状态
check("结构: 非法 status 要报",
      any("status" in e for e in ct.validate_structure(d)), str(ct.validate_structure(d)[:2]))

d = {"items": mk_items()}
d["items"][0]["expect"] = ""            # detected 但缺 expect
check("结构: detected 缺 expect 要报",
      any("expect" in e for e in ct.validate_structure(d)), str(ct.validate_structure(d)[:2]))

d = {"items": mk_items()}
d["items"][10]["evidence"] = ""         # missed 但缺 evidence
check("结构: missed 缺 evidence 要报",
      any("evidence" in e for e in ct.validate_structure(d)),
      str(ct.validate_structure(d)[:2]))

d = {"items": mk_items()}
d["items"][0]["drawing"] = "T99"
check("结构: 未知图纸代号要报",
      any("T99" in e for e in ct.validate_structure(d)), str(ct.validate_structure(d)[:2]))

# 编号不连续
d = {"items": mk_items()}
d["items"][0]["no"] = "9"               # T01 变成 2..9，缺 1 多 9
errs = ct.validate_structure(d)
check("结构: 编号不连续要报", any("编号" in e for e in errs), str(errs[:2]))

# ============ 3. 交叉校验：分源 ============
doc = {"items": [
    {"drawing": "T01", "no": "1", "status": "detected",
     "expect": "DXF_ONLY_EVIDENCE", "expect_source": "dxf"},
    {"drawing": "T01", "no": "2", "status": "detected",
     "expect": "PDF_ONLY_EVIDENCE", "expect_source": "pdf"},
]}
fails, skipped = ct.check_expect(doc, "DXF_ONLY_EVIDENCE", "", with_pdf=False)
check("校验: DXF 证据命中", not any(f["no"] == "1" for f in fails), str(fails))
check("校验: PDF 证据在未跑 PDF 时被跳过（不误报）",
      len(skipped) == 1 and skipped[0]["no"] == "2", str(skipped))

fails2, skipped2 = ct.check_expect(doc, "DXF_ONLY_EVIDENCE", "PDF_ONLY_EVIDENCE",
                                   with_pdf=True)
check("校验: 含 PDF 时两条都通过", not fails2 and not skipped2,
      "fails=%s skipped=%s" % (fails2, skipped2))

# 证据缺失要报
fails3, _ = ct.check_expect(doc, "nothing here", "nothing here", with_pdf=True)
check("校验: 证据缺失要报 2 条", len(fails3) == 2, str(fails3))

# 来源标错：证据实际在 PDF，却标 dxf → 应报（这正是防退化的作用）
doc_wrong = {"items": [{"drawing": "T01", "no": "3", "status": "detected",
                        "expect": "PDF_ONLY_EVIDENCE", "expect_source": "dxf"}]}
fails4, _ = ct.check_expect(doc_wrong, "DXF_ONLY_EVIDENCE", "PDF_ONLY_EVIDENCE",
                            with_pdf=True)
check("校验: 来源标错要报（不因另一端有而不报）", len(fails4) == 1, str(fails4))

# ============ 4. 统计 ============
s = ct.summarize({"items": mk_items()})
check("统计: detected=8", s["by_status"]["detected"] == 8, str(s["by_status"]))
check("统计: total=32", s["total"] == 32, str(s["total"]))
check("统计: detect_rate=0.25", abs(s["detect_rate"] - 0.25) < 1e-9, str(s["detect_rate"]))
check("统计: 按图纸分组齐全", set(s["by_drawing"]) == {"T01", "T02", "T03", "T04", "T05"},
      str(s["by_drawing"].keys()))
check("统计: T01 检出 8/8", s["by_drawing"]["T01"]["detected"] == 8)

# ============ 5. 真实真值文件结构合格 ============
real = ct.load_truth()
errs = ct.validate_structure(real)
check("真实真值文件: 结构无错", errs == [], str(errs[:3]))
real_s = ct.summarize(real)
check("真实真值文件: 32 条", real_s["total"] == 32, str(real_s["total"]))
# 计数据随能力推进更新：符号朝向 +4（15→19）、公差框码位 +1（→20）、
# 螺纹画法 +1（→21）、公差带大小写 +1（→22）、剖切箭头 +1（→23）。
# 这里锁的是"总数守恒 + 三态之和"，避免改一条忘另一条（盲区 13）。
check("真实真值文件: 检出 23 条", real_s["by_status"]["detected"] == 23,
      str(real_s["by_status"]))
check("真实真值文件: 三态之和 == 32",
      sum(real_s["by_status"].values()) == real_s["total"] == 32,
      str(real_s["by_status"]))
check("真实真值文件: 每条 detected 都有 expect_source",
      all(it.get("expect_source") in ("dxf", "pdf")
          for it in real["items"] if it.get("status") == "detected"),
      str([it["no"] for it in real["items"]
           if it.get("status") == "detected" and not it.get("expect_source")]))

# ============ 6. 缺口③：能力边界划界（expected_status=unknown） ============
# 方案 §10：3 条未检出真值标 expected_status=unknown，不计漏检，单列边界覆盖率。
check("真实真值文件: 3 条划为能力边界", real_s["deferred_count"] == 3,
      str(real_s["deferred_count"]))
check("真实真值文件: 射程内 = 32 - 3 = 29", real_s["in_scope"] == 29,
      str(real_s["in_scope"]))
check("真实真值文件: 全量检出率与射程内检出率**同时**给出且不同",
      real_s["detect_rate"] < real_s["detect_rate_in_scope"],
      "%s vs %s" % (real_s["detect_rate"], real_s["detect_rate_in_scope"]))
check("真实真值文件: 边界条目都在契约枚举内",
      all(it["deferred"] in ct.deferred_enum() for it in real_s["deferred"]),
      str([it["deferred"] for it in real_s["deferred"]]))
check("真实真值文件: 边界条目状态仍为 missed（划界不等于改成检出）",
      all(it.get("status") == "missed" for it in real["items"]
          if it.get("expected_status") == "unknown"))

_items = mk_items()
_items[0].update({"expected_status": "unknown", "deferred": "projection_inference"})
_s = ct.summarize({"items": _items})
check("统计: 边界条目从射程内分母里扣除（8 detected / 31 射程内）",
      _s["in_scope"] == 31 and _s["deferred_count"] == 1,
      "%s / %s" % (_s["in_scope"], _s["deferred_count"]))
check("统计: border_share = 1/32", abs(_s["border_share"] - 1 / 32.0) < 1e-3,
      str(_s["border_share"]))

_good = [dict(x) for x in mk_items()]   # 不能用 _items：前面那条用例已把它改脏
# mk_items 里 T01 八条全是 detected，第 9 条（index 8 = T02-1）才是 missed
_good[8].update({"expected_status": "unknown", "deferred": "shape_semantics"})
check("结构: 合法的 expected_status=unknown + deferred 不报错",
      ct.validate_structure({"items": _good}) == [],
      str(ct.validate_structure({"items": _good})[:2]))


def _bad(fn):
    items = [dict(x) for x in _items]
    fn(items)
    return ct.validate_structure({"items": items})


check("结构: expected_status 非 unknown 要报",
      any("expected_status 只能为" in e for e in _bad(
          lambda it: it[1].update({"expected_status": "detected"}))))
check("结构: deferred 不在契约枚举里要报",
      any("不在契约枚举" in e for e in _bad(
          lambda it: it[1].update({"expected_status": "unknown",
                                   "deferred": "3d_reconstruction"}))))
check("结构: 既说 unknown 又说 detected 要报（自相矛盾）",
      any("自相矛盾" in e or "要么在猜" in e for e in _bad(
          lambda it: it[0].update({"expected_status": "unknown",
                                   "deferred": "shape_semantics"}))))
check("结构: 只写 expected_status 不写 deferred 要报",
      any("不在契约枚举" in e for e in _bad(
          lambda it: it[1].update({"expected_status": "unknown"}))))

print("-" * 56)
print("CHECK_TRUTH TEST %d/%d" % (_n[0] - len(_fail), _n[0]))
if _fail:
    print("FAILED:", _fail)
    sys.exit(1)
