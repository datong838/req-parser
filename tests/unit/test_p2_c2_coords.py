# -*- coding: utf-8 -*-
"""C2 补源通道的坐标空间（2026-12-11 轮次 16）。

## 真实事故

`reads_raw_p1.json` 里四个引擎的 bbox 空间不一致：

    p2_vector    max_x=833   -> pt
    paddle_l1    max_x=3454  -> px@300
    hunyuan_l2   max_x=3448  -> px@300
    teleocr_l3   max_x=0     -> 零框（无位置）

而 `crosscheck._cluster` 把它们**放在同一个空间**做 IoU / 中心包含比较 ——
pt 的框和 px 的框相差 4.17 倍，永远碰不到一起，于是 p2_vector 的每条都独立成簇，
全部判 SINGLE（C001）。它本来可以是第二/第三票。

离线模拟（G68 L-2 p1，把 p2_vector ×300/72 后再聚类）：

    cluster 数   160 → 124  (-36)
    单家簇       112 →  70  (-42)
    新增互证     583±0.3 / 482.4±0.3 / 385±0.3 / 289±0.3 / 15.7±0.3 全部三家一致

## 本测试要锁住什么

1. `recover_vector_text` 输出的 bbox **必须**在 page_px@dpi 空间（与 pdf_channel 同口径）
2. 转换比例 = dpi/72（300 → 4.1667）
3. 零框（`has_pos=False` 那种）不参与转换，保持 `[0,0,0,0]`
4. **竖排判定仍用原始 pt 框**（宽高比与单位无关，转换前后一致，但不能先转再判错了阈值）
"""

import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import p2_hardspots as P  # noqa: E402

PDF = (r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸/3 G68"
       r"/DP36111A00935-0101A外管组-L-2.pdf")

results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def approx(name, got, want, tol=0.5):
    ok = abs(got - want) <= tol
    results.append((name, ok, "" if ok else "got=%r want=%r(±%r)" % (got, want, tol)))


class FakeEngine:
    """只回固定文本，不碰 GPU。用于验证坐标空间，不验证识别质量。"""

    def recognize(self, img):
        return "TEST"


print("[1] 纯函数：pt → px 换算")
z = P.CFG["C2_DPI"] / 72.0
check("[1] dpi=300 时比例 4.1667", round(z, 4), 4.1667)
# 断言求值路径不许崩（轮次 9/13 两次教训）：函数不存在要报 FAIL，不是抛 AttributeError
_f = getattr(P, "bbox_pt_to_px", None)
check("[1] 存在 bbox_pt_to_px()", callable(_f), True)
if callable(_f):
    approx("[1] [100,100,200,150] -> x0=416.7", _f([100, 100, 200, 150])[0], 100 * z)
    approx("[1] 同框 -> x1=833.3", _f([100, 100, 200, 150])[2], 200 * z)
    approx("[1] 同框 -> y1=625.0", _f([100, 100, 200, 150])[3], 150 * z)

print("[2] 零框不转换（无位置锚的 token 保持 0）")
if callable(_f):
    check("[2] [0,0,0,0] 原样", _f([0, 0, 0, 0]), [0.0, 0.0, 0.0, 0.0])
    check("[2] 空列表不炸", _f([]), [])

print("[3] 宽高比不变（转换不能改形态）")
if callable(_f):
    b = _f([10, 20, 60, 25])
    approx("[3] 宽/高 = 50/5", (b[2] - b[0]) / (b[3] - b[1]), 10.0)

print("[4] recover_vector_text 的输出在 px 空间")
if not os.path.isfile(PDF):
    print("  SKIP: 样本 PDF 不存在")
else:
    # 显式给 boxes（pt），避免依赖聚类结果
    box_pt = [100.0, 100.0, 300.0, 150.0]   # x1=300pt -> 1250px > 842pt 页宽
    toks, info = P.recover_vector_text(PDF, 1, FakeEngine(), boxes=[box_pt])
    check("[4] 读出一条", len(toks), 1)
    if toks:
        bb = toks[0]["bbox"]
        approx("[4] x0 已转 px", bb[0], 100 * z)
        approx("[4] x1 已转 px", bb[2], 300 * z)
        check("[4] 超出 pt 页宽(842) 说明已换空间", bb[2] > 842, True)
        check("[4] 原始 pt 框另存，便于溯源", toks[0].get("bbox_pt"), box_pt)

print("[5] 竖排判定仍在 pt 空间上判（宽高比与单位无关，但要确认没被改坏）")
tall_pt = [300.0, 100.0, 310.0, 300.0]      # 10 x 200 pt，高窄 → 竖排
toks2, _ = P.recover_vector_text(PDF, 1, FakeEngine(), boxes=[tall_pt])
if toks2:
    check("[5] 竖排框标记为 p2_vertical", toks2[0].get("p2_vertical"), True)
wide_pt = [100.0, 100.0, 300.0, 110.0]      # 200 x 10 pt，扁平 → 非竖排
toks3, _ = P.recover_vector_text(PDF, 1, FakeEngine(), boxes=[wide_pt])
if toks3:
    check("[5] 扁平框不标竖排", toks3[0].get("p2_vertical"), False)

print("[6] 真实数据一致性：转换后 p2_vector 与 OCR 引擎同量级")
if os.path.isfile(PDF):
    boxes = P.cluster_paths_to_boxes(PDF, 1)
    if boxes:
        toks4, _ = P.recover_vector_text(PDF, 1, FakeEngine(), boxes=boxes)
        if toks4:
            mx = max(t["bbox"][2] for t in toks4)
            check("[6] 转换后 max_x 与 px@300 同量级(>900)", mx > 900, True)

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("  FAIL %s  %s" % (name, detail))
print("\nP2_C2_COORDS TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                        "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
