# -*- coding: utf-8 -*-
"""符号几何探针（src/symbol_probe.py）单元测试。

两层：
1. **纯逻辑**：形状归一、尾段剔除、变体判定、图内一致性、双版差分。
   拦截侧必须有用例（造一个"朝向翻转"的符号，断言被报出）。
2. **真实数据回归**：读 `CAD图纸集_T01-T05.dxf`，9 个图框 53 个粗糙度符号，
   实测只有 2 处朝向异常（T02 的 Ra 6.3、T04 的 Ra 1.6）——
   真值 T02-4 / T04-4 对应的就是这两处，其余图框必须零误报。
   样本不存在时**显式跳过并在输出里写明**，不当作通过（自检清单盲区 5）。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import constants as C  # noqa: E402
import symbol_probe as sp  # noqa: E402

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


# ---------------- 构造合成记录 ----------------

# 实测的"正确"粗糙度符号在文本局部系下的三点本体（延伸线尾段已剔除）
CANON = [(-9.9, -1.5), (-7.0, -6.5), (-0.6, 4.5)]


def rec(local_pts, rot=0.0, anchor=(100.0, 50.0), text="Ra 3.2", kind="roughness",
        handle="A1", n_hatch=0, extra_polys=()):
    """按"局部坐标 + 放置角"生成一条符号记录（世界坐标由正变换得到）。"""
    import math
    a = math.radians(rot)
    pts = []
    for u, v in local_pts:
        x = u * math.cos(a) - v * math.sin(a) + anchor[0]
        y = u * math.sin(a) + v * math.cos(a) + anchor[1]
        pts.append((x, y))
    # 补一个延伸线尾段（与文本基线平行），用于测试"尾段应被剔除"
    if kind == "roughness":
        tail_v = local_pts[-1][1]
        pts = pts + [(pts[-1][0] + 9.8 * math.cos(a), pts[-1][1] + 9.8 * math.sin(a))]
        assert abs(tail_v - local_pts[-1][1]) < 1e-9
    value = "3.2"
    return {"handle": handle, "layer": "8符号标注层", "kind": kind, "value": value,
            "text": text, "anchor": anchor, "rot": rot, "height": 3.5,
            "center": anchor, "polys": [pts], "n_hatch": n_hatch}


def flip180(local_pts):
    return [(-u, -v) for u, v in local_pts]


# ============ 1. 文本族识别（不能把剖切符号/莫氏锥度误认） ============
check("族: 'Ra 3.2' → roughness/3.2", sp.classify_text("Ra 3.2") == ("roughness", "3.2"))
check("族: 'Rz 6.3' → roughness/6.3", sp.classify_text("Rz 6.3") == ("roughness", "6.3"))
check("族: '1:10' → taper/1:10", sp.classify_text("1:10") == ("taper", "1:10"))
check("族: 'A-A' 不是符号（返回 None）", sp.classify_text("A-A") == (None, None))
check("族: '莫氏锥度5#（1:19.002）' 不误认",
      sp.classify_text("莫氏锥度5#（1:19.002）") == (None, None))
check("族: 空串 → None", sp.classify_text("") == (None, None))

# ============ 2. 局部坐标归一：旋转不变 ============
r0 = rec(CANON, rot=0)
r90 = rec(CANON, rot=90)
s0, s90 = sp.local_shape(r0, r0["polys"][0]), sp.local_shape(r90, r90["polys"][0])
check("归一: 横排/竖排得到同一局部形状",
      sp.shape_dist(s0[:4], s90[:4]) < 0.05,
      "%s vs %s" % (s0[:4], s90[:4]))
check("归一: 锚点即原点（首点 u<0）", s0[0][0] < 0)

# ============ 3. 尾段剔除（Ra 12.5 假阳性的根因） ============
long_tail = rec(CANON, rot=0, text="Ra 12.5")
long_tail["polys"][0][-1] = (long_tail["anchor"][0] + 10.4, long_tail["anchor"][1] + 4.5)
check("尾段: 长数值的延伸线被剔除（长度差异不影响方向判据）",
      len(sp.core_shape(sp.v_shape(long_tail))) == 3)
check("尾段: core_shape 幂等（重复调用不会再少一个点）",
      sp.core_shape(sp.core_shape(sp.v_shape(long_tail))) == sp.core_shape(sp.v_shape(long_tail)))
tri = {"kind": "taper", "anchor": (0, 0), "rot": 0,
       "polys": [[(6.1, 0), (-3.05, 2.45), (-3.05, -2.45), (6.1, 0)]]}
check("尾段: 闭合三角形去掉重复末点后为 3 点",
      len(sp.core_shape(sp.tri_shape(tri))) == 3)

# ============ 4. 变体判定（拦截侧） ============
same, d_same = sp.classify_variant(CANON, CANON)
check("变体: 同形状 → same 且距离 0", same == "same" and d_same < 1e-6, str((same, d_same)))

flipped = flip180(CANON)
var, d = sp.classify_variant(flipped, CANON)
check("变体: 绕锚点旋转 180°（数值与符号颠倒）→ rot180",
      var == "rot180", "%s dist=%.2f" % (var, d))

mirrored = sp.mirror_x(CANON)
var_m, _ = sp.classify_variant(mirrored, CANON)
check("变体: 镜像 → mirror", var_m == "mirror", var_m)

weird = [(0, 20), (18, 20), (9, 30)]
var_w, d_w = sp.classify_variant(weird, CANON)
check("变体: 无关形状 → other", var_w == "other", "%s dist=%.1f" % (var_w, d_w))

# 同一形状但整体平移到数值另一侧（侧别变了）→ 不能被当成 same
shifted = [(u + 25.0, v) for u, v in CANON]
var_s, _ = sp.classify_variant(shifted, CANON)
check("变体: 形状同但跑到数值另一侧 → 不是 same", var_s != "same", var_s)
check("变体: 关闭侧别判据后同一形状视为 same（锥度框内数值无侧别）",
      sp.classify_variant(shifted, CANON, use_side=False)[0] == "same")

# ============ 5. 图内一致性（含"样本不足不判"） ============
good = [rec(CANON, handle="H%d" % i, text="Ra 3.2") for i in range(5)]
bad = rec(flip180(CANON), handle="HBAD", text="Ra 6.3")
r = sp.check_consistency(good + [bad])
check("自洽: 5 同 1 异 → 判 True", r["judged"] is True)
check("自洽: 恰好报出 1 处", len(r["findings"]) == 1, str(r["findings"]))
check("自洽: 报出的是翻转那一个", r["findings"][0]["symbol"] == "Ra 6.3")
check("自洽: 变体判为 rot180", r["findings"][0]["variant"] == "rot180")
check("自洽: 结论等级为'需确认'（依赖图内惯例，不断言错）",
      r["findings"][0]["level"] == "medium")

all_good = sp.check_consistency([rec(CANON, handle="G%d" % i) for i in range(4)])
check("自洽: 全一致 → 0 发现", all_good["judged"] and not all_good["findings"])

few = sp.check_consistency([rec(CANON, handle="F1"), rec(flip180(CANON), handle="F2")])
check("自洽: 样本不足 → 明示不判", few["judged"] is False and bool(few["reason"]))
check("自洽: 不判时不给发现（不把'没判'说成'没问题'）", few["findings"] == [])

empty = sp.check_consistency([])
check("自洽: 空输入 → 不判 + 给原因", empty["judged"] is False and bool(empty["reason"]))

# 顺序无关（确定性）：打乱输入仍选同一个代表形状、报同一条
import random  # noqa: E402
batch = good + [bad]
random.Random(7).shuffle(batch)
r2 = sp.check_consistency(batch)
check("自洽: 输入顺序变化不改变结论",
      [(f["symbol"], f["variant"]) for f in r2["findings"]]
      == [(f["symbol"], f["variant"]) for f in r["findings"]])

# 混合族：锥度只有 1 个时不参与判定，也不误报
mixed = [rec(CANON, handle="M%d" % i) for i in range(3)]
mixed.append({"handle": "T1", "layer": "8符号标注层", "kind": "taper", "value": "1:10",
              "text": "1:10", "anchor": (0, 0), "rot": 0, "height": 3.5,
              "center": (0, 0), "n_hatch": 0,
              "polys": [[(6.1, 0), (-3.05, 2.45), (-3.05, -2.45), (6.1, 0)]]})
rm = sp.check_consistency(mixed)
check("自洽: 锥度样本不足 → 标注'样本不足'且不报",
      not rm["findings"] and "样本不足" in str(rm["by_kind"].get("taper_status", "")))

# 本体不是 4 点折线（如被炸开成多段）→ 不判定，但必须计数（不许静默吞掉）
odd = rec(CANON, handle="ODD")
odd["polys"] = [[(0, 0), (1, 1), (2, 2), (3, 3), (4, 4)]]
r_odd = sp.check_consistency([rec(CANON, handle="X1"), rec(CANON, handle="X2"), odd])
check("自洽: 本体形状不可用的符号被计数上报", r_odd["n_excluded"] == 1, str(r_odd.get("n_excluded")))
check("自洽: 不可用符号不参与判定、也不误报", r_odd["findings"] == [])

# ============ 6. 双版差分 ============
A = [rec(CANON, handle="A1", anchor=(100, 50)),
     rec(CANON, handle="A2", anchor=(200, 50), text="Ra 6.3")]
B = [rec(flip180(CANON), handle="B1", anchor=(100, 50)),
     rec(CANON, handle="B2", anchor=(200, 50), text="Ra 6.3")]
dd = sp.diff_symbols(A, B, (0, 0), (0, 0))
check("差分: 按(族,数值)+位置配对 2 个", dd["pairs"] == 2, str(dd["pairs"]))
check("差分: 报出朝向翻转 1 条", len(dd["findings"]) == 1, str(dd["findings"]))
check("差分: 未变的那个不报", "Ra 6.3" not in dd["findings"][0]["symbol"])

# 纯位移（朝向/构成都没变）不应单独报：区域位移由 dxf_diff 聚合，避免重复噪声
B_moved = [rec(CANON, handle="B1", anchor=(115, 50)),
           rec(CANON, handle="B2", anchor=(200, 50), text="Ra 6.3")]
dm = sp.diff_symbols(A, B_moved, (0, 0), (0, 0))
check("差分: 纯位移不单独报（避免与区域位移重复）", dm["findings"] == [])

# 增删：位置差超出配对上限 → 各归一边，不丢
B_far = [rec(CANON, handle="B1", anchor=(400, 300))]
dfar = sp.diff_symbols(A, B_far, (0, 0), (0, 0))
check("差分: 配不上的符号分别列为增/删（不静默丢弃）",
      len(dfar["only_a"]) == 2 and len(dfar["only_b"]) == 1
      and len(dfar["findings"]) == 3)

# ============ 6.5 接口：不许有"静默默认"（盲区 18） ============
try:
    sp.extract_symbols([])
    _miss = False
except TypeError:
    _miss = True
check("接口: 漏传 doc 直接报错（不留静默默认）", _miss)
check("接口: 空实体流 → 空结果，不抛异常", sp.extract_symbols([], None) == ([], {}))

# ============ 7. 真实数据回归 ============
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
    skip("真实图纸回归（9 图框 53 符号）", "样本文件不存在")
else:
    import ezdxf  # noqa: E402
    import dxf_diff as xd  # noqa: E402

    doc = ezdxf.readfile(path)
    frames = xd.split_by_frames(doc.modelspace())
    check("真实: 切出 9 个图框", len(frames) == 9, str(len(frames)))

    all_syms, all_find = [], []
    for idx, f in enumerate(frames, 1):
        syms, _sk = sp.extract_symbols(f["entities"], doc)
        all_syms.append(syms)
        r = sp.check_consistency(syms)
        for fd in r["findings"]:
            all_find.append((idx, fd))

    n_rough = sum(1 for s in all_syms for x in s if x["kind"] == "roughness")
    check("真实: 解出 ≥50 个粗糙度符号（覆盖足够才谈判定）", n_rough >= 50, str(n_rough))
    check("真实: 全图仅 2 处朝向异常", len(all_find) == 2,
          str([(i, f["symbol"]) for i, f in all_find]))
    check("真实: 异常值为 Ra 6.3 与 Ra 1.6（对应真值 T02-4 / T04-4）",
          sorted(f["symbol"] for _i, f in all_find) == ["Ra 1.6", "Ra 6.3"],
          str([f["symbol"] for _i, f in all_find]))
    check("真实: T01/T03/T05 图框零误报",
          not any(i in (1, 4, 5, 8, 9) for i, _f in all_find))

    # 双版差分：T02 的锥度符号方向相反（真值 T02-2）
    d23 = sp.diff_symbols(all_syms[1], all_syms[2], frames[1]["origin"], frames[2]["origin"])
    taper = [f for f in d23["findings"] if f["kind"] == "taper"]
    check("真实: T02 锥度符号朝向报出（真值 T02-2）", len(taper) == 1, str(taper))

print("-" * 44)
print("SYMBOL TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                               "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
