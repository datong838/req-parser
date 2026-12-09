# -*- coding: utf-8 -*-
"""L0 文本层四类判据单测（v2 §十五 §5，把判据钉死）。

为什么必须有这组用例
------------------
判据的三个缺陷都是**实测撞出来的**，不是想出来的：
1. 合成样本 `hidden_tr3`（Tr3 不可见文本）与 `white`（白色文本）首版被判 `PSEUDO`，
   原因只是"字体未嵌入（fonts_emb=0）"——**未嵌入字体在真实 PDF 里极常见**（引用系统字体），
   文本层照样可读。用间接信号判死 = 误杀。本组第 5/6 条就是防这个回归。
2. §〇C #3 明令"隐藏文字层是最准文本源、严禁当损坏"，第 5/6 条同时守住这条纪律。
3. `rb` 阈值 20 时，实测值 16/18 贴着线（差两个字就翻类），上调 50；第 3 条守住"低于阈值
   必须降级 TEXT_PARTIAL"，不许为了"看起来完整"放宽。

运行：python tests/unit/test_l0_classify.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
import probe_l0_textlayer as pl  # noqa: E402

n_ok = n_all = 0


def check(name, got, want, extra=""):
    global n_ok, n_all
    n_all += 1
    if got == want:
        n_ok += 1
    else:
        print("  FAIL %-52s got=%r want=%r %s" % (name, got, want, extra))


def mk(**kw):
    """构造 agg 的最小字段集（默认是一份"干净且有标题栏"的图）。"""
    base = dict(chars=800, read_ratio=1.0, fffd=0, pua=0, fonts=4, fonts_emb=4,
                invisible=0, white=0, tiny=0, rb=120, imgs=0)
    base.update(kw)
    return base


# 1. 无文本层 → RENDER_ONLY（唯一可行路）
check("chars=0 → RENDER_ONLY", pl.classify(mk(chars=0, rb=0))[0], "RENDER_ONLY")

# 2. 干净 + 标题栏有文本 + 无图像 → TEXT_RICH
check("干净+rb=120+imgs=0 → TEXT_RICH", pl.classify(mk())[0], "TEXT_RICH")

# 3. rb 低于阈值 → 必须降级（含 16/18 这类实测贴线值）
for rb in (0, 16, 18, 49):
    check("rb=%d < 50 → TEXT_PARTIAL" % rb, pl.classify(mk(rb=rb))[0], "TEXT_PARTIAL")

# 4. rb 够但有图像 → 仍 TEXT_PARTIAL（图像区可能有文本层覆盖不到的字）
check("rb=120 但 imgs=2 → TEXT_PARTIAL", pl.classify(mk(imgs=2))[0], "TEXT_PARTIAL")

# 5. 隐藏文字层（Tr3 不可见）→ 绝不能判 PSEUDO/降级，且要打标
cls, why = pl.classify(mk(invisible=800, rb=60))
check("全不可见文本 → 不是 PSEUDO", cls != "PSEUDO", True, why)
check("不可见文本 → 标 hidden_invisible", "hidden_invisible" in why, True, why)

# 6. 白色文字 + 字体未嵌入 → 仍不是 PSEUDO（合成样本踩过的坑）
cls, why = pl.classify(mk(white=800, fonts_emb=0, rb=60))
check("白色+未嵌字体 → 不是 PSEUDO", cls != "PSEUDO", True, why)
check("白色文本 → 标 hidden_white", "hidden_white" in why, True, why)
check("未嵌字体 → 标 font_unembedded", "font_unembedded" in why, True, why)

# 7. 可读率不达标 → PSEUDO（直接证据）
check("read_ratio=0.90 → PSEUDO", pl.classify(mk(read_ratio=0.90))[0], "PSEUDO")

# 8. 乱码比例超线 → PSEUDO；刚好等于阈值不算超
check("pua 2% → PSEUDO", pl.classify(mk(pua=16, chars=800))[0], "PSEUDO")
check("pua 0.5% → 不是 PSEUDO", pl.classify(mk(pua=4, chars=800))[0] != "PSEUDO", True)

# 9. 极小字号（另一种隐藏形式）→ 只打标，不降级
cls, why = pl.classify(mk(tiny=800, rb=60))
check("全极小字号 → 标 hidden_tiny", "hidden_tiny" in why, True, why)
check("全极小字号 → 不是 PSEUDO", cls != "PSEUDO", True, why)

print("L0_CLASSIFY TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
