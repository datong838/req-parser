# -*- coding: utf-8 -*-
"""公差带大小写一致性（src/tolerance_probe.py）单元测试。

实测依据（2026-11-26，9 图框普查）：
- T03（框架4）：H7 ×3 + h7 ×1 → 报 1 条（真值 T03-3「Ø55 孔不应为 h7」）
- T01 错误版：H10 + h7 = 1:1 → **不报**（一个孔一个轴，合法组合）
- T02：只有 f7；T04：只有 js6 → 不报（单侧小写属轴类配合）
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import tolerance_probe as tp  # noqa: E402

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


# ============ 1. 解析 ============
check("解析: φ55 h7 → (55.0, h7)", tp.parse_diameter("φ55 h7") == (55.0, "h7"))
check("解析: 大写 H7 保留原样", tp.parse_diameter("φ35 H7") == (35.0, "H7"))
check("解析: 无公差带 φ55 → (55.0, '')", tp.parse_diameter("φ55") == (55.0, ""))
check("解析: Φ70 全角/大写兼容", tp.parse_diameter("Φ70") == (70.0, ""))
check("解析: js6 两位数等级", tp.parse_diameter("φ60 js6") == (60.0, "js6"))
check("解析: 直接给偏差值 → 不参与", tp.parse_diameter("φ142+0.028/ +0.003") is None)
check("解析: ±0.1 形式 → 不参与", tp.parse_diameter("φ65±0.1") is None)
check("解析: 螺纹 4*M6 EQS → 不是φ尺寸", tp.parse_diameter("4*M6 EQS") is None)
check("解析: 空串 → None", tp.parse_diameter("") is None)
check("解析: 普通长度 30 → None", tp.parse_diameter("30") is None)

# ============ 2. 收集（只留带公差带的直径） ============
dims = [("φ70", (0, 0)), ("φ55 h7", (1, 1)), ("φ35 H7", (2, 2)),
        ("30", (3, 3)), ("φ10 H7", (4, 4))]
bands = tp.collect(dims)
check("收集: 5 条里只留 3 条带公差带", len(bands) == 3, str([b["band"] for b in bands]))
check("收集: 大小写标注正确",
      [b["case"] for b in bands] == ["lower", "upper", "upper"],
      str([b["case"] for b in bands]))
check("收集: 保留原文与位置", bands[0]["text"] == "φ55 h7" and bands[0]["pos"] == (1, 1))

# ============ 3. 一致性判定（拦截侧） ============
fs = tp.check_case_consistency(tp.collect(
    [("φ55 h7", (0, 0)), ("φ35 H7", (1, 1)), ("φ10 H7", (2, 2)), ("φ16 H7", (3, 3))]))
check("一致性: H7×3 + h7×1 → 报 1 条", len(fs) == 1, str(fs))
check("一致性: 指向 φ55 h7", fs and "φ55 h7" in fs[0]["text"], str(fs[:1]))
check("一致性: 结论为'需确认'级", fs and fs[0]["level"] == "medium")
check("一致性: 文案说明孔大写/轴小写",
      fs and "大写" in fs[0]["text"] and "GB/T 1800.1" in fs[0]["text"])

tie = tp.check_case_consistency(tp.collect([("φ48 H10", (0, 0)), ("φ42 h7", (1, 1))]))
check("一致性: 1:1 平局 → 不报（孔+轴属正常）", tie == [], str(tie))

only_lower = tp.check_case_consistency(tp.collect([("φ62 f7", (0, 0))]))
check("一致性: 只有小写 → 不报（可能是轴）", only_lower == [])

only_upper = tp.check_case_consistency(tp.collect([("φ42 H7", (0, 0)), ("φ48 H10", (1, 1))]))
check("一致性: 只有大写 → 不报", only_upper == [])

rev = tp.check_case_consistency(tp.collect(
    [("φ10 h7", (0, 0)), ("φ20 h6", (1, 1)), ("φ30 h8", (2, 2)), ("φ40 H7", (3, 3))]))
check("一致性: 反向（大写为少数派）也报", len(rev) == 1 and "φ40 H7" in rev[0]["text"],
      str([f["text"] for f in rev]))

check("一致性: 空输入 → 无发现", tp.check_case_consistency([]) == [])

# 顺序无关
import random  # noqa: E402
mix = [("φ55 h7", (0, 0)), ("φ35 H7", (1, 1)), ("φ10 H7", (2, 2)), ("φ16 H7", (3, 3))]
mix2 = mix[:]
random.Random(5).shuffle(mix2)
check("一致性: 输入顺序不影响结论",
      [f["text"] for f in tp.check_case_consistency(tp.collect(mix2))]
      == [f["text"] for f in fs])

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
    skip("真实图纸回归（T03 φ55 h7）", "样本文件不存在")
else:
    import ezdxf  # noqa: E402
    import dxf_diff as xd  # noqa: E402
    import dim_text  # noqa: E402

    doc = ezdxf.readfile(path)
    frames = xd.split_by_frames(doc.modelspace())
    hits = {}
    for i, f in enumerate(frames, 1):
        ds = []
        for e in f["entities"]:
            if e.dxftype() != "DIMENSION":
                continue
            t = dim_text.plain(e.dxf.get("text"), e.get_measurement())
            if t:
                ds.append((t, (e.dxf.defpoint.x, e.dxf.defpoint.y)))
        hits[i] = tp.check_case_consistency(tp.collect(ds))

    check("真实: 只有框架4（T03）报出", [i for i, v in hits.items() if v] == [4],
          str({i: len(v) for i, v in hits.items() if v}))
    check("真实: 报的是 φ55 h7（真值 T03-3）",
          hits[4] and "φ55 h7" in hits[4][0]["text"], str(hits[4][:1]))
    check("真实: T01 错误版 H10+h7 为 1:1 → 不误报", hits[5] == [], str(hits[5]))

print("-" * 44)
print("TOL TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                            "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
