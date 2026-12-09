# -*- coding: utf-8 -*-
"""CSV 导出（src/export_csv.py）单元测试。

重点不是"能写出文件"，而是：
- Excel 打开不乱码（UTF-8 BOM）
- 结论里含逗号/引号/换行时**读回来一字不差**（手拼字符串必踩）
- 行数 == 报告里的发现数（不丢项）
"""
import csv
import io
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import export_csv as ec  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def make_result(findings, drawing_no="T01", name="矩形花键套"):
    return {"parts": [{"drawing_no": drawing_no, "name": name,
                       "findings": findings}]}


def f(text, level="high", frame=5, chk="标注值 vs 实测值", detail=None):
    return {"check": chk, "level": level, "frame": frame, "text": text,
            "detail": detail}


# ============ 1. 摊平与等级 ============
res = make_result([
    f("标注写 90，实测 330", detail={"measured": 330.0, "labeled": 90.0}),
    f("剖面线出现 2 种方向", level="medium", chk="剖面线方向一致性"),
    f("区域整体位移", level="info"),
    f("两版图层不同", level="diff"),
])
rows = ec.rows(res)
check("摊平: 行数 == 发现数", len(rows) == 4, str(len(rows)))
check("摊平: 列数 == 表头数", all(len(r) == len(ec.HEADERS) for r in rows))
check("等级: 中文映射正确",
      [r[4] for r in rows] == ["确定", "需确认", "提示", "差异"],
      str([r[4] for r in rows]))
check("型号: detail 序列化为 JSON 且键有序",
      rows[0][7].startswith('{"labeled"'), rows[0][7])
check("型号: 无 detail 时留空", rows[1][7] == "", repr(rows[1][7]))
check("型号: 代号与名称带上", rows[0][0] == "T01" and rows[0][1] == "矩形花键套")

# ============ 2. 写盘：BOM 与转义 ============
tmp = tempfile.mkdtemp(prefix="csv_")
p = os.path.join(tmp, "findings.csv")
tricky = '符号 "φ42 <H7>" 与规范不符，含逗号\n以及换行；还有分号'
n = ec.write_csv(make_result([f(tricky)]), p)
check("写盘: 返回写入行数 1", n == 1, str(n))

with open(p, "rb") as fh:
    raw = fh.read()
check("写盘: 有 UTF-8 BOM（Excel 不乱码）", raw.startswith(b"\xef\xbb\xbf"),
      repr(raw[:6]))

with io.open(p, encoding="utf-8-sig", newline="") as fh:
    parsed = list(csv.reader(fh))
check("写盘: 表头正确", parsed[0] == ec.HEADERS, str(parsed[0]))
check("写盘: 含逗号/引号/换行的结论读回来一字不差",
      parsed[1][6] == tricky, repr(parsed[1][6]))
check("写盘: 行数 = 表头 + 数据", len(parsed) == 2, str(len(parsed)))

# ============ 3. 空结果 ============
p2 = os.path.join(tmp, "empty.csv")
n2 = ec.write_csv({"parts": []}, p2)
with io.open(p2, encoding="utf-8-sig", newline="") as fh:
    parsed2 = list(csv.reader(fh))
check("空结果: 0 行数据但表头保留", n2 == 0 and parsed2 == [ec.HEADERS],
      str(parsed2))

# ============ 4. 真实报告一致性 ============
real_dir = os.path.join(ROOT, "out", "audit_CAD图纸集_T01-T05")
if not os.path.exists(real_dir):
    print("SKIP -- 真实报告 CSV（尚未生成）")
else:
    import json
    with io.open(os.path.join(real_dir, "audit.json"), encoding="utf-8") as fh:
        result = json.load(fh)["result"]
    with io.open(os.path.join(real_dir, "findings.csv"),
                 encoding="utf-8-sig", newline="") as fh:
        real_rows = list(csv.reader(fh))[1:]
    n_find = sum(len(x["findings"]) for x in result["parts"])
    check("真实: CSV 行数 == 报告发现数", len(real_rows) == n_find,
          "%d vs %d" % (len(real_rows), n_find))
    check("真实: 每行都有检查项与结论",
          all(r[5] and r[6] for r in real_rows))
    check("真实: 等级列只出现四种中文",
          {r[4] for r in real_rows} <= {"确定", "差异", "需确认", "提示"},
          str({r[4] for r in real_rows}))

print("-" * 44)
print("CSV TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                            "" if not _fail else "  失败: %s" % ", ".join(_fail)))
sys.exit(0 if not _fail else 1)
