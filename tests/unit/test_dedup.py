# -*- coding: utf-8 -*-
"""dedup.py 单测 —— 入口去重四层（D1 改造点 7）。

为什么这组用例必须存在
--------------------
去重是**唯一会让人丢数据的模块**：判错的代价不是"结果差"，是"图纸没了"。
而且丢得很安静——件不进队列，没人报错。所以纪律必须钉死在测试里：

1. **L1 字节相同才判真重复**（唯一零误判口径）。
2. **结构指纹相同只标疑似**：纯图像件会塌陷——`DP13201-0152/0173/0178`
   三件不同车型外管件指纹完全相同，判重就是丢两件。
3. **图像感知哈希禁用**：`T05` 正确↔错误 pHash 距离 = 0（实测），
   任何相似即重复都会把错误留下、正确删掉。本模块不实现 pHash，也不许加。
4. **读不了的件 fail-open**：不判比误判安全（判重会删，不判只是多跑一次 OCR）。

运行：python tests/unit/test_dedup.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import dedup  # noqa: E402

n_ok = n_all = 0


def check(name, got, want, extra=""):
    global n_ok, n_all
    n_all += 1
    if got == want:
        n_ok += 1
    else:
        print("  FAIL %-56s got=%r want=%r %s" % (name, got, want, extra))


tmp = tempfile.mkdtemp()


def _fp(**kw):
    """构造最小指纹 dict（默认是一份无重复的普通件）。"""
    base = {"file": "x.pdf", "sha256": "a" * 64, "pages": 1,
            "images": [], "contents": [{"len": 10, "sha8": "c1"}],
            "structs": [{"fp": "s1"}], "chars": 100, "error": ""}
    base.update(kw)
    return base


# ---- L1：字节强一致才判真重复 ----
r = dedup.compare(_fp(), _fp(sha256="a" * 64))
check("L1 字节相同 → EXACT/dup", (r["level"], r["duplicate"]), ("EXACT", True), r["why"])

r = dedup.compare(_fp(), _fp(sha256="b" * 64))
check("L1 字节不同 → 不判 dup", r["duplicate"], False, r["level"])

# ---- L2：图像字节 + 尺寸 + 页数全同 ----
img = [("i1", "jpeg", 3507, 2480)]
r = dedup.compare(_fp(sha256="a" * 64, images=img),
                  _fp(sha256="b" * 64, images=img))
check("L2 图像+尺寸+页数全同 → IMAGE/dup", (r["level"], r["duplicate"]), ("IMAGE", True), r["why"])

r = dedup.compare(_fp(sha256="a" * 64, images=img),
                  _fp(sha256="b" * 64, images=[("i2", "jpeg", 3507, 2480)]))
check("L2 图像不同 → 不判 dup", r["duplicate"], False, r["level"])

r = dedup.compare(_fp(sha256="a" * 64, images=img, pages=1),
                  _fp(sha256="b" * 64, images=img, pages=2))
check("L2 页数不同 → 不判 dup（多页件不是重复）", r["duplicate"], False, r["level"])

r = dedup.compare(_fp(sha256="a" * 64, images=[("i1", "jpeg", 2480, 3507)]),
                  _fp(sha256="b" * 64, images=[("i1", "jpeg", 3507, 2480)]))
check("L2 同 SHA 但尺寸转置 → 不判 dup（竖横版是两件）", r["duplicate"], False, r["level"])

# ---- L3：结构指纹相同 → 只疑似，绝不 dup ----
r = dedup.compare(_fp(sha256="a" * 64, contents=[{"len": 9, "sha8": "z9"}],
                      structs=[{"fp": "same"}]),
                  _fp(sha256="b" * 64, contents=[{"len": 8, "sha8": "z8"}],
                      structs=[{"fp": "same"}]),
                  deep=True)
check("L3 结构指纹相同 → STRUCT 只疑似", (r["level"], r["suspect"], r["duplicate"]),
      ("STRUCT", True, False), r["why"])

r = dedup.compare(_fp(sha256="a" * 64, contents=[{"len": 7, "sha8": "q"}],
                      structs=[{"fp": "same"}]),
                  _fp(sha256="b" * 64, contents=[{"len": 8, "sha8": "r"}],
                      structs=[{"fp": "same"}]),
                  deep=False)
check("deep=False 不算 L3-full（省 68.9ms/页）", r["level"] != "STRUCT", True,
      "未开 deep 却命中了 STRUCT：说明 structs 被无条件比较")

# ---- fail-open：读不了的件不判 ----
r = dedup.compare(_fp(error="损坏"), _fp(error="损坏"))
check("两件都读不了 → 不判 dup", (r["duplicate"], r["level"]), (False, "NONE"), r["why"])

# ---- L4 阈值固化 ----
check("L4 sim 0.80 → 疑似", dedup.text_suspect(0.80)["suspect"], True)
check("L4 sim 0.70 → 不疑似", dedup.text_suspect(0.70)["suspect"], False)
check("L4 阈值是方案定稿的 0.75", dedup.TEXT_SIM_THRESHOLD, 0.75)

# ---- 真实件：同一文件自己 vs 自己（EXACT）----
sample = r"D:/work/projects/工程实例/测试例子/需求/36111A00937-0101A.PDF"
if os.path.exists(sample):
    f1 = dedup.fingerprint(sample)
    f2 = dedup.fingerprint(sample)
    r = dedup.compare(f1, f2)
    check("同文件 → EXACT", (r["level"], r["duplicate"]), ("EXACT", True))
    check("L1 指纹稳定（两次一致）", f1["sha256"] == f2["sha256"], True)

    # 复制一份改一个字节 → L1 不再命中，但仍可能 L3 命中
    alt = os.path.join(tmp, "alt.pdf")
    shutil.copyfile(sample, alt)
    with open(alt, "ab") as f:
        f.write(b"\n%pad")            # 追加注释：内容不变、字节变了
    f3 = dedup.fingerprint(alt, deep=True)
    r = dedup.compare(dedup.fingerprint(sample, deep=True), f3, deep=True)
    check("改一个字节 → 不判 L1 真重复", r["level"] != "EXACT", True, r["level"])

    # ---- 判据 3（D1）：3 件纯图像件必须判为不同件 ----
    pure = [r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸/"
            + n for n in ("5 H67A/DP13201-0152-A 外管L H67A侧窗遮阳帘.pdf",
                          "6 H66A二排/DP13201-0173-A A版 外管L H66A二排侧窗遮阳帘.pdf",
                          "7 H66A三排/DP13201-0178-A A版 外管-L H66A三排侧窗遮阳帘.pdf")]
    if all(os.path.exists(p) for p in pure):
        fps = [dedup.fingerprint(p, deep=True) for p in pure]
        dups, sus = dedup.group(fps, deep=True)
        check("判据3：3 件纯图像件 0 对真重复", len(dups), 0,
              str([d[2] for d in dups]))
        check("判据3：结构指纹塌陷被降级为疑似（不是重复）", len(sus), 3)
        shas = {f["images"][0][0] for f in fps if f["images"]}
        check("判据3：3 件图像字节各不相同", len(shas), 3, str(shas))

shutil.rmtree(tmp, ignore_errors=True)

print("DEDUP TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
