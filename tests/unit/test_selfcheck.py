# -*- coding: utf-8 -*-
"""图内自洽性检查（src/selfcheck.py）单元测试。

实测依据：9 个图框普查中，正确版剖面线角度统一（45/45），
错误版出现多方向（T03 单版 315+45、T01 错误版 45+135）。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402

import selfcheck as sc  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def make_hatch(msp, angle, pattern="ANSI31", layer="剖面线"):
    h = msp.add_hatch(color=2, dxfattribs={"layer": layer})
    h.set_pattern_fill(pattern, scale=1.0, angle=angle)
    h.paths.add_polyline_path([(0, 0), (10, 0), (10, 10), (0, 10)])
    return h


# ============ 1. 角度归一 ============
check("归一: 315 → 135", sc.normalize_angle(315.0) == 135.0, str(sc.normalize_angle(315.0)))
check("归一: -45 → 135", sc.normalize_angle(-45.0) == 135.0, str(sc.normalize_angle(-45.0)))
check("归一: 180 → 0", sc.normalize_angle(180.0) == 0.0, str(sc.normalize_angle(180.0)))
check("归一: 45 → 45", sc.normalize_angle(45.0) == 45.0)
check("归一: None → None", sc.normalize_angle(None) is None)

# ============ 2. 一致 → 不报 ============
doc, msp = ezdxf.new("R2010"), None
msp = doc.modelspace()
make_hatch(msp, 45.0)
make_hatch(msp, 45.0)
r = sc.check_hatch_consistency(list(msp))
check("一致: 两条同 45° → 不报", r is None, str(r))

# 单条 → 不报
doc2 = ezdxf.new("R2010")
m2 = doc2.modelspace()
make_hatch(m2, 45.0)
check("一致: 只有一条 → 不报", sc.check_hatch_consistency(list(m2)) is None)

# 无 HATCH → 不报
doc3 = ezdxf.new("R2010")
m3 = doc3.modelspace()
m3.add_line((0, 0), (10, 10))
check("一致: 无 HATCH → 不报", sc.check_hatch_consistency(list(m3)) is None)

# 容差内（45 vs 45.4）→ 不报
doc4 = ezdxf.new("R2010")
m4 = doc4.modelspace()
make_hatch(m4, 45.0)
make_hatch(m4, 45.4)
check("一致: 容差内抖动 → 不报", sc.check_hatch_consistency(list(m4)) is None,
      str(sc.check_hatch_consistency(list(m4))))

# ============ 3. 不一致 → 报（T03-1 真实场景）============
doc5 = ezdxf.new("R2010")
m5 = doc5.modelspace()
make_hatch(m5, 315.0)      # 归一后 135
make_hatch(m5, 45.0)
r5 = sc.check_hatch_consistency(list(m5))
check("不一致: 两种方向 → 报（T03-1 场景）", r5 is not None, str(r5))
# 注意：ezdxf 的 set_pattern_fill(angle=X) 是**在 ANSI31 基础 45° 上叠加**，
# 所以 fixture 里设 315/45 实际得到 0/90（仍是两种方向，语义不变）。
# 断言只验证"报出两种不同方向 + 归一到 [0,180)"，不硬编码具体角度。
check("不一致: 报出两种归一后角度",
      r5 and len(r5["angles"]) == 2, str(r5["angles"]) if r5 else "")
check("不一致: 角度归一到 [0,180)",
      r5 and all(0 <= a < 180 for a in r5["angles"]), str(r5["angles"]) if r5 else "")
check("不一致: 措辞含'需确认'（不断言错误）",
      r5 and "需确认" in r5["reason"], r5["reason"] if r5 else "")
check("不一致: 计数正确", r5 and r5["n_hatch"] == 2, str(r5["n_hatch"]) if r5 else "")

# 45 / 135（T01 错误版场景）
doc6 = ezdxf.new("R2010")
m6 = doc6.modelspace()
make_hatch(m6, 45.0)
make_hatch(m6, 135.0)
check("不一致: 45° 与 135° → 报（T01-5 场景）",
      sc.check_hatch_consistency(list(m6)) is not None)

# 三条里两条一致一条不同
doc7 = ezdxf.new("R2010")
m7 = doc7.modelspace()
make_hatch(m7, 45.0)
make_hatch(m7, 45.0)
make_hatch(m7, 135.0)
r7 = sc.check_hatch_consistency(list(m7))
check("不一致: 2 同 1 异 → 报", r7 is not None and r7["n_hatch"] == 3, str(r7))

# ============ 4. pattern 不同但角度相同 → 不报（那是材质样式问题，另一规则管）============
doc8 = ezdxf.new("R2010")
m8 = doc8.modelspace()
make_hatch(m8, 45.0, pattern="ANSI31")
make_hatch(m8, 45.0, pattern="ANSI37")
check("边界: pattern 不同但角度相同 → 本规则不报",
      sc.check_hatch_consistency(list(m8)) is None)

# ============ 5. 确定性 ============
check("确定性: 三次一致",
      len({str(sc.check_hatch_consistency(list(m5))) for _ in range(3)}) == 1)

print("-" * 56)
print("SELFCHECK TEST %d/%d" % (_n[0] - len(_fail), _n[0]))
if _fail:
    print("FAILED:", _fail)
    sys.exit(1)
