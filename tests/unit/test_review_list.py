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
