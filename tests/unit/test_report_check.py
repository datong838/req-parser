# -*- coding: utf-8 -*-
"""报告自检（src/report_check.py）单元测试。

覆盖"报告自己会不会漏项/自相矛盾"——这是交付物层面唯一还没人拦的东西：
- 结论缺字段 → 渲染时可能被静默跳过（盲区 15）
- 卡片统计与明细对不上（盲区 13/44）
- 内存里对、写盘后丢字段/漏渲染（交付物独立复验）

注意：这里要测"该报错时报错"，不能只测"正常时通过"（盲区 1）。
"""
import json
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import report_check as rc  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def make_result(findings, counts=None):
    return {"n_frames": 1, "n_parts": 1, "counts": counts,
            "parts": [{"drawing_no": "T01", "name": "x", "n_versions": 2,
                       "material": "45", "findings": findings}]}


def f(text="标注 `90` 与实测 `330` 不符", level="high", frame=1, chk="标注值 vs 实测值"):
    return {"check": chk, "level": level, "text": text, "frame": frame}


# ============ 1. 结构检查 ============
ok = make_result([f(), f("剖面线出现 2 种方向", level="medium")])
check("结构: 正常报告 → 无问题", rc.check_structure(ok) == [], str(rc.check_structure(ok)))

missing = make_result([f(text="")])
check("结构: 缺 text → 报错", any("缺字段 text" in p for p in rc.check_structure(missing)),
      str(rc.check_structure(missing)))

bad_level = make_result([f(level="critical")])
check("结构: 非法 level → 报错",
      any("level 非法" in p for p in rc.check_structure(bad_level)),
      str(rc.check_structure(bad_level)))

short = make_result([f(text="OK")])
check("结构: 结论过短（占位）→ 报错",
      any("过短" in p for p in rc.check_structure(short)), str(rc.check_structure(short)))

empty_parts = {"n_frames": 3, "parts": []}
check("结构: 有图框但无 part → 报错",
      any("没有任何 part" in p for p in rc.check_structure(empty_parts)),
      str(rc.check_structure(empty_parts)))

# ============ 2. 计数一致性 ============
r = make_result([f(), f("剖面线出现 2 种方向", level="medium")],
                counts={"total": 2, "high": 1, "diff": 0, "medium": 1, "info": 0})
check("计数: 一致 → 无问题", rc.check_counts(r) == [], str(rc.check_counts(r)))
check("计数: 明细重算写回 _counts_detail",
      r["_counts_detail"]["total"] == 2 and r["_counts_detail"]["high"] == 1,
      str(r.get("_counts_detail")))

r_bad = make_result([f()], counts={"total": 5, "high": 3, "diff": 0, "medium": 0, "info": 0})
probs = rc.check_counts(r_bad)
check("计数: 卡片与明细不符 → 报错（合计）", any("合计" in p for p in probs), str(probs))
check("计数: 卡片与明细不符 → 报错（级别）", any("级别 high" in p for p in probs), str(probs))

# ============ 3. HTML 落项 ============
html_ok = "<td>标注 `90` 与实测 `330` 不符</td><td>剖面线出现 2 种方向</td>"
check("HTML: 每条都在 → 通过", rc.check_html(html_ok, ok) == [], str(rc.check_html(html_ok, ok)))

html_missing = "<td>标注 `90` 与实测 `330` 不符</td>"
probs = rc.check_html(html_missing, ok)
check("HTML: 少一条 → 报错并指明哪条",
      len(probs) == 1 and "剖面线出现 2 种方向" in probs[0], str(probs))

# 文本含 HTML 特殊字符时，要按转义后匹配（不能误报）
import html as _html_mod  # noqa: E402

special_text = "符号 'φ42 <H7>' 与规范不符"
special = make_result([f(text=special_text)])
# 与 render_html 的 _esc（html.escape，默认 quote=True）保持一致
html_esc = "<td>%s</td>" % _html_mod.escape(special_text)
check("HTML: 特殊字符按转义匹配 → 通过", rc.check_html(html_esc, special) == [],
      str(rc.check_html(html_esc, special)))
