# -*- coding: utf-8 -*-
"""交付汇总表的措辞与数字准确性（2026-12-11 轮次 13）。

两个真实事故，都要在这里拦住：
1. **措辞与内容不符**：aux 队列叫「文字待核」，但实测 522 条里有 53 条基准（datum）
   + 12 条序号（seq_mark），它们不是文字。标签写错 = 另一种归因错误（同轮次 5 的 BOM）。
2. **数字与契约不符**：台账报 176/465，契约权威 177/522。汇总表必须与契约自带队列
   `review_queue` / `aux_queue` 完全一致，不许另算。
"""

import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"

results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def _find_run(dem):
    """取该需求第一个含 contract.json 的 run 目录。"""
    d = os.path.join(BASE, dem, "解析")
    if not os.path.isdir(d):
        return None
    for name in sorted(os.listdir(d)):
        p = os.path.join(d, name)
        if os.path.isfile(os.path.join(p, "contract.json")):
            return p
    return None


def _render(run):
    out = os.path.join(tempfile.mkdtemp(), "汇总_test.md")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "report_md.py"),
                        "--run", run, "--out", out],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=ROOT)
    txt = ""
    if os.path.isfile(out):
        with open(out, encoding="utf-8") as f:
            txt = f.read()
    return r.returncode, txt, r.stderr


run = _find_run("3 G68")
if run is None:
    print("SKIP: 找不到 G68 契约（批次目录不存在？）")
    sys.exit(0)

code, txt, err = _render(run)
check("渲染成功 rc=0", code, 0)
check("输出非空", bool(txt.strip()), True)

print("[1] 措辞：指标行不再用「文字待核」，改为「非标注待核」")
# 只查指标行/表头行 —— 说明段里保留「原文字待核对→非标注待核」的历史交代是合理的
_rows = [ln for ln in txt.splitlines() if ln.startswith("|")]
_rows_txt = "\n".join(_rows)
check("[1] 表格里无「文字待核」", "文字待核" in _rows_txt, False)
check("[1] 表格里有「非标注待核」", "非标注待核" in _rows_txt, True)
_heads = "\n".join(ln for ln in txt.splitlines() if ln.startswith("**"))
check("[1] 小节标题无「文字待核」", "文字待核" in _heads, False)

print("[2] 数字与契约自带队列一致（不另算）")
cj = os.path.join(run, "contract.json")
with open(cj, encoding="utf-8") as f:
    d = json.load(f)
n_rev = len(d.get("review_queue") or [])
n_aux = len(d.get("aux_queue") or [])
m1 = re.search(r"\|\s*\*\*标注待人工\*\*\s*\|\s*(\d+)\s*条", txt)
check("[2] 找得到标注待人工行", m1 is not None, True)
if m1:
    check("[2] 标注待人工 == review_queue", int(m1.group(1)), n_rev)
m2 = re.search(r"\|\s*非标注待核（aux）\s*\|\s*(\d+)\s*条", txt)
check("[2] 找得到非标注待核行", m2 is not None, True)
if m2:
    check("[2] 非标注待核 == aux_queue", int(m2.group(1)), n_aux)

print("[3] 非标注待核要说明构成（不能只说「技术要求/表头/噪声」）")
# 断言求值路径不许崩（轮次 9 教训：tolerances 里 None 让断言自己 TypeError）
_m3 = re.search(r"\|\s*非标注待核（aux）\s*\|[^\n]*", txt)
_row3 = _m3.group(0) if _m3 else ""
check("[3] 该行存在（否则后面两条无从谈起）", bool(_row3), True)
# 只有当契约里确实有该类条目时才要求列出（G68 无 seq_mark，不该强求）
_aux_dom = {}
for _x in (d.get("aux_queue") or []):
    _aux_dom[(_x.get("domain") or "")] = _aux_dom.get((_x.get("domain") or ""), 0) + 1
if _aux_dom.get("datum"):
    check("[3] 有 datum 就要说明基准", "基准" in _row3, True)
if _aux_dom.get("seq_mark"):
    check("[3] 有 seq_mark 就要说明序号", "序号" in _row3, True)

print("[4] 契约缺失时非零退出（静默 0 条的防线仍在）")
out2 = os.path.join(tempfile.mkdtemp(), "x.md")
r2 = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "report_md.py"),
                     "--run", os.path.join(tempfile.mkdtemp(), "nope"),
                     "--out", out2],
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", cwd=ROOT)
check("[4] rc=2", r2.returncode, 2)

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("  FAIL %s  %s" % (name, detail))
print("\nREPORT_MD_LABEL TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                       "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
