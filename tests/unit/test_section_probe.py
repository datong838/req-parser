# -*- coding: utf-8 -*-
"""剖切符号投影方向（src/section_probe.py）单元测试。

实测依据（2026-11-26）：全库只有 2 个 SOLID，都在 T04 正确版、`8符号标注层`，
每个配 5mm 短线 + 10mm 端线 + 空 MTEXT；待审版一组都没有 → 真值 T04-6。

单版不可判：其余 8 个图框正误版都没有 SOLID（本来就不需要剖切箭头），
所以只做跨版构成差分。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402

import section_probe as sp  # noqa: E402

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


def make_doc():
    doc = ezdxf.new("R2010", setup=True)
    if "8符号标注层" not in doc.layers:
        doc.layers.add("8符号标注层")
    return doc, doc.modelspace()


def add_arrow(msp, cx=125.0, cy=254.0):
    """按实测尺寸造一组箭头：5×1.7 实心三角 + 5mm 短线 + 空 MTEXT。"""
    msp.add_solid([(cx + 3.3, cy), (cx - 1.7, cy + 0.85), (cx - 1.7, cy - 0.85), (cx + 3.3, cy)],
                  dxfattribs={"layer": "8符号标注层"})
    msp.add_line((cx - 1.7, cy), (cx + 3.3, cy), dxfattribs={"layer": "8符号标注层"})
    msp.add_mtext("", dxfattribs={"layer": "8符号标注层", "insert": (cx - 6.7, cy + 6.5)})


# ============ 1. 组识别 ============
doc, msp = make_doc()
add_arrow(msp)
msp.add_line((500, 500), (520, 500))     # 远处的线不该被拉进组
gs = sp.find_arrow_groups(msp, (0, 0))
check("组: 找到 1 组箭头", len(gs) == 1, str(len(gs)))
check("组: 组内 3 个成员（SOLID/LINE/MTEXT）",
      len(gs[0]["members"]) == 3, str([m["type"] for m in gs[0]["members"]]))
check("组: 远处图元不被拉入",
      all(abs(m["pos"][0] - 500) > 10 for m in gs[0]["members"]))

d0, m0 = make_doc()
check("组: 无 SOLID → 0 组", sp.find_arrow_groups(m0, (0, 0)) == [])

# ============ 2. 跨版比较（拦截侧） ============
d1, m_empty = make_doc()
d2, m_arrow = make_doc()
add_arrow(m_arrow)

r = sp.compare(m_empty, m_arrow, (0, 0), (0, 0))
check("比较: 后一版有箭头 → 报 1 条", len(r["findings"]) == 1, str(r["findings"]))
check("比较: 文案指明'前一版缺少'与位置",
      "前一版缺少" in r["findings"][0]["text"]
      and "@(125.8,254.0)" in r["findings"][0]["text"], r["findings"][0]["text"])
check("比较: consumed_b 覆盖组内 3 个图元", len(r["consumed_b"]) == 3,
      str(r["consumed_b"]))
check("比较: consumed_a 为空（A 侧没有可消耗的）", r["consumed_a"] == [])

# 反向
r_rev = sp.compare(m_arrow, m_empty, (0, 0), (0, 0))
check("比较: 反向（前一版有、后一版无）也报", len(r_rev["findings"]) == 1)
check("比较: 反向文案为'后一版缺少'",
      "后一版缺少" in r_rev["findings"][0]["text"], r_rev["findings"][0]["text"])

# 两侧都有 → 不报
d3, m_arrow2 = make_doc()
add_arrow(m_arrow2)
r_same = sp.compare(m_arrow, m_arrow2, (0, 0), (0, 0))
check("比较: 两侧都有箭头 → 0 发现", r_same["findings"] == [], str(r_same["findings"]))
check("比较: 两侧都无 → 0 发现",
      sp.compare(m_empty, make_doc()[1], (0, 0), (0, 0))["findings"] == [])

# 数量不同：A 两组、B 一组
d4, m_two = make_doc()
add_arrow(m_two, 125.0, 254.0)
add_arrow(m_two, 125.0, 163.9)
r_num = sp.compare(m_two, m_arrow, (0, 0), (0, 0))
check("比较: 2 组 vs 1 组 → 报文'2 组、1 组'",
      r_num["findings"] and "2 组" in r_num["findings"][0]["text"]
      and "1 组" in r_num["findings"][0]["text"], str(r_num["findings"]))

# 位置不同 → 配不上，各归一边
d5, m_far = make_doc()
add_arrow(m_far, 400.0, 100.0)
r_far = sp.compare(m_arrow, m_far, (0, 0), (0, 0))
check("比较: 位置相差 >5mm 视为两组（不硬配）",
      r_far["findings"] and "后一版缺少" in r_far["findings"][0]["text"]
      and "前一版缺少" in r_far["findings"][0]["text"], str(r_far["findings"]))

# ============ 3. 确定性 ============
d6, m_order = make_doc()
add_arrow(m_order, 125.0, 254.0)
add_arrow(m_order, 125.0, 163.9)
g1 = sp.find_arrow_groups(m_order, (0, 0))
g2 = sp.find_arrow_groups(list(reversed(list(m_order))), (0, 0))
check("确定性: 组顺序与实体顺序无关",
      [g["center"] for g in g1] == [g["center"] for g in g2],
      "%s vs %s" % ([g["center"] for g in g1], [g["center"] for g in g2]))

# ============ 4. 真实数据回归 ============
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


path = _real_dxf()
if path is None:
    skip("真实图纸回归（T04 剖切箭头）", "样本文件不存在")
else:
    import dxf_diff as xd  # noqa: E402

    doc_r = ezdxf.readfile(path)
    F = xd.split_by_frames(doc_r.modelspace())
    counts = [sp.summarize(f["entities"], f["origin"])["n_arrows"] for f in F]
    check("真实: 全图只有框架7 有箭头（2 组）",
          counts == [0, 0, 0, 0, 0, 0, 2, 0, 0], str(counts))

    r67 = sp.compare(F[5]["entities"], F[6]["entities"], F[5]["origin"], F[6]["origin"])
    check("真实 T04: 报 1 条（前一版缺投影方向，真值 T04-6）", len(r67["findings"]) == 1,
          str(r67["findings"]))
    check("真实 T04: 文案含'2 组'与两处位置",
          "2 组" in r67["findings"][0]["text"]
          and "@(125.8,254.1)" in r67["findings"][0]["text"],
          r67["findings"][0]["text"])
    check("真实 T04: 消耗 10 个组内图元（2 组 × 5）", len(r67["consumed_b"]) == 10,
          str(len(r67["consumed_b"])))

    for pair in ((1, 5), (2, 3), (8, 9)):
        got = sp.compare(F[pair[0] - 1]["entities"], F[pair[1] - 1]["entities"],
                         F[pair[0] - 1]["origin"], F[pair[1] - 1]["origin"])
        check("真实 T%d: 无箭头组 → 不误报" % pair[0], got["findings"] == [],
              str(got["findings"]))

print("-" * 44)
print("SECTION TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                                 "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