check("HTML: 未转义的原文反而匹配不上（说明确实是按转义比）",
      rc.check_html("<td>%s</td>" % special_text, special) != [])

# ============ 4. 磁盘交付物独立复验 ============
tmp = tempfile.mkdtemp(prefix="rc_")
data = {"source": "x.dxf", "result": ok, "checks": []}
with open(os.path.join(tmp, "audit.json"), "w", encoding="utf-8") as fh:
    json.dump(data, fh, ensure_ascii=False)
with open(os.path.join(tmp, "audit.html"), "w", encoding="utf-8") as fh:
    fh.write(html_ok)
check("交付: 完整 → 通过", rc.check_delivery(tmp) == [], str(rc.check_delivery(tmp)))

check("交付: 缺 audit.html → 报错", rc.check_delivery(tempfile.mkdtemp()) == ["缺少 audit.json"]
      or "缺少 audit.html" in rc.check_delivery(tempfile.mkdtemp()))

# 写了 json 但 HTML 少一条 → 独立复验能抓到
with open(os.path.join(tmp, "audit.html"), "w", encoding="utf-8") as fh:
    fh.write(html_missing)
probs = rc.check_delivery(tmp)
check("交付: 磁盘 HTML 少一条 → 报错（内存对、交付物不对）",
      any("剖面线出现 2 种方向" in p for p in probs), str(probs))

# 序列化丢 parts
bad = {"source": "x.dxf", "result": {"n_frames": 1, "parts": []}}
with open(os.path.join(tmp, "audit.json"), "w", encoding="utf-8") as fh:
    json.dump(bad, fh, ensure_ascii=False)
with open(os.path.join(tmp, "audit.html"), "w", encoding="utf-8") as fh:
    fh.write(html_ok)
check("交付: json 丢 parts → 报错",
      any("序列化丢失" in p or "没有任何 part" in p for p in rc.check_delivery(tmp)),
      str(rc.check_delivery(tmp)))

# ============ 4.5 --truth 渲染（曾经是坏的，用 >/dev/null 掩盖了） ============
import run_audit as ra  # noqa: E402

res = make_result([f()])
truth_dict = {"schema": "Truth", "items": [
    {"drawing": "T01", "no": "1", "desc": "示例纠错点", "status": "detected",
     "evidence": "某证据"},
    {"drawing": "T02", "no": "6", "desc": "未检出的点", "status": "missed",
     "evidence": "某原因"},
]}
try:
    html_t = ra.render_html(res, truth_dict)
    _ok = True
except Exception as ex:   # noqa: BLE001
    html_t, _ok = "", False
    print("   渲染异常:", ex)
check("真值对照: 真值文件原样（dict）直接传入不报错", _ok)
check("真值对照: 渲染出状态与条数", "✅ 已报出" in html_t and "共 2 条" in html_t,
      html_t[:0])
check("真值对照: 未检出的点也列出（不隐藏）", "未检出的点" in html_t)

check("真值对照: 空真值不渲染该节", "真值对照" not in ra.render_html(res, None))
check("真值对照: 空列表也不渲染", "真值对照" not in ra.render_html(res, []))

txt_t = ra.render_text(res, truth_dict)
check("真值对照: 文本版同样渲染（共 2 条 / 已报出 1 条）",
      "共 2 条，已报出 1 条" in txt_t, txt_t[-120:])

# ============ 5. 真实报告回归 ============
path = os.path.join(ROOT, "out", "audit_CAD图纸集_T01-T05")
if not os.path.exists(path):
    print("SKIP -- 真实报告（尚未生成）")
else:
    probs = rc.check_delivery(path)
    check("真实报告: 交付物自检通过", probs == [], str(probs[:3]))
    with open(os.path.join(path, "audit.json"), encoding="utf-8") as fh:
        real = json.load(fh)["result"]
    n = sum(len(p["findings"]) for p in real["parts"])
    check("真实报告: 明细条数 > 0（不是空报告）", n > 0, str(n))

print("-" * 44)
print("RCHECK TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                               "" if not _fail else "  失败: %s" % ", ".join(_fail)))
sys.exit(0 if not _fail else 1)
