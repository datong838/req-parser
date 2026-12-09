# -*- coding: utf-8 -*-
"""扰动测试（去拟合的核心）：**逻辑不依赖这批样本的样子**。

背景（用户 2026-11-26）：正误图是磨刀石，不是靶子。若阈值/识别规则只对这套图成立，
换比例、换图层名、换模板就会失效——本测试就是把这三件事各扰动一次。

覆盖四类扰动：
1. 单位（$INSUNITS）：非毫米必须 fail-closed（否则阈值差 25.4 倍还"看起来能跑"）
2. 图比例：符号/箭头尺寸放大 2 倍 → 判据不变（容差按文本高度/箭头尺寸折算）
3. 图层名：把非图框层全部改名 → 结论结构不变
4. 企业模板：图框层名/块名关键字改配置 → 仍能找到 9 个图框；配置指错则 0 个（证明确实走配置）
"""
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import ezdxf  # noqa: E402

import constants as C  # noqa: E402
import guards  # noqa: E402
import settings  # noqa: E402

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


# ============ 1. 单位守卫 ============
doc = ezdxf.new("R2010")
doc.header["$INSUNITS"] = 4
check("单位: 毫米 → 通过", guards.check_units(doc)[0] is True)

doc2 = ezdxf.new("R2010")
doc2.header["$INSUNITS"] = 0
ok2, msg2 = guards.check_units(doc2)
check("单位: 未声明 → 通过但给出提示", ok2 is True and "未声明" in msg2, msg2)

doc3 = ezdxf.new("R2010")
doc3.header["$INSUNITS"] = 1
ok3, msg3 = guards.check_units(doc3)
check("单位: 英寸 → 拒绝（fail-closed）", ok3 is False and "英寸" in msg3, msg3)
check("单位: 拒绝信息里说明会失配", "失配" in msg3, msg3)

# ============ 2. 比例扰动（符号/箭头容差随尺寸折算） ============
import symbol_probe as sp  # noqa: E402
import section_probe as sec  # noqa: E402

CANON = [(-9.9, -1.5), (-7.0, -6.5), (-0.6, 4.5)]


def sym(h, anchor, handle, flip=False, text="Ra 3.2"):
    """按文本高度 h 生成符号记录：几何坐标按 h/3.5 等比缩放。"""
    k = h / 3.5
    pts = [(u * k, v * k) for u, v in (sp.rotate180(CANON) if flip else CANON)]
    pts = [(anchor[0] + u, anchor[1] + v) for u, v in pts]
    pts.append((pts[-1][0] + 9.8 * k, pts[-1][1]))   # 延伸线尾段
    return {"handle": handle, "layer": "S", "kind": "roughness", "value": "3.2",
            "text": text, "anchor": anchor, "rot": 0.0, "height": h,
            "center": anchor, "polys": [pts], "n_hatch": 0}


for h in (3.5, 7.0, 1.75):
    group = [sym(h, (100 + i * 60, 50), "G%d" % i, text="Ra 3.2") for i in range(4)]
    group.append(sym(h, (400, 50), "BAD", flip=True, text="Ra 6.3"))
    r = sp.check_consistency(group)
    check("比例 %.2f: 仍然只报 1 处翻转" % h,
          r["judged"] and len(r["findings"]) == 1
          and r["findings"][0]["variant"] == "rot180", str(r["findings"]))

# 双版配对：把符号间距按比例放大，仍应配上（绝对 20mm 阈值会在这里失效）
for h in (3.5, 7.0):
    k = h / 3.5
    A = [sym(h, (100, 50), "A1")]
    B = [sym(h, (100 + 6 * k, 50), "B1", flip=True)]
    d = sp.diff_symbols(A, B, (0, 0), (0, 0))
    check("比例 %.2f: 偏移 %.1fmm 仍能配对并报朝向" % (h, 6 * k),
          d["pairs"] == 1 and len(d["findings"]) == 1, str(d))

# 箭头组：尺寸放大 2 倍，配套图元距离也放大 2 倍 → 仍归为一组
doc4 = ezdxf.new("R2010")
msp4 = doc4.modelspace()
for i, scale in enumerate((1.0, 2.0)):
    y0 = i * 200.0            # 两组要拉开距离：夹具也得符合"两个独立构件"的现实
    msp4.add_solid([(10 * scale, y0), (5 * scale, y0 + 0.85 * scale),
                    (5 * scale, y0 - 0.85 * scale), (10 * scale, y0)])
    msp4.add_line((5 * scale, y0), (18 * scale, y0))   # 距箭头中心 ~9*scale mm
groups = sec.find_arrow_groups(msp4, (0, 0))
check("比例: 两倍尺寸的箭头也被识别为 2 组（容差按箭头尺寸折算）",
      len(groups) == 2, str(len(groups)))
