# -*- coding: utf-8 -*-
"""知识库服务 + 语义解释层单测。

覆盖：
  ① 加载：三张表都进内存，规模对得上
  ② 单例：反复取是同一对象，不重复加载
  ③ explain 的关键用例（每条都能追到国标出处）
  ④ 形位框结构拆解（GB/T 1182 表2/表3 语法）
  ⑤ 不编造：查不到的标 unknown，不硬凑
  ⑥ 兼容层：src/semantics.py 转发到 kb 服务
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import kb as KB                        # noqa: E402
import semantics as SEM                # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  ❌ %-42s %s" % (name, detail if detail is not None else ""))


def main():
    k = KB.get_kb()

    # ---------- ① 加载 ----------
    st = k.stats()
    check("symbols 加载", st["symbols"] == 64, st["symbols"])
    check("conventions 加载", st["conventions"] == 37, st["conventions"])
    check("reserve 加载", st["reserve"] == 108, st["reserve"])
    check("总条目 209", st["total"] == 209, st["total"])
    # 三张表都要真读进来（不是空壳）
    check("symbols 非空", len(k.symbols()) == 64, len(k.symbols()))
    check("conventions 有条目", all(hasattr(k, x) for x in ("convention", "symbol")))

    # ---------- ② 单例 ----------
    check("单例同一对象", KB.get_kb() is KB.get_kb())
    check("单例不重复加载", KB.get_kb() is k)

    # ---------- ③ explain 关键用例 ----------
    cases = [
        ("▽1 650.6±0.4", "表面结构标注"),
        ("▽", "表面结构标注"),
        ("▽6.3", "表面结构标注"),
        ("⊕0.8 A B(M) C(M)", "形位公差框"),
        ("⊕Ø0.5 A B C D(M)", "形位公差框"),
        ("⌀28±0.2", "带公差的尺寸"),
        ("3-∅2.6±0.1", "带公差的尺寸"),
        ("855±0.5", "带公差的尺寸"),
        ("C1", "倒角标注"),
        ("C2", "倒角标注"),
        ("R23", "半径标注"),
        ("A", "基准记号"),
        ("AB", "基准记号"),
        ("10", "孤立数字"),
        ("28", "孤立数字"),
    ]
    for tok, want in cases:
        got = k.explain(tok)["kind"]
        check("kind %-18r" % tok, got == want, got)

    # ---------- ③b 关键语义细节 ----------
    r = k.explain("▽1 650.6±0.4")
    check("▽ 归表面结构（不是焊接）", "表面结构" in r["explain"] and "不是焊接" in r["explain"], r["explain"][:50])
    check("▽ 提到 a~e 注写位置", "a~e" in r["explain"], r["explain"][:60])

    r = k.explain("⌀28±0.2")
    check("⌀ 名义值取 28", any(p["raw"] == "28" and p["role"] == "nominal" for p in r["parts"]), r["parts"])
    r = k.explain("3-∅2.6±0.1")
    check("3-∅2.6 名义值取 2.6（不是 3）",
          any(p["raw"] == "2.6" and p["role"] == "nominal" for p in r["parts"]), r["parts"])

    r = k.explain("C1")
    check("C1 不会被当基准字母", r["kind"] != "基准记号", r["kind"])
    check("C1 说明 C 是倒角符号", "倒角" in r["explain"], r["explain"][:40])

    # 英文单词里的字母不能被当符号（曾把 after 里的 r/t 认成半径/厚度）
    r = k.explain("carry out 3 test cycles")
    check("英文单词不误配符号", not any(p["role"] == "symbol" for p in r["parts"]), r["parts"])

    # ---------- ④ 形位框结构 ----------
    f = k.frame("⊕0.8 A B(M) C(M)")
    check("frame symbol", f and f["symbol"] == "⊕", f)
    check("frame value", f and f["value"] == "0.8", f)
    check("frame datums 3 个", f and len(f["datums"]) == 3, f)
    check("frame B@MMC", f and f["datums"][1] == {"letter": "B", "mod": "M"}, f)
    f2 = k.frame("⊕Ø0.5 A B C D(M)")
    check("frame 圆柱公差带", f2 and f2["cylindrical"] is True, f2)
    check("frame 4 个基准", f2 and len(f2["datums"]) == 4, f2)
    check("无符号不瞎拆", k.frame("10") is None)

    # ---------- ⑤ 不编造 ----------
    r = k.explain("$$%^")
    check("乱码标 unknown", r["unknown"], r)
    check("乱码不产生 nominal", not any(p["role"] == "nominal" for p in r["parts"]), r["parts"])

    # ---------- ⑥ 兼容层 ----------
    a = SEM.explain("⊕0.8 A B(M) C(M)")
    b = k.explain("⊕0.8 A B(M) C(M)")
    check("兼容层与直调结果一致", a["kind"] == b["kind"] and a["explain"] == b["explain"],
          (a["kind"], b["kind"]))

    print("KB_SEMANTIC TEST %d/%d" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
