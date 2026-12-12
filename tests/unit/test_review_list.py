# -*- coding: utf-8 -*-
"""test_review_list.py — 待人工核查清单的排序与建议（纯函数，零 GPU）。

背景（D-21）：链路无人工环节 → 91 条 review_queue 从未被处理，是悬空的待办。
全量报告 2598 条混着已放行，人不知道从哪下手。
本模块把它们整理成「按难度排序 + 每条给建议动作」的清单。

排序原则：**先列容易判的**，让人快速清掉大头。
  C004 两家冲突（都给了值，二选一）< C009 ±/+ < C014 几何 < C001 带符号 < C001 纯数字
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import review_list as R  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def it(tok, rc=None, votes=None, dom="dimension", status="SINGLE", page=1, bbox=None):
    return {"token": tok, "domain": dom, "status": status, "page": page,
            "bbox": bbox or [100, 100, 200, 130],
            "votes": votes or {"hunyuan_l2": tok},
            "l4": {"reason_code": rc}, "review_required": True}


print("[0] 孤儿裁剪图清理（轮次 33）")
import tempfile
_td = tempfile.mkdtemp()
_idir = os.path.join(_td, R.IMG_DIR)
os.makedirs(_idir)
for _f in ("001_0_0.png", "002_29_6_0_1.png", "003_0.png",
           "004_2_6_0_2.png", "notes.txt", "readme.md"):
    open(os.path.join(_idir, _f), "w").close()
# 本次只引用 004 → 前三张应判为孤儿；非 png / 非自己命名格式的一律不动
_st = R.stale_images(_td, ["004_2_6_0_2.png"])
check("[0] 孤儿 = 未引用的自有 png",
      _st == ["001_0_0.png", "002_29_6_0_1.png", "003_0.png"], str(_st))
check("[0] 不碰非 png 文件", not [x for x in _st if not x.endswith(".png")], str(_st))
check("[0] 不碰命名格式不符的文件",
      not [x for x in _st if x in ("notes.txt", "readme.md")], str(_st))
check("[0] 无引用 → 全算孤儿", len(R.stale_images(_td, [])) == 4)
check("[0] 全引用 → 无孤儿",
      R.stale_images(_td, ["001_0_0.png", "002_29_6_0_1.png",
                           "003_0.png", "004_2_6_0_2.png"]) == [])
check("[0] 目录不存在 → 空", R.stale_images(_td + "_nope", ["x.png"]) == [])

print("[1] 难度分级（1=最容易判，5=最难）")
check("[1] C004 两家冲突 = 1", R.difficulty(it("12", "C004_CONTRADICT")), 1)
check("[1] C009 单侧公差 = 2", R.difficulty(it("12 +0.1", "C009_OFFSET_AMBIGUOUS")), 2)
check("[1] C014 几何 = 3", R.difficulty(it("6-Ø7±0.1", "C014_GEOM_AUTHORITY_CONFLICT")), 3)
check("[1] C001 带符号（有 Ø/±/小数）= 4",
      R.difficulty(it("Ø6±0.2", "C001_SINGLE_SOURCE")), 4)
check("[1] C001 纯 1~2 位数字 = 5",
      R.difficulty(it("12", "C001_SINGLE_SOURCE")), 5)
check("[1] C001 双位带小数 = 4",
      R.difficulty(it("15.5", "C001_SINGLE_SOURCE")), 4)
check("[1] C023 碎片 = 5", R.difficulty(it("1+", "C023_OCR_NOISE_FRAGMENT")), 5)
check("[1] 无原因码 = 3（保守）", R.difficulty(it("12", None)), 3)

print("[2] 建议动作（按原因码 + 票数生成一句话）")
_a = R.advice(it("12", "C004_CONTRADICT",
                 {"hunyuan_l2": "12 ±0.1", "paddle_l1": "12 +0.1"}))
check("[2] C004 建议含两家读数", "12 ±0.1" in _a and "12 +0.1" in _a, _a)
check("[2] C004 建议说「二选一」或「看哪个」", ("哪" in _a or "二选一" in _a), _a)

_a = R.advice(it("5±0.15", "C001_SINGLE_SOURCE", {"hunyuan_l2": "5±0.15"}))
check("[2] C001 建议点出唯一来源", "hunyuan_l2" in _a, _a)

_a = R.advice(it("±0.2", "C009_OFFSET_AMBIGUOUS",
                 {"hunyuan_l2": "±0.2", "paddle_l1": "+0.2"}))
check("[2] C009 建议提 ± 与 +", ("±" in _a and "+" in _a), _a)

_a = R.advice(it("12", "C001_SINGLE_SOURCE", {"paddle_l1": "12"}))
check("[2] 纯数字建议提「是否漏了公差/符号」",
      ("公差" in _a or "符号" in _a), _a)

_a = R.advice(it("6-Ø7±0.1", "C014_GEOM_AUTHORITY_CONFLICT",
                 {"hunyuan_l2": "6-Ø7±0.1", "paddle_l1": "6-Ø7±0.1"}))
check("[2] C014 建议提 3D/模型", ("3D" in _a or "模型" in _a), _a)

print("[3] 排序：先易后难，同难度按页/位置")
_items = [it("12", "C001_SINGLE_SOURCE"), it("12", "C004_CONTRADICT"),
          it("±0.2", "C009_OFFSET_AMBIGUOUS"), it("Ø6", "C001_SINGLE_SOURCE")]
_s = R.sort_items(_items)
check("[3] 首条是 C004", (_s[0].get("l4") or {}).get("reason_code"), "C004_CONTRADICT")
check("[3] 末条是纯数字单源", _s[-1].get("token"), "12")
check("[3] 不丢条", len(_s), len(_items))

# 同难度：page 小的在前，再按 y
_items2 = [it("o", "C004_CONTRADICT", page=2, bbox=[0, 100, 10, 120]),
           it("n", "C004_CONTRADICT", page=1, bbox=[0, 300, 10, 320]),
           it("m", "C004_CONTRADICT", page=1, bbox=[0, 100, 10, 120])]
_s2 = R.sort_items(_items2)
check("[3] 同难度按页+位置", [x["token"] for x in _s2], ["m", "n", "o"])

print("[4] 位置换算成 mm（与 report_md 同口径：page_px@300）")
_pos = R.pos_mm([300, 300, 300, 300])
check("[4] 300px = 25.4mm", _pos, "25.4,25.4")
check("[4] 非法 bbox → —", R.pos_mm([0, 0, 0, 0]), "—")



print("[5] 裁剪图（轮次 32）：把每条渲染成小图，人扫一眼就能核")
# 背景：清单原本只有 mm 坐标，人要拿坐标去原图找。91 条逐条找很痛苦。
# 裁剪图用 r27 修好的多页逻辑（按 entry 自己的 page），竖排要转正。
_PDF = None
for _c in ("D:/work/projects/工程实例/测试例子批次2/需求客户图纸/2 M50/36111A00939-0101A.PDF",
           "D:/work/projects/工程实例/测试例子批次2/需求客户图纸/2 M50/36111A00939-0101A.pdf"):
    if os.path.exists(_c):
        _PDF = _c
        break

if not _PDF:
    print("  SKIP [5]（找不到 M50 PDF）")
else:
    import tempfile as _tf
    _td = _tf.mkdtemp()
    # 5.1 正常裁剪：返回 (png路径, 宽, 高, 黑占比)
    _r = R.render_item_png(_PDF, {"bbox": [1083, 1410, 1145, 1440], "page": 1},
                           os.path.join(_td, "a.png"))
    check("[5] 返回 4 元组", len(_r), 4)
    check("[5] 写出了 PNG", os.path.exists(_r[0]), True)
    check("[5] 宽高 > 0", _r[1] > 0 and _r[2] > 0, (1, 2))
    check("[5] 黑占比在 0~1", 0.0 <= _r[3] <= 1.0, _r[3])

    # 5.2 竖排要转正（h >= 2.2*w 时 rotate -90）
    _r2 = R.render_item_png(_PDF, {"bbox": [300, 300, 340, 700], "page": 1},
                            os.path.join(_td, "b.png"))
    check("[5] 竖排转正后宽>高", _r2[1] > _r2[2], (_r2[1], _r2[2]))

    # 5.3 空白处返回黑占比 0（不当异常）
    _r3 = R.render_item_png(_PDF, {"bbox": [1500, 220, 1540, 260], "page": 1},
                            os.path.join(_td, "c.png"))
    check("[5] 空白区黑占比≈0", _r3[3] < 0.005, _r3[3])

    # 5.4 page 越界 → (None, 0, 0, -1) 不抛
    _r4 = R.render_item_png(_PDF, {"bbox": [100, 100, 200, 200], "page": 99},
                            os.path.join(_td, "d.png"))
    check("[5] page 越界返回 None", _r4[0] is None)
    check("[5] page 越界黑占比 -1", _r4[3], -1)

    # 5.5 文件名必须 ASCII 安全（token 含 ± / Ø / 中文时不能炸）
    _safe = R.safe_name("78.5±0.1", 1)
    check("[5] 文件名无 ±/Ø/中文", all(ord(c) < 128 for c in _safe), _safe)
    check("[5] 文件名带序号", _safe.startswith("001"), _safe)

    # 5.6 清单引用图（相对路径，Markdown 语法）
    _md2, _ = R.build_md([{"token": "x", "domain": "dimension", "page": 1,
                           "bbox": [100, 100, 200, 130], "votes": {"h": "x"},
                           "l4": {"reason_code": "C001_SINGLE_SOURCE"},
                           "review_required": True, "_img": "imgs/001_x.png"}],
                         title="t", with_images=True)
    check("[5] 清单含图片引用", "![](imgs/001_x.png)" in _md2, _md2[-200:])
    _md3, _ = R.build_md([{"token": "x", "domain": "dimension", "page": 1,
                           "bbox": [100, 100, 200, 130], "votes": {"h": "x"},
                           "l4": {"reason_code": "C001_SINGLE_SOURCE"},
                           "review_required": True}], title="t")
    check("[5] 不开图时不加图片列", "![](" not in _md3)


def main():
    ok_n = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s  %s" % (name, detail))
    print()
    print("REVIEW_LIST TEST %d/%d" % (ok_n, len(results)))
    return 0 if ok_n == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
