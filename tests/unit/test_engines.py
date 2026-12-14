# -*- coding: utf-8 -*-
"""test_engines.py — 引擎配置中心 + 归一化 + 全局常量的契约测试。

重点：这些是"焊死"的测试——验证配置**不会**因手拼而漂移。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import engines  # noqa: E402
import normalize  # noqa: E402
import constants as C  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ===== 引擎配置：两引擎参数必须对称（不许一个开 FA 一个不开）=====
for eng in ("hunyuan_l2", "teleocr_l3"):
    cfg = engines.get(eng)
    check("%s 有 flash_attn" % eng, cfg.get("flash_attn") is True)
    check("%s 有 jinja" % eng, cfg.get("jinja") is True)
    check("%s ctx 焊死=%d" % (eng, C.VLM_CTX), cfg.get("ctx") == C.VLM_CTX)
    check("%s 确定性解码 temp=0" % eng, cfg["decode"]["temperature"] == 0.0)
    check("%s 确定性解码 seed 固定" % eng, "seed" in cfg["decode"])
    check("%s 模型/mmproj 文件存在" % eng,
          os.path.exists(cfg["model"]) and os.path.exists(cfg["mmproj"]),
          cfg["model"])

# TeleOCR 必须用补丁版 server（否则 shape 错）
check("teleocr_l3 用补丁版 server",
      "llamacpp_patched" in engines.get("teleocr_l3")["server"],
      engines.get("teleocr_l3")["server"])
check("hunyuan_l2 用官方 server",
      "llamacpp" in engines.get("hunyuan_l2")["server"].replace("_patched", "")
      and "llamacpp_patched" not in engines.get("hunyuan_l2")["server"])

# teleocr 破循环参数必须存在（实测：缺了会在某些图上死循环）
td = engines.get("teleocr_l3")["decode"]
check("teleocr 有 presence_penalty(破空标签循环)", td.get("presence_penalty", 0) > 0,
      str(td))
check("teleocr 有 repeat_penalty", td.get("repeat_penalty", 0) > 1.0, str(td))
check("teleocr 仍是确定性解码(temp=0)", td["temperature"] == 0.0)
st_pl = engines.request_payload(engines.get("teleocr_l3"), "AAAA")
check("payload 带上 presence_penalty", st_pl.get("presence_penalty") == 0.3, str(st_pl.keys()))

# server_args 完整性：必须含 -fa on / --jinja / -c
args = engines.server_args(engines.get("teleocr_l3"))
check("server_args 含 -fa on", "-fa" in args and "on" in args)
check("server_args 含 --jinja", "--jinja" in args)
check("server_args 含 -c 10240", "-c" in args and str(C.VLM_CTX) in args)
check("L2 输出上限已收敛(2048)", engines.get("hunyuan_l2")["max_tokens"] == C.VLM_MAX_TOKENS_EFFECTIVE)
check("server_args 含 --mmproj", "--mmproj" in args)

# request_payload 强制注入 decode
pl = engines.request_payload(engines.get("hunyuan_l2"), "AAAA", prompt="X")
check("payload 注入 temp=0", pl["temperature"] == 0.0)
check("payload 用配置 prompt", pl["messages"][0]["content"][1]["text"] == "X")
pl2 = engines.request_payload(engines.get("teleocr_l3"), "AAAA")
# 2026-12-02 实测纠错：原来这里断言 "Convert this document"（自造 prompt），
# 而自造 prompt 让模型走错任务分支（输出 <box:> 版面串）。断言改为**必须来自
# 官方任务表**，这样以后谁再自造 prompt，这条会红。
check("payload 默认 prompt 来自官方任务表",
      pl2["messages"][0]["content"][1]["text"] == engines.TELEOCR_PROMPTS["table"])
check("TeleOCR 默认任务是 OTSL 表格（不是自造指令）",
      "OTSL" in pl2["messages"][0]["content"][1]["text"])

# ===== system role：引擎级知识卡（2026-12-14）=====
# 知识卡放 system（引擎出厂设置），不是每次请求拼 user prompt。
# 实测（I0013）：拼 user 时 qwen 复读、hunyuan loop；放 system 后 qwen 正常。
pls = engines.request_payload(engines.get("qwen_l2b"), "AAAA", prompt="X", system="SYS")
check("system 入 messages[0] 且 role=system",
      pls["messages"][0] == {"role": "system", "content": "SYS"}, pls["messages"][0])
check("user 仍是最后一条",
      pls["messages"][-1]["role"] == "user", [m["role"] for m in pls["messages"]])
pl_nosys = engines.request_payload(engines.get("qwen_l2b"), "AAAA", prompt="X")
check("不传 system 时没有 system 消息（不误伤）",
      [m["role"] for m in pl_nosys["messages"]] == ["user"])

# ===== 归一化 =====
check("φ48 == Ø48", normalize.same_dimension("φ48", "Ø48"))
check("φ48 == Φ48", normalize.same_dimension("φ48", "Φ48"))
check("φ48 != φ480", not normalize.same_dimension("φ48", "φ480"))
check("R10 == R10", normalize.same_dimension("R10", "R10"))
check("48±0.05 数值键", normalize.dimension_key("48±0.05") == ("48", "±0.05"),
      str(normalize.dimension_key("48±0.05")))
check("全角数字归一", normalize.normalize_symbols("φ４８") == "φ48",
      normalize.normalize_symbols("φ４８"))
check("直径符号统一 φ", normalize.normalize_symbols("⌀48") == "φ48",
      normalize.normalize_symbols("⌀48"))
check("度数统一", normalize.normalize_symbols("45º") == "45°",
      normalize.normalize_symbols("45º"))
check("confusable 标记 O/0", normalize.confusable_flag("O80")["has_letter_O"]
      and normalize.confusable_flag("O80")["has_digit_0"])

# ===== 全局常量一致性 =====
check("page 基准 1-based", C.PAGE_BASE == 1)
check("渲染 DPI=300", C.RENDER_DPI == 300)
check("对齐坐标系声明", C.ALIGN_CSYS == "render_px_topleft")
check("DXF 需变换标注", C.DXF_NEEDS_TRANSFORM is True)
check("VLM context 10240(官方值,4096会截断)", C.VLM_CTX == 10240)

# L2-b 整图对照通道（2026-12-02 新增，GGUF 路线）
q = engines.get("qwen_l2b")
check("L2-b 有 flash_attn/jinja", q.get("flash_attn") is True and q.get("jinja") is True)
check("L2-b ctx 焊死", q.get("ctx") == C.VLM_CTX)
check("L2-b 用原版 server（标准 qwen2vl，不需补丁）",
      "llamacpp_patched" not in q["server"])
check("L2-b 端口唯一",
      len({engines.get(e)["port"] for e in ("hunyuan_l2", "teleocr_l3", "qwen_l2b")}) == 3)
check("L2-b 权重路径来自 settings（不写死盘符）",
      "qwen_vl25" in q["model"] and "qwen_vl25" in q["mmproj"])
check("L2-b prompt 标注为项目自定义（非官方任务表）",
      q["prompt"].startswith("Describe the overall content"))
qa = engines.server_args(q)
check("L2-b server_args 含 --mmproj/-fa/--jinja/-c",
      "--mmproj" in qa and "-fa" in qa and "--jinja" in qa and "-c" in qa)

# 端口不冲突（两引擎端口不同）
check("两引擎端口不同",
      engines.get("hunyuan_l2")["port"] != engines.get("teleocr_l3")["port"])


# ---------------------------------------------------------------- 正负号丢失（轮次 28）
# 事故：`dimension_key` 的正则只认 `φ|R|M|±|°` 前缀，**不认 `+` `-`**：
#   '-0.1' -> ('0.1',)   '+0.1' -> ('0.1',)   '0.1' -> ('0.1',)
#   same_dimension('+0.1','-0.1') == True   ← +0.1 与 -0.1 是相反的偏差方向！
# 实测 7 条 dimension 域条目靠这个误判被判「两家一致」→ ACCEPT 静默放行
# （`0.1` ⇔ `-0.1` ×4、`0` ⇔ `-0`、`0.25` ⇔ `-0.25` ×2）。
check("[N1] '+0.1' 保留正号", normalize.dimension_key("+0.1") == ("+0.1",),
      str(normalize.dimension_key("+0.1")))
check("[N2] '-0.1' 保留负号", normalize.dimension_key("-0.1") == ("-0.1",),
      str(normalize.dimension_key("-0.1")))
check("[N3] '0.1' 不带号", normalize.dimension_key("0.1") == ("0.1",),
      str(normalize.dimension_key("0.1")))
check("[N4] '+0.1' 与 '-0.1' 不再等同", not normalize.same_dimension("+0.1", "-0.1"))
check("[N5] '+0.1' 与 '0.1' 不再等同", not normalize.same_dimension("+0.1", "0.1"))
check("[N6] '-0.25' 保留负号", normalize.dimension_key("-0.25") == ("-0.25",),
      str(normalize.dimension_key("-0.25")))

# 回归：中间的分隔符 `-` **不能**当负号（处数/标准号/编号）
check("[N7] '6-5±0.15' 的 - 是处数分隔符", normalize.dimension_key("6-5±0.15") == ("6", "5", "±0.15"),
      str(normalize.dimension_key("6-5±0.15")))
check("[N8] 'GB/T 23263-2009' 不变", normalize.dimension_key("GB/T 23263-2009") == ("23263", "2009"),
      str(normalize.dimension_key("GB/T 23263-2009")))
check("[N9] '48±0.05' 不变（原有断言）", normalize.dimension_key("48±0.05") == ("48", "±0.05"))
check("[N10] 'φ6.2±0.1' 不变", normalize.dimension_key("φ6.2±0.1") == ("φ6.2", "±0.1"),
      str(normalize.dimension_key("φ6.2±0.1")))
check("[N11] 'A2' 不改（基准标记，另案）", normalize.dimension_key("A2") == ("2",),
      str(normalize.dimension_key("A2")))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("ENGINES TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
