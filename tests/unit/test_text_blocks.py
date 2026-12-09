# -*- coding: utf-8 -*-
"""test_text_blocks.py — 同行文本合并（纯逻辑，无 GPU）。

核心保证：
  1. 同句碎片能合并（消解断句差异）
  2. **尺寸绝不合并**（相邻尺寸合并会毁数值）
  3. 跨行不合并（垂直不重叠）
  4. 间距过大不合并（不同字段）
  5. 确定性：同输入同输出
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import text_blocks as tb  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def tok(text, x0, y0, x1, y1):
    return {"text": text, "bbox": [x0, y0, x1, y1], "page": 1, "engine": "paddle_l1"}


# ===== 1) 同句碎片合并 =====
a = tok("3.未注尺寸公差按GB/", 100, 100, 220, 118)
b = tok("T 1804-2000-m。", 224, 100, 340, 118)     # 间隙 4 < 18*1.6
out = tb.merge_text_lines([a, b])
check("合并: 同句碎片合成一条", len(out) == 1, str(len(out)))
check("合并: 文本拼接正确", out[0]["text"].startswith("3.未注尺寸公差按GB/"), out[0]["text"])
check("合并: bbox 取并集", out[0]["bbox"] == [100, 100, 340, 118], str(out[0]["bbox"]))
check("合并: 记录合并来源数", out[0].get("merged_from") == 2, str(out[0].get("merged_from")))

# ===== 2) 尺寸绝不合并 =====
d1 = tok("φ48", 100, 200, 140, 218)
d2 = tok("φ50", 146, 200, 186, 218)
out2 = tb.merge_text_lines([d1, d2])
check("尺寸: 相邻尺寸不合并", len(out2) == 2, str(len(out2)))

# 尺寸作为阻断点：左文-尺寸-右文 不得跨过尺寸连起来
t1 = tok("未注倒角为", 100, 300, 180, 318)
d3 = tok("C1.5", 184, 300, 220, 318)
t2 = tok("未注圆角为", 224, 300, 304, 318)
out3 = tb.merge_text_lines([t1, d3, t2])
check("阻断: 尺寸两侧文字不连通", len(out3) == 3, str([x["text"] for x in out3]))

# ===== 3) 跨行不合并 =====
l1 = tok("第一行文字", 100, 400, 200, 418)
l2 = tok("第二行文字", 100, 430, 200, 448)   # 垂直不重叠
out4 = tb.merge_text_lines([l1, l2])
check("跨行: 不合并", len(out4) == 2, str(len(out4)))

# ===== 4) 间距过大不合并 =====
far1 = tok("技术要求", 100, 500, 180, 518)
far2 = tok("材料说明", 400, 500, 480, 518)   # 间隙 220 >> 18*1.6
out5 = tb.merge_text_lines([far1, far2])
check("远距: 不合并", len(out5) == 2, str(len(out5)))

# ===== 5) 单字/裸数字不参与合并 =====
s1 = tok("1", 100, 600, 112, 618)
s2 = tok("2", 116, 600, 128, 618)
out6 = tb.merge_text_lines([s1, s2])
check("裸数字: 不合并", len(out6) == 2, str(len(out6)))

# ===== 6) 确定性 =====
toks = [tok("A说明", 100, 700, 160, 718), tok("B说明", 164, 700, 224, 718),
        tok("φ48", 100, 740, 140, 758)]
r1 = tb.merge_text_lines(toks)
r2 = tb.merge_text_lines(toks)
check("确定性: 两次结果一致",
      [(x["text"], x["bbox"]) for x in r1] == [(x["text"], x["bbox"]) for x in r2])

# ===== 7) 空输入与不吃原数组 =====
check("空输入: 返回空", tb.merge_text_lines([]) == [])
orig = tok("原文块", 0, 0, 50, 18)
tb.merge_text_lines([orig])
check("不改入参", orig["text"] == "原文块")

st = tb.stats(["a", "b", "c"], ["a", "b"])
check("stats 正确", st == {"before": 3, "after": 2, "merged": 1}, str(st))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("TEXT_BLOCKS TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
