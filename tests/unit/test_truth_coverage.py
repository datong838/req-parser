# -*- coding: utf-8 -*-
"""真值覆盖闸门（把"验收"从手动脚本变成硬闸门）。

`scripts/check_truth.py` 一直只能手动跑，结果就是"改了代码不知道有没有把已检出的
能力弄丢"。本测试用**真实图纸跑一遍审核**，断言：每条 `detected` 的真值条目，
其证据字符串仍然出现在当前输出里。

- 失败信息直接列出是哪条（图纸/编号/期望串），便于定位；
- 证据只在 PDF 侧的条目**显式跳过**并计数，不当作通过（盲区 5）；
- 样本缺失时打印 SKIP 并说明，不静默通过。

跑一次约 3~5 秒（只做 DXF 侧，不启模型）。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import check_truth as ct  # noqa: E402

_n = [0]
_n_skip = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def skip(name, why):
    _n_skip[0] += 1
    print("SKIP -- %s（%s）" % (name, why))


def _real_dxf():
    try:
        import settings
        root = settings.get("samples_root")
    except Exception:
        root = ""
    if not root:
        return None
    p = os.path.join(root, "工程图审核", "CAD图纸集_T01-T05.dxf")
    return p if os.path.exists(p) else None


# ============ 1. 真值文件自身合格 ============
doc = ct.load_truth()
check("真值: 结构无错", ct.validate_structure(doc) == [], str(ct.validate_structure(doc))[:200])

summ = ct.summarize(doc)
check("真值: 32 条", summ["total"] == 32, str(summ["total"]))
check("真值: 三态之和 == 总数",
      sum(summ["by_status"].values()) == summ["total"], str(summ["by_status"]))
check("真值: 当前检出 23 条（口径变更需同步改此数）",
      summ["by_status"]["detected"] == 23, str(summ["by_status"]))
check("真值: 每条 detected 都有 expect 与 expect_source",
      all(it.get("expect") and it.get("expect_source") in ("dxf", "pdf")
          for it in doc["items"] if it.get("status") == "detected"),
      str([it["no"] for it in doc["items"]
           if it.get("status") == "detected"
           and (not it.get("expect") or it.get("expect_source") not in ("dxf", "pdf"))]))

# ============ 2. 真实输出覆盖（核心） ============
path = _real_dxf()
if path is None:
    skip("真实输出覆盖（DXF 侧 21 条）", "样本文件不存在")
else:
    dxf_text, _pdf_text = ct.collect_output_text(path, with_pdf=False)
    fails, skipped = ct.check_expect(doc, dxf_text, "", with_pdf=False)

    check("覆盖: 所有 DXF 侧证据仍在输出里（防能力退化）", fails == [],
          str([(x["drawing"], x["no"], x["expect"]) for x in fails]))
    check("覆盖: 跳过项只有 PDF 侧条目（2 条），不是静默放过",
          len(skipped) == 2 and all(x["src"] == "pdf" for x in skipped), str(skipped))

    # 分零件口径：任何一处掉下来都能立刻看出是哪张图
    expect_by_drawing = {"T01": 8, "T02": 6, "T03": 2, "T04": 5, "T05": 2}
    for dwg, want in expect_by_drawing.items():
        got = summ["by_drawing"].get(dwg, {}).get("detected", 0)
        check("覆盖: %s 检出 %d 条" % (dwg, want), got == want,
              "实际 %d" % got)

print("-" * 44)
print("TRUTHCOV TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                                  "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
