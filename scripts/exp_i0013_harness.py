# -*- coding: utf-8 -*-
"""exp_i0013_harness.py — “识图 harness” 的雏形实验（I0013）。

用户 2026-12-14：
  · 「照抄，一行写完」可能有问题 —— 应该是「按实际实事求是，给出你看到的信息的描述」
  · VLM 引擎读图前先把国标知识库（内存）喂给它 —— 带着理解看
  · 给 VLM 设计一个识图流程（诊断/测试/读图/理解/不一致→测试变红 → 重看）

本次实验就测两件事：
  ① 换 prompt：照抄 → 实事求是描述 / 带国标知识卡 / 带自检
  ② 测试变红 → 重看：把失败项回喂给模型，让它重新看一眼

图：D_ctx_hi = 上下文 600dpi（实验1 证明 qwen 这个分辨率才看得见三角内 3）
引擎：qwen_l2b / hunyuan_l2
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

OUT = os.path.join(ROOT, "out", "exp_i0013")
RES = os.path.join(ROOT, "out", "exp_i0013_harness.json")
IMG_HI = os.path.join(OUT, "D_ctx_hi.png")   # 600dpi 上下文
IMG_LO = os.path.join(OUT, "C_ctx.png")      # 300dpi 上下文

KB_CARD = (
    "【国标符号速查·GB/T】\n"
    "▽=表面结构符号（三角内/旁的数字是粗糙度/光洁度代号）；⌀/φ/∅=直径；R=半径；□=方形；\n"
    "±=对称公差；C=倒角；M6/Tr20/…=螺纹；\n"
    "形位公差符号：⏤直线度 ⏥平面度 ○圆度 ⌭圆柱度 ⌒线轮廓度 ⌓面轮廓度 ∥平行度 ⊥垂直度 "
    "∠倾斜度 ⌖位置度 ◎同轴度 ⌯对称度 ↗圆跳动 ⌰全跳动；\n"
    "Ⓜ=最大实体要求 Ⓛ=最小实体要求 Ⓡ=可逆要求；\n"
    "形位公差框格：第1格符号 · 第2格公差值(可带Ⓜ) · 之后基准字母(可带Ⓜ)。"
)

Q0 = "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。"
Q1 = ("这是一张机械图纸的局部。请**实事求是**地描述你看到的全部信息：\n"
      "1) 图形符号（形状：三角、方框、带圈字母…；三角形里有没有数字）\n"
      "2) 数字\n3) 字母\n"
      "逐项列出；不要推测含义，不要补图上没有的东西。")
Q2 = KB_CARD + "\n\n" + Q1
Q3 = Q1 + ("\n最后单列『不确定/看不清』的地方。另外自检：你读出的处数、直径、公差"
           "是否合乎常理（例如处数不会大到几十处）。")

# 测试变红 → 重看：把不成立的读法回喂给模型
REPAIR = (
    "你上一次读到的局部是：`38-∅5.8±0.2 0.6M ABCM`。\n"
    "自检：`38-∅5.8` 被解释成「38 处 ∅5.8」——38 处不合常理，**这个读法不成立**。\n"
    "请重新看这张图，具体回答：\n"
    "a) 最上面那个三角形里面写的是几？\n"
    "b) `8-∅5.8±0.2` 的 `8` 前面有没有符号？\n"
    "c) 右边那个方框的第一格是什么图形符号？里面写什么？\n"
    "d) 方框后面几格是什么？"
)

PROMPTS = {"Q0_照抄": Q0, "Q1_描述": Q1, "Q2_描述+知识卡": Q2, "Q3_描述+自检": Q3,
           "Q4_测试变红重看": REPAIR}
IMGS = {"600dpi": IMG_HI, "300dpi": IMG_LO}


def main():
    import gpu_lease
    out = {}
    for eng in ("qwen_l2b", "hunyuan_l2"):
        reqs, keys = [], []
        for iname, ip in IMGS.items():
            for pk, pt in PROMPTS.items():
                reqs.append({"image": ip, "prompt": pt, "max_tokens": 300})
                keys.append("%s|%s" % (iname, pk))
        print("== %s: %d 次 ==" % (eng, len(reqs)))
        res = gpu_lease.run_batch(eng, reqs)
        out[eng] = {}
        for k, r in zip(keys, res):
            t = (r.get("text") or "").strip().replace("\n", " ")
            out[eng][k] = t
            print("  %-10s %-16s %s" % (k.split("|")[0], k.split("|")[1], t[:150]))
    json.dump(out, open(RES, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n→", RES)


if __name__ == "__main__":
    main()
