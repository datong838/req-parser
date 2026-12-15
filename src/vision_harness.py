# -*- coding: utf-8 -*-
"""vision_harness.py — 识图 harness：读 → 测 → 红 → 重看（2026-12-14）。

## 用户的三个想法（方向对）

  ① 「照抄，一行写完」的 prompt 可能有问题 → 应「按实际实事求是地描述看到的」
  ② VLM 读图前先把国标知识库（内存里那份）喂给它 —— 带着理解看
  ③ 给 VLM 设计一个识图流程：诊断/测试/读图/理解/不一致→测试变红→重看

## 实测依据（I0013，scripts/exp_i0013*.py）

  照抄 Q0 / 300dpi：qwen `38-∅5.8±0.2 0.6M ABCM`（把 ▽3 和 8- 粘成 38）
  描述式 Q1 / 600dpi：qwen 读出「三角形内有数字 3 / 方框内有 0.6M / 带圈字母 A B C M」
  测试变红重看 Q4 / 600dpi：qwen 答「方框第一格是 圆圈内有十字的符号」← ⌖ 的形状（首次）
  知识卡直接拼进 user prompt（Q2）：qwen 输出重复；hunyuan 在描述式 prompt 上 loop
    → 卡片要短、要标「只供参考不要复述」、并要有 max_tokens 约束

## 流水线

  0. KB 卡：进程常驻 `kb.get_kb()`（单例），每台引擎启动时给它一张由 KB 生成的
     「符号速查卡」（kb_card()，~300 字，只念，不要求复述）
  1. READ：600dpi 语义单元图 + 描述式 prompt
  2. CHECK：read_checks.check_reading() → failures[]（可执行的断言，能红）
  3. RETHINK：failures 非空 → 把「哪里不成立」回喂 → 重看（最多 N 轮）
  4. SETTLE：无 failures → candidate；否则 unresolved（写明哪条测试红）
  5. TRACE：每轮 prompt / 输出留痕

依赖注入：`call(engine, image_path, prompt, max_tokens) -> str` 默认真调 gpu_lease.run_lease，
单测传假的即可。
"""
import json
import os

READ_PROMPT = (
    "这是一张机械图纸的局部。请实事求是地描述你看到的全部信息：\n"
    "1) 图形符号（三角、方框、带圈字母…；三角形里有没有数字）\n"
    "2) 数字\n3) 字母\n"
    "逐项列出；不要推测含义，不要补图上没有的东西。"
)

# 每引擎一套 prompt（2026-12-14 实测）：
#   qwen_l2b 吃「描述式」（600dpi）；hunyuan_l2 吃「OCR 式」（逐行/照抄）——
#   把描述式喂 hunyuan 会 loop（「图形符号：三角、方框…」无限重复）。
READ_PROMPT_BY_ENGINE = {
    "qwen_l2b": READ_PROMPT,
    "hunyuan_l2": "逐行输出图中全部文字和符号（每个符号/数字/字母各占一行）。",
}

# 形位框特写（把框裁出来、旋转后问「第1格是什么符号」——不预设 ⌖ 这个名字）：
#   实测 600dpi 框特写 + 旋 70°：hunyuan 读出 `⊕`（KB: 位置度）；qwen 600dpi 说「圆圈内有中心线」。
FRAME_PROMPT = ("这是一个机械图纸上的标注框格（形位公差框）。请从左到右逐格读出："
                "第1格是什么图形符号（描述它的形状），第2格是什么数值，后面几格是什么字母。"
                "只写看到的，不要推测。")


# 三角内数字追问（2026-12-15，I0023 实测）：
#   竖排直问「三角里是几」→ qwen「看不清」/ hunyuan「1/0/2」全错；
#   把竖列**旋转 90° 成横排**再问 → qwen 读出 "14"（真值 ▽14 4-9.5±0.1，用户评审）。
#   竖排 OCR 是通病（paddle 把整列读成 '全49510.1'）。
TRI_DIGIT_PROMPT = ("这是一个机械图纸标注（已转成横排）。请从左到右逐段读出："
                    "表面结构符号（倒三角）里有没有数字？各段数字/符号依次是什么？")


def rotate_image_90(src_path, out_path, ccw=False):
    """竖排标注列 → 横排（OCR 对横排远强于竖排）。"""
    from PIL import Image
    im = Image.open(src_path)
    im.rotate(90 if ccw else -90, expand=True).save(out_path)
    return out_path


def read_prompt_for(engine):
    """按引擎取读图 prompt（qwen=描述式 / hunyuan=OCR 式）。"""
    return READ_PROMPT_BY_ENGINE.get(engine, READ_PROMPT)


