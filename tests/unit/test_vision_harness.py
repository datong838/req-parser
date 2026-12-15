# -*- coding: utf-8 -*-
"""read_checks + vision_harness 单测（2026-12-14）。

断言：能把 qwen 的 `38-∅5.8±0.2 0.6M ABCM` 判红；能把修复后的读数判绿；
harness 的「读→测→红→重看」循环（用假 call，不碰 GPU）。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import read_checks as RC      # noqa: E402
import vision_harness as VH   # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print("  ❌ %-46s %s" % (name, detail if detail is not None else ""))


def main():
    # 读错的 → 必须变红
    f = RC.check_reading("38-∅5.8±0.2 0.6M ABCM")
    tests = [x["test"] for x in f]
    check("38-∅5.8 处数可疑被标红", "T1_count_warn" in tests, tests)
    # `0.6M ABCM` 2026-12-15 起 parse_frame_loose 认得了 → 不再误红
    check("0.6M ABCM 已可解析 → 不标 T3", "T3_frame_unparsed" not in tests, tests)
    check("分开写 0.6Ⓜ A BⓂ CⓂ 不误红 T3",
          not any(x["test"] == "T3_frame_unparsed"
                  for x in RC.check_reading("▽3 8-∅5.8±0.2 0.6Ⓜ A BⓂ CⓂ")),
          RC.check_reading("▽3 8-∅5.8±0.2 0.6Ⓜ A BⓂ CⓂ"))
    check("单字母 10 A / 0.5 C 不是形位框 → 不查 T3",
          RC.check_reading("10 A") == [] and RC.check_reading("0.5 C") == [],
          RC.check_reading("10 A 0.5 C"))
    # T3 断言本身：当 parser 拒绝一个「像形位框」的片段时必须标红
    _orig_pfl = RC.parse_frame_loose
    RC.parse_frame_loose = lambda s: None
    try:
        _f_t3 = RC.check_reading("8-∅5.8±0.2 0.6M ABCM")
    finally:
        RC.parse_frame_loose = _orig_pfl
    check("parser 拒绝时 0.6M ABCM → T3 标红",
          any(x["test"] == "T3_frame_unparsed" for x in _f_t3), _f_t3)

    # 读对的 → 不红
    check("8-∅5.8±0.2 不红", RC.check_reading("8-∅5.8±0.2") == [],
          RC.check_reading("8-∅5.8±0.2"))
    check("hunyuan 的 3 8 - φ5.8±0.2 ... 不红",
          RC.check_reading("3 8 - φ5.8±0.2 Φ 0.6ⓂAⓁBⓂCⓁ") == [],
          RC.check_reading("3 8 - φ5.8±0.2 Φ 0.6ⓂAⓁBⓂCⓁ"))

    # 交叉不一致
    xs = RC.check_cross("8-∅5.8±0.2", "10-∅5.8±0.2")
    check("交叉签名不一致 → 红", any(x["test"] == "T4_cross_mismatch" for x in xs), xs)

    # KB 卡从知识库生成（不手写）
    card = VH.kb_card()
    check("KB 卡含位置度", "位置度" in card, card[:60])
    check("KB 卡含最大实体要求", "最大实体要求" in card)
    check("KB 卡含表面结构", "表面结构" in card)
    check("KB 卡为全量精简卡 (<4000 字)", 1000 < len(card) < 4000, len(card))
    check("KB 卡含 64 符号的形状描述（圆度 ｜ 一个圆）", "圆度 ｜ 一个圆" in card)
    check("KB 卡含常用规范", "常用规范" in card)
    check("KB 卡含螺纹代号", "螺纹标记代号" in card)

    # harness 循环：第一次坏、第二次好
    seq = iter(["38-∅5.8±0.2 0.6M ABCM", "▽3 8-∅5.8±0.2 0.6Ⓜ A BⓂ CⓂ"])
    calls = []

    def fake(eng, img, prompt, mt, system=None):
        calls.append(prompt)
        return next(seq)

    r = VH.run_harness("qwen_l2b", "img.png", call=fake)
    check("第一次红 → 重看", r["rounds"] == 1 and r["status"] == "ok", r)
    check("重看 prompt 带失败原因", "自检不通过" in calls[1], calls[1][:60])
    check("重看 prompt 有具体 token", "38-∅5.8" in calls[1] and "不通过" in calls[1], calls[1][:80])

    # 一直坏 → unresolved，轮数封顶
    r2 = VH.run_harness("qwen_l2b", "img.png",
                        call=lambda *a, **kw: "38-∅5.8±0.2 0.6M ABCM", max_rounds=2)
    check("一直红 → unresolved, rounds=2", r2["status"] == "unresolved" and r2["rounds"] == 2, r2)

    # 每引擎 prompt（hunyuan 不吃描述式 → 单独 OCR 式）
    check("qwen 用描述式", "实事求" in VH.read_prompt_for("qwen_l2b"))
    check("hunyuan 用 OCR 式且不同", VH.read_prompt_for("hunyuan_l2") != VH.read_prompt_for("qwen_l2b")
          and "逐行" in VH.read_prompt_for("hunyuan_l2"))
    check("框特写 prompt 不预设「位置度」/「⌖」",
          ("位置度" not in VH.FRAME_PROMPT) and ("⌖" not in VH.FRAME_PROMPT))

    # 竖排旋转追问（2026-12-15 I0023 实测：竖问全错，旋 90° 后 qwen 读出 14）
    check("TRI_DIGIT_PROMPT 存在且不预设数字", "倒三角" in VH.TRI_DIGIT_PROMPT and "14" not in VH.TRI_DIGIT_PROMPT)
    import os as _os
    _im = "out/_vh_rot_test.png"
    _os.makedirs("out", exist_ok=True)
    from PIL import Image
    Image.new("L", (40, 10), 255).save(_im)
    VH.rotate_image_90(_im, "out/_vh_rot_test_r.png")
    check("rotate_image_90 尺寸互换", Image.open("out/_vh_rot_test_r.png").size == (10, 40))

    # 表面结构数字判据（2026-12-15 用户四条判据 R1~R4）
    v1 = RC.surface_grade_verdict("▽14 4-9.5±0.1")
    check("裸数字倒三角 → 不能直接当光洁度等级(R1/R3)", v1["is_grade"] is False and "裸数字" in " ".join(v1["reasons"]), v1)
    v2 = RC.surface_grade_verdict("▽14 4-9.5±0.1", ["▽18 3.2±0.1"])
    check("同图有越界▽18 → 整组证伪(当序号) R2", v2["is_grade"] is False and v2["suspect"] == "序号", v2)
    v3 = RC.surface_grade_verdict("▽14 4-9.5±0.1", ["Ra 1.6 粗糙度"])
    check("有 Ra 语境互证 → 可认作旧标光洁度 R3", v3["is_grade"] is True, v3)
    check("无倒三角 → 无结论", RC.surface_grade_verdict("4-9.5±0.1")["is_grade"] is False)

    print("VISION_HARNESS TEST %d/%d" % (PASS, PASS + FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
