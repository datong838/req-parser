# -*- coding: utf-8 -*-
"""test_l3_tasks.py — A19/A24 根治回归：L3 分区/单任务规划与解码上限。

不加载模型、不占 GPU；只验证确定性规划与配置约束。
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import decode_lock  # noqa: E402
import engines  # noqa: E402
import guards  # noqa: E402
import l3_tasks  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


with tempfile.TemporaryDirectory() as td:
    # 1) 底部区画一张真表格 → 该区必须是 table 任务；图形区(main)不发 L3
    #    （2026-12-02 实测：main 区 table/text 两种 prompt 都退化复读，且不属于 L3 契约）
    grid = os.path.join(td, "grid.png")
    im = Image.new("L", (600, 400), 255)
    d = ImageDraw.Draw(im)
    for x in range(60, 560, 60):                 # 竖线：y 304~396（bottom 区）
        d.line([(x, 306), (x, 394)], fill=0, width=2)
    for y in range(310, 395, 20):                # 横线：x 40~560
        d.line([(40, y), (560, y)], fill=0, width=2)
    im.save(grid)

    reqs = l3_tasks.plan(grid, os.path.join(td, "out_grid"))
    zones = [r["zone"] for r in reqs]
    # A31 之后 bottom 可能被切成 bottom#1/bottom#2（表块撑大后按行切），名前缀才是稳定判据
    check("表格区被判成 table 任务",
          any(r["zone"].startswith("bottom") and r["task"] == "table" for r in reqs), str(zones))
    check("图形区 main 不发 L3", "main" not in zones, str(zones))
    check("每个分区都是 table 任务",
          all(r["task"] == "table" for r in reqs), str([r["task"] for r in reqs]))
    check("table 任务用官方 prompt",
          all(r["prompt"] == engines.TELEOCR_PROMPTS["table"] for r in reqs))
    check("table 任务 max_tokens 来自 decode.json",
          all(r["max_tokens"] == decode_lock.max_tokens_for("teleocr_l3", "table") == 2048
              for r in reqs))
    check("分区裁剪文件真实落盘",
          all(os.path.exists(r["image"]) for r in reqs))
    check("分区不超出原图幅",
          all(0 <= r["bbox"][0] < r["bbox"][2] <= 600 and
              0 <= r["bbox"][1] < r["bbox"][3] <= 400 for r in reqs))

    # 2) 纯白图（无任何格线）→ 退化整页 text 任务，不能硬套 OTSL
    blank = os.path.join(td, "blank.png")
    Image.new("L", (600, 400), 255).save(blank)
    fallback = l3_tasks.plan(blank, os.path.join(td, "out_blank"))
    check("无表格页只出一个任务", len(fallback) == 1, str(len(fallback)))
    check("无表格页退化为 text 任务",
          fallback[0]["task"] == "text" and fallback[0]["zone"] == "full")
    check("text 任务用官方 text prompt",
          fallback[0]["prompt"] == engines.TELEOCR_PROMPTS["text"])
    check("text 任务 max_tokens=2048", fallback[0]["max_tokens"] == 2048)

    # 3) 格线判据本身（防止把纯白图误判成表格）
    check("格线图 is_table=True", l3_tasks.is_table(l3_tasks.grid_score(grid)))
    check("白图 is_table=False", not l3_tasks.is_table(l3_tasks.grid_score(blank)))

# 4) 解码上限按任务登记，不全局调大
check("decode.json 全局 max_tokens 未被抬高",
      decode_lock.global_decode()["max_tokens"] == 2048)
check("teleocr table 上限 2048", decode_lock.max_tokens_for("teleocr_l3", "table") == 2048)
check("teleocr text 上限 2048", decode_lock.max_tokens_for("teleocr_l3", "text") == 2048)
check("teleocr layout 上限 512", decode_lock.max_tokens_for("teleocr_l3", "layout") == 512)
check("未登记任务回落全局", decode_lock.max_tokens_for("teleocr_l3", "unknown") == 2048)
# L2 spotting 同页实测需要 3309 completion_tokens 才能 stop，按任务登记而非全局抬。
check("hunyuan ocr 上限仍 2048", decode_lock.max_tokens_for("hunyuan_l2", "ocr") == 2048)
check("hunyuan spot 上限 4096", decode_lock.max_tokens_for("hunyuan_l2", "spot") == 4096)

# 5) G8 孤儿巡检按本仓端口识别，不误伤用户其他项目的 llama-server
ports = guards._ours_server_ports()
check("本仓引擎端口可识别", "8212" in ports and "8213" in ports, str(sorted(ports)))
_orig = guards._pids_on_ports
try:
    guards._pids_on_ports = lambda _ports: set()
    orph = guards.find_orphan_servers()
finally:
    guards._pids_on_ports = _orig
check("无关 llama-server 进程不误报", orph == [], str(orph[:2]))

# 6) 退化复读判据（2026-12-02 批次2 实测：L3/L2-b 在密集图区复读，抬 max_tokens 只延长垃圾）
import vlm_parse  # noqa: E402

check("L3 复读输出判为退化",
      vlm_parse.is_degenerate("<fcel>6<nl>" * 200))
check("L2-b 复读输出判为退化",
      vlm_parse.is_degenerate("(no凹陷等不良), no凹陷等不良 " * 80))
check("正常技术要求不判退化",
      not vlm_parse.is_degenerate(
          "技术要求：1. 材料 6063-T5；2. 表面阳极氧化膜厚≥10μm；3. 未注圆角 R0.5；4. 去毛刺。"))
check("正常 OTSL 表格不判退化",
      not vlm_parse.is_degenerate(
          "<fcel>序号<fcel>特性符号<fcel>试验项目<nl>"
          "<fcel>1<fcel>A<fcel>尺寸检验<nl><fcel>2<fcel>B<fcel>外观检验<nl>"
          "<fcel>3<fcel>C<fcel>盐雾试验<nl><fcel>4<fcel>D<fcel>附着力<nl>"))
# 升级只在"真内容被截断"时允许，且必须带退化闸（复读不算内容）
check("L3 升级上限已登记 4096", decode_lock.escalate_to("teleocr_l3") == 4096)
check("L2-b 不登记升级（实测全是复读，抬了只是拉长）",
      decode_lock.escalate_to("qwen_l2b") is None)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("L3TASKS TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