_WITH_CARD_NOTE = (
    "\n\n（下面是国标符号速查表，只供你理解，**不要复述这张表**）\n"
)


def kb_card(kb=None):
    """从国标知识库生成「符号速查卡」—— KB 是单一数据源，卡不手写。

    2026-12-14 用户问「你怎么知道知识卡够用？全给了吗？」→ 之前只给了 253 字的子集
    （形位符号+材料条件+5 个尺寸符号+1 行表面结构），KB 有 209 条。改为**全量精简卡**：
      64 个符号（含「形状」描述，如「圆度 ｜ 一个圆」）+ 37 条常用规范（标题+摘要）
      + 螺纹标记代号 + 表面结构/ 框格规则  ≈ 2960 字符
    实测（I0013 600dpi qwen，system role）：全量卡把数字读对（3 / 0.6 / 5.8 / 0.2）；
    小卡（253 字）则冒出「38」。两者都没读出「⌖ 位置度」。
    """
    if kb is None:
        from kb import get_kb
        kb = get_kb()
    try:
        lines = ["【国标符号全表（符号 中文名 ｜ 形状）】"]
        for s in kb.symbols():
            c = s.get("canonical") or "·"
            n = s.get("cn_name") or ""
            g = (s.get("geometry") or "").replace("\n", " ")[:30]
            lines.append("%s %s ｜ %s" % (c, n, g))
        lines.append("")
        lines.append("【常用规范】")
        for v in (kb._con or {}).values():
            t = (v.get("title") or "").strip()
            sm = (v.get("summary") or "").strip()
            if t:
                lines.append("%s —— %s" % (t, sm[:50]))
        lines.append("")
        lines.append("【螺纹标记代号】" + " ".join((kb._tm or {}).get("codes") or []))
        lines.append("【表面结构】▽/⌵ 是表面结构符号，三角内/旁的数字是粗糙度（旧称光洁度）代号")
        lines.append("【形位公差框格】第1格符号 · 第2格公差值(可带Ⓜ) · 之后各格基准字母(可带Ⓜ)；Ⓜ=最大实体要求")
        return "\n".join(lines)
    except Exception:
        return ""


def build_rethink_prompt(read, fails, card=None):
    """测试变红 → 回喂重看。**通用**：拿 fail 的 token+reason 去问，不用固定四问。

    2026-12-14 实测：固定四问（「最上面的三角」「方框第一格」）是 I0013 定制的，
    用在别的 10 条上 → 模型乱答、仍红 10/11。改为按 fail 动态生成。
    """
    lines = ["你上一次读到的局部是：`%s`。" % (read or "").strip()]
    for f in fails or []:
        lines.append("- 自检不通过 [%s]：「%s」—— %s"
                     % (f.get("test"), f.get("token"), f.get("reason")))
    lines.append("请对照原图，只核对上面被指出的地方，如实重新写：看到什么写什么，"
                 "看不清就写「看不清」，不要编。")
    if card:
        lines.append(_WITH_CARD_NOTE + card)
    return "\n".join(lines)


def run_harness(engine, image_path, call=None, kb=None, max_rounds=2,
                max_tokens=300, use_card=True):
    """读→测→红→重看。返回 {read, rounds, fails, status, trace}。

    call(engine, image_path, prompt, max_tokens) -> str
    """
    from read_checks import check_reading
    if call is None:
        def call(eng, img, prompt, mt, system=None):
            import gpu_lease
            r = gpu_lease.run_lease(eng, img, prompt=prompt, max_tokens=mt, system=system)
            return (r.get("text") or "").strip()

    # 知识卡走 **system role**（引擎级常驻），不拼进 user prompt
    #   —— 实测：拼 user 时 qwen 复读、hunyuan loop；放 system 后 qwen 正常
    card = kb_card(kb) if use_card else None
    prompt = read_prompt_for(engine)

    trace = []
    read = call(engine, image_path, prompt, max_tokens, system=card)
    trace.append({"round": 0, "stage": "READ", "prompt": prompt, "system": card, "out": read})
    fails = check_reading(read)

    rnd = 0
    while fails and rnd < max_rounds:
        rnd += 1
        prompt = build_rethink_prompt(read, fails)
        read = call(engine, image_path, prompt, max_tokens, system=card)
        trace.append({"round": rnd, "stage": "RETHINK", "prompt": prompt, "system": card,
                      "out": read})
        fails = check_reading(read)

    return {"engine": engine, "read": read, "rounds": rnd,
            "fails": fails, "status": "ok" if not fails else "unresolved",
            "trace": trace}