check("比例: 每组吸入了配套线", all(len(g["members"]) == 2 for g in groups),
      str([len(g["members"]) for g in groups]))



# ============ 3. 阈值来源齐备 ============
srcs = C.sources()
vals = settings.thresholds()["values"]
check("配置: 阈值表非空", len(vals) >= 30, str(len(vals)))
missing = [k for k in vals if k not in srcs]
check("配置: 每个阈值都标了来源", not missing, str(missing[:5]))
bad_src = [k for k, v in srcs.items()
           if not str(v).startswith(("gb", "geom", "measured", "assumed", "project"))]
check("配置: 来源前缀合法（gb/geom/measured/assumed/project）", not bad_src, str(bad_src[:5]))

# ============ 4. 模板可配（真实图纸） ============
def _real_dxf():
    root = settings.get("samples_root")
    if not root:
        return None
    p = os.path.join(root, "工程图审核", "CAD图纸集_T01-T05.dxf")
    return p if os.path.exists(p) else None


path = _real_dxf()
if path is None:
    skip("真实图纸扰动（图层改名/模板）", "样本文件不存在")
else:
    from frames import split_by_frames  # noqa: E402
    import run_audit as ra  # noqa: E402

    doc_r = ezdxf.readfile(path)
    msp_r = doc_r.modelspace()

    tpl = settings.template()
    frame_layer = tpl["frame"]["layer"]
    n_default = len(split_by_frames(msp_r))
    check("模板: 默认配置切出 9 个图框", n_default == 9, str(n_default))

    # 用自定义模板（块名关键字换成实际块名前缀）仍能切出 9 个
    custom = {"layer": frame_layer, "block_keywords": ["zwmframe"],
              "exclude_keywords": ["标题栏", "图样代号", "附加栏"],
              "paper": tpl["frame"]["paper"], "default_paper": "A3"}
    check("模板: 换块名关键字（ZwmFrameMain…）仍切出 9 个",
          len(split_by_frames(msp_r, template=custom)) == 9)

    # 2026-11-26 策略 B 上线后行为变化：
    #   只配错 layer → 走锚点兜底仍能找到图框（更鲁棒，不是 bug）
    #   两条策略的关键字都配错 → 必须 0（证明确实读配置，没有写死）
    wrong = dict(custom, layer="不存在的层")
    _fallback = split_by_frames(msp_r, template=wrong)
    check("模板: 只配错 layer → 锚点兜底仍能找到图框（策略 B 生效）",
          len(_fallback) >= 1, "找到 %d 个" % len(_fallback))

    both_wrong = dict(custom, layer="不存在的层",
                      anchor_layer_keywords=["也不存在的关键字"])
    check("模板: 两条策略关键字都配错 → 0 个图框（不是悄悄写死）",
          len(split_by_frames(msp_r, template=both_wrong)) == 0)

    # 图层改名扰动：除图框层外全部加后缀，结论结构应完全不变
    rename = {}
    for lay in doc_r.layers:
        nm = lay.dxf.name
        if nm in (frame_layer, "0", "Defpoints"):
            continue
        rename[nm] = nm + "_X"

    def _rename(entities):
        for e in entities:
            try:
                lay = e.dxf.get("layer", None)
                if lay in rename:
                    e.dxf.layer = rename[lay]
            except Exception:
                pass

    _rename(msp_r)
    for blk in doc_r.blocks:
        try:
            _rename(blk)
        except Exception:
            pass
    tmp = os.path.join(tempfile.mkdtemp(prefix="pert_"), "renamed.dxf")
    doc_r.saveas(tmp)

    base = ra._collect(path)
    pert = ra._collect(tmp)

    def _sig(res):
        return sorted((f.get("level"), f.get("check"), f.get("frame"))
                      for p in res["parts"] for f in p["findings"])

    check("图层改名: 零件数不变", base["n_parts"] == pert["n_parts"],
          "%s vs %s" % (base["n_parts"], pert["n_parts"]))
    check("图层改名: 结论结构（等级/检查项/图框）完全一致",
          _sig(base) == _sig(pert),
          "差异 %s" % str([x for x in _sig(pert) if x not in _sig(base)][:3]))

    single = {"标注值 vs 实测值", "剖面线方向一致性", "材料—工艺相容性",
              "剖面图案 × 材料", "公差带大小写一致性", "符号方向自洽"}
    b1 = sorted(f["text"] for p in base["parts"] for f in p["findings"]
                if f["check"] in single)
    p1 = sorted(f["text"] for p in pert["parts"] for f in p["findings"]
                if f["check"] in single)
    check("图层改名: 单版结论逐字一致（不依赖层名）", b1 == p1,
          str([x for x in p1 if x not in b1][:2]))

print("-" * 44)
print("PERT TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                             "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
