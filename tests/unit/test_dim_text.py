# -*- coding: utf-8 -*-
"""尺寸标注文字解析（src/dim_text.py）单元测试。

实测依据（2026-11-26，T05 轴承盖两版）：
    框架8: dimtype=0 meas=80.0 text='{%%c<>}'      ← %%c = 直径符号 φ
    框架9: dimtype=0 meas=80.0 text='{<>}'         ← 缺 φ
两版其余 10 个 DIMENSION 完全一致 → 这就是 T05-1「缺失直径符号Ø」。

DIMENSION 的 text 是 MTEXT 格式串，含大量格式码：
    '{\\A1;{%%c<>}{}{\\H0.71x;\\C2;\\S+0.028^ +0.003;}}'
直接比较会因格式差异误报，必须先清洗成"人看的样子"再比。

清洗约定：
    %%c / %%C          → φ
    <>                 → 实际测量值
    \\Xxx...;  格式码   → 去掉
    \\S上^ 下;          → "上/下"（上下偏差）
    { }                → 去掉
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import dim_text as dt  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


# ============ 1. 直径符号控制码 ============
check("直径码: %%c → φ", dt.plain("{%%c<>}", 80.0) == "φ80", dt.plain("{%%c<>}", 80.0))
check("直径码: %%C 也识别", dt.plain("{%%C<>}", 80.0) == "φ80", dt.plain("{%%C<>}", 80.0))
check("无 %%c 时只剩数值", dt.plain("{<>}", 80.0) == "80", dt.plain("{<>}", 80.0))

# ============ 2. 无 text override → 用测量值 ============
check("无 override: 返回测量值", dt.plain(None, 20.0) == "20", dt.plain(None, 20.0))
check("无 override: 小数保留", dt.plain(None, 12.5) == "12.5", dt.plain(None, 12.5))
check("无 override: 无测量值 → 空", dt.plain(None, None) == "", dt.plain(None, None))

# ============ 3. 格式码剥离 ============
raw = r"{\A1;{%%c<>}{}{\H0.71x;\C2;\S+0.028^ +0.003;}}"
p = dt.plain(raw, 142.0)
check("格式码: 剥离 \\A1; \\H..; \\C2;", "\\" not in p and "A1" not in p, repr(p))
check("格式码: 直径符号保留", p.startswith("φ142"), repr(p))
check("格式码: 上下偏差用 / 分隔", "+0.028" in p and "+0.003" in p and "/" in p, repr(p))

# 与无格式码版本清洗后一致（视觉相同的两种写法不应误报）
a = dt.plain(r"{\A1;{%%c<>}}", 80.0)
b = dt.plain(r"{%%c<>}", 80.0)
check("格式码: 两种写法清洗后一致", a == b, "%r vs %r" % (a, b))

# ============ 4. 关键判定：缺直径符号 ============
check("缺符号: 80 与 φ80 不同（T05-1 场景）",
      dt.plain("{<>}", 80.0) != dt.plain("{%%c<>}", 80.0),
      "%r vs %r" % (dt.plain("{<>}", 80.0), dt.plain("{%%c<>}", 80.0)))

# ============ 5. has_diameter 判据 ============
check("判据: φ80 是直径标注", dt.has_diameter("φ80"))
check("判据: 80 不是直径标注", not dt.has_diameter("80"))
check("判据: 80±0.1 不是直径", not dt.has_diameter("80±0.1"))
check("判据: %%c 原文也认", dt.has_diameter("%%c80"))

# ============ 6. 公差解析 ============
d = dt.parse_tolerance("φ142+0.028/+0.003")
check("公差: 对称公差识别", dt.parse_tolerance("φ48±0.1")["mode"] == "sym",
      str(dt.parse_tolerance("φ48±0.1")))
check("公差: 单侧公差 lower 为 None（不猜）",
      dt.parse_tolerance("φ80+0.1")["mode"] == "one"
      and dt.parse_tolerance("φ80+0.1")["lower"] is None,
      str(dt.parse_tolerance("φ80+0.1")))
check("公差: 上下偏差都识别",
      dt.parse_tolerance("φ142+0.028/+0.003")["upper"] is not None, str(d))

# ============ 7. 空/异常输入不崩 ============
check("空: 空串", dt.plain("", 10.0) == "10", repr(dt.plain("", 10.0)))
check("空: None text 且 None meas", dt.plain(None, None) == "")
check("异常: 只有格式码", isinstance(dt.plain(r"{\A1;\H0.7x;}", 5.0), str),
      repr(dt.plain(r"{\A1;\H0.7x;}", 5.0)))

# ============ 7b. 标注值 vs 实测值不符（T01-2/T04-1 真实场景）============
# 普查全库 137 个 DIMENSION（62 个带 override），只有 2 处 override 数值与
# measurement 不符：框架5 meas=330 标注 90°、框架6 meas=300 标注 90°。
# 零误报 → 这是单版可用的确定性判据。
c = dt.check_override(330.0, "{90%%d}")
check("标注不一致: 330 标成 90° → 报", c is not None, str(c))
check("标注不一致: 给出实测/标注/差异",
      c and c["measured"] == 330.0 and c["labeled"] == 90.0, str(c))
check("标注不一致: reason 点明不符",
      c and "不符" in c["reason"], c["reason"] if c else "")

check("标注不一致: 300 标成 90° → 报", dt.check_override(300.0, "{90%%d}") is not None)

# 含 <> 的 override 是"格式修饰"，不是篡改 → 不报
check("标注一致: {%%c<>} 是格式修饰 → 不报",
      dt.check_override(80.0, "{%%c<>}") is None)
check("标注一致: {<>} → 不报", dt.check_override(80.0, "{<>}") is None)
check("标注一致: 复杂格式串含 <> → 不报",
      dt.check_override(142.0,
          r"{\A1;{%%c<>}{}{\H0.71x;\C2;\S+0.028^ +0.003;}}") is None)
# 无 override → 用测量值，正常
check("标注一致: text=None → 不报", dt.check_override(80.0, None) is None)
# 数值一致（只是换了写法）→ 不报
check("标注一致: 标注 80 与实测 80 → 不报", dt.check_override(80.0, "{80}") is None)
# 1% 容差内（取整误差）→ 不报
check("标注一致: 80 标成 80.5（0.6%）→ 不报", dt.check_override(80.0, "{80.5}") is None)
# 超出容差 → 报
check("标注不一致: 48 标成 46（4%）→ 报", dt.check_override(48.0, "{46}") is not None)
# 无数值 / 无测量值 → 不报（不猜）
check("标注一致: 文字无数字 → 不报", dt.check_override(50.0, "{A-A}") is None)
check("标注一致: 无测量值 → 不报", dt.check_override(None, "{90}") is None)

# parse_override_value 基础
check("override 取值: {90%%d} → 90", dt.parse_override_value("{90%%d}") == 90.0,
      str(dt.parse_override_value("{90%%d}")))
check("override 取值: 含 <> → None（不当作硬编码）",
      dt.parse_override_value("{%%c<>}") is None)
check("override 取值: 空 → None", dt.parse_override_value(None) is None)

# ============ 8. 确定性 ============
check("确定性: 三次一致",
      len({dt.plain(raw, 142.0) for _ in range(3)}) == 1)

print("-" * 56)

# ============ N-值 语义（2026-11-26 留出集逼出来的误报） ============
# `4-8-0.1` = 4 处 8mm（负偏差 0.1），不是"标注 4、实际 8"。
# 旧逻辑取第一个数字 4 → 与实测 8 比 → 报"相差 50%"，直接摧毁报告可信度。
_NV = [("4-8-0.1", 8.0), ("4-5-0.1", 5.0), ("2-6±0.1", 6.0),
       ("5-8.2±0.15", 8.2), ("9-5", 5.0), ("6-7", 7.0)]
for _t, _exp in _NV:
    _got = dt.parse_override_value(_t)
    check("N-值: %r → %s（数量不是尺寸）" % (_t, _exp), _got == _exp, str(_got))

# 不能误伤：普通值、直径、纯负偏差、无数字
_KEEP = [("90", 90.0), ("φ42 H7", 42.0), ("-0.1", -0.1), ("78.0151", 78.0151),
         ("A-A", None)]
for _t, _exp in _KEEP:
    _got = dt.parse_override_value(_t)
    check("N-值不误伤: %r → %s" % (_t, _exp), _got == _exp, str(_got))

check("含<>的格式串仍不判（引用测量值，不是硬编码）",
      dt.parse_override_value("2-<>±0.1") is None)

print("DIM_TEXT TEST %d/%d" % (_n[0] - len(_fail), _n[0]))
if _fail:
    print("FAILED:", _fail)
    sys.exit(1)
