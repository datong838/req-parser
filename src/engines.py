# -*- coding: utf-8 -*-
"""engines.py — 引擎注册中心（模型↔mmproj↔启动参数↔prompt↔端口 全绑定的单一事实源）。

背景：之前 lease 脚本手拼 `--model`/`--mmproj`/`-fa`/`--jinja`/prompt/端口，
TeleOCR 漏了 -fa/--jinja，两个引擎都没限 context（→ 显存爆表），prompt 写了三处。
结论：**引擎的一切参数只许在这里定义，lease 脚本只读配置，不许再手拼。**

每个引擎键 = 一个完整可复现的推理配置；改任何口径只改这里。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from constants import VLM_CTX, VLM_MAX_TOKENS_EFFECTIVE, PORT_BASE  # noqa: E402
import settings  # noqa: E402
from engine_policy import DETERMINISTIC_DECODE  # noqa: E402
import decode_lock                                # noqa: E402

# llama-server 二进制：官方预编译（HunyuanOCR 标准 qwen2vl）与补丁版（TeleOCR）
LLAMACPP_STOCK = os.path.join(ROOT, "runtime", "llamacpp", "llama-server.exe")
LLAMACPP_PATCHED = os.path.join(ROOT, "runtime", "llamacpp_patched", "llama-server.exe")

# TeleOCR 官方 prompt 表（照抄 `ocr/TeleOCR/TeleOCR/vlm_utils/TeleOCR_client.py`
# 的 DEFAULT_PROMPTS / LAYOUT_PROMPTS，2026-12-02 取的版本）。
#
# **为什么必须照抄、不能自己写**（2026-12-02 实测，代价是一轮返工）：
# 原来配的是自造的 "Convert this document page to markdown."，模型不认识这个指令，
# 回落到 layout 分支，输出 `<box:158 090 327 090><label:image><up>` 这种版面坐标串；
# 换成官方 table prompt 后，同一页立刻输出了 5 列 × 7 行完整 OTSL 明细表。
# 结论：这个模型的**任务分支由 prompt 字面量决定**，不是由意图决定。
TELEOCR_PROMPTS = {
    "text": "\nPlease output the text content from the image.",
    "table": "\nThis is the image of a table. Please output the table in OTSL format.",
    "equation": "\nPlease write out the expression of the formula in the image using LaTeX format.",
    "code": "\nThe image contains a code snippet, please output the parsing result.",
    "layout": "\nAnalyze the image layout.",
    "seal": "\nSeal Recognition:",
    "char": "\nThis is a scientific figure. Please extract the table implied by this figure.",
    "default": "\nPlease output the text content from the image.",
    "table_structure": "\nTable Recognition:",
    "formula_structure": "\nFormula Recognition:",
}
# 版面模式（官方 LAYOUT_PROMPTS）：只有原生权重 + vLLM 路线吃得到，GGUF 路径实测无效
TELEOCR_LAYOUT_PROMPTS = {
    "Segmentation": "\nMulti-point Layout Segmentation Analysis.",
    "Detection": "\nAnalyze the image layout.",
}

ENGINES = {
    # ---- L1 打底 OCR：非生成式，无采样，天然确定 ----
    "paddle_l1": {
        "kind": "ocr",               # 进程内（CPU），不走 llama-server
        "lang": "en",
        "enable_mkldnn": False,      # 焊死：paddle 3.3.1 oneDNN bug 会崩
        "deterministic": True,
        "min_conf": 0.0,             # 不过滤，交给三票制
    },

    # ---- L2 符号权威 VLM ----
    "hunyuan_l2": {
        "kind": "vlm",
        "server": LLAMACPP_STOCK,
        # 路径来自 settings（config/paths.json + 环境变量），不在此写死
        "model": settings.ocr_model_path("HunyuanOCR", "gguf", "HunyuanOCR-Q8_0.gguf"),
        "mmproj": settings.ocr_model_path("HunyuanOCR", "gguf",
                                          "mmproj-HunyuanOCR-Q8_0.gguf"),
        "port": PORT_BASE,
        "ngl": 99,
        "flash_attn": True,          # 焊死：开 FA 省显存提速
        "jinja": True,               # 焊死：qwen2vl 模板
        "ctx": decode_lock.ctx(),    # 唯一来源 config/decode.json（10240，实测峰值 3.6GB）
        "prompt": "提取图片中的文字，逐行输出",   # 实测:不加"逐行输出"会循环重复到撑满
        # 带坐标版（实测可输出 1000×1000 归一化坐标，与 L1 位置 IoU 0.55~0.79）
        # 用它就不必"借"L1 的位置，三票制才是真·三票
        "spot_prompt": "提取图片中的文字及其位置坐标",
        "max_tokens": VLM_MAX_TOKENS_EFFECTIVE,
        "decode": decode_lock.for_engine("hunyuan_l2"),
        "api_model": "HYOCR",
    },

    # ---- L3 表格/密集 VLM ----
    "teleocr_l3": {
        "kind": "vlm",
        "server": LLAMACPP_PATCHED,  # 必须补丁版（head_dim/QK-norm），否则 shape 错
        "model": settings.model_path("teleocr", "NaviDC-OCR-Q8_0.gguf"),
        "mmproj": settings.model_path("teleocr", "NaviDC-OCR-mmproj-q8_0.gguf"),
        "port": PORT_BASE + 1,
        "ngl": 99,
        "flash_attn": True,
        "jinja": True,
        "ctx": decode_lock.ctx(),
        # 任务默认 table：L3 的职责就是"文档结构化"，而表格是结构化里唯一
        # 有行列语义的部分（正文用 text，版面用 layout，见 TELEOCR_PROMPTS）。
        # 2026-12-02 实测对照（同一页 v_36111_p1）：
        #   table prompt → 431 字 / 35 个 <fcel> / 5 列 × 7 行完整 BOM ✅
        #   text  prompt → 425 字 / 34 个 <fcel>，但**首列 "No." 丢了**（无前导标签）→ 表头错位
        #   layout prompt→ 78 字 / 2 个 <box:>，无任何文字
        "prompt": TELEOCR_PROMPTS["table"],
        "prompts": TELEOCR_PROMPTS,
        "max_tokens": VLM_MAX_TOKENS_EFFECTIVE,
        # 实测(2026-11-25)：
        #   temp=0 + repeat_penalty=1.0 → "<lcel>" 空标签无限循环(8190字符/finish=length)
        #   repeat_penalty=1.10 → 原图解决(568字符)，但 T01 图仍死循环(4091字符)
        #   **presence_penalty=0.3** → 两图都解决：T01 1011字符/stop，原图 538字符/20单元格
        # presence_penalty 对"已出现过"的 token 整体降权，比 repeat_penalty(局部窗口)更能破循环
        # 参数已移入 config/decode.json 的 engines.teleocr_l3，并登记为 deviation
        # （偏离全局的 presence_penalty=0/repeat_penalty=1.0，原因见该文件 exit_condition）
        "decode": decode_lock.for_engine("teleocr_l3"),
        "api_model": "teleocr",
    },

    # ---- L2-b 整图对照 VLM（第二通道，与 L2-a 并列）----
    # 与 L2-a 的分工：L2-a 给"这个字是什么"（符号权威），L2-b 给"这张图整体是什么"
    # （整图语义、碎片拼接、非文字区判断）。两票同属 L2，互证时不能当独立两票。
    # 2026-12-02 技术路线纠正：走 GGUF + mmproj（原计划 torch+transformers+autoawq
    # 已废）—— 本机 RTX 5060 Ti 是 Blackwell sm_120，cu126 wheel 不含对应 kernel；
    # Windows+Py3.13 装 autoawq 要编译 CUDA kernel 基本装不上；且 GGUF 能直接复用
    # gpu_lease 的 subprocess 生命周期（in-process torch 模型不受 terminate 管）。
    "qwen_l2b": {
        "kind": "vlm",
        "server": LLAMACPP_STOCK,   # 标准 qwen2vl，不需要 TeleOCR 的 head_dim 补丁
        "model": settings.model_path("qwen_vl25", "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf"),
        "mmproj": settings.model_path("qwen_vl25", "mmproj-F16.gguf"),
        "port": PORT_BASE + 2,
        "ngl": 99,
        "flash_attn": True,
        "jinja": True,               # qwen2vl 官方 chat 模板
        "ctx": decode_lock.ctx(),
        # 整图对照 prompt：Qwen2.5-VL-Instruct 是通用指令模型，**没有** TeleOCR
        # 那种"任务分支由 prompt 字面量决定"的官方表。这是本项目自定义任务描述，
        # 必须先实测输出形态再定稿（见待办 C4 验收）；不要误当成官方 prompt。
        "prompt": "Describe the overall content of this engineering drawing in detail. "
                  "List all visible text, dimensions, part names and the general layout. "
                  "Do not omit any region.",
        "max_tokens": VLM_MAX_TOKENS_EFFECTIVE,
        "decode": decode_lock.for_engine("qwen_l2b"),
        "api_model": "qwen2.5vl",
    },
}


def get(engine):
    if engine not in ENGINES:
        raise KeyError("未知引擎 %s（可用: %s）" % (engine, sorted(ENGINES)))
    return ENGINES[engine]


def server_args(cfg):
    """由引擎配置生成 llama-server 启动参数（统一、无遗漏、无手拼）。"""
    args = [cfg["server"], "--model", cfg["model"], "--mmproj", cfg["mmproj"],
            "--host", "127.0.0.1", "--port", str(cfg["port"]),
            "-ngl", str(cfg["ngl"]), "-c", str(cfg["ctx"])]
    if cfg.get("flash_attn"):
        args += ["-fa", "on"]
    if cfg.get("jinja"):
        args += ["--jinja"]
    return args


# 只把这些字段发给 HTTP 服务端。`ctx` 是**启动参数**（-c），`require_finish_reason`
# 是**客户端校验项**——把它们塞进 /v1/chat/completions 只会被静默忽略，
# 制造"参数生效了"的错觉（盲区 18 同族：静默默认）。
_API_KEYS = frozenset({"temperature", "top_k", "top_p", "repeat_penalty",
                       "presence_penalty", "seed", "max_tokens", "stop", "grammar"})


def request_payload(cfg, image_b64, prompt=None, max_tokens=None, system=None):
    """由引擎配置生成请求体（decode 参数强制注入，只发 API 认识的字段）。

    system: 引擎级系统提示（常驻知识卡）。默认取 cfg["system"] —— 属于**引擎出厂配置**，
    不是每次请求现写的「面授锦囊」。llama-server 的 prompt cache 会复用相同前缀，
    同一会话里 system 只在第一次算一次。
    """
    decode = {k: v for k, v in cfg["decode"].items() if k in _API_KEYS}
    decode["max_tokens"] = max_tokens or cfg["max_tokens"]
    msgs = []
    _sys = system if system is not None else cfg.get("system")
    if _sys:
        msgs.append({"role": "system", "content": _sys})
    msgs.append({"role": "user", "content": [
        {"type": "image_url",
         "image_url": {"url": "data:image/png;base64," + image_b64}},
        {"type": "text", "text": prompt or cfg["prompt"]}]})
    return {
        "model": cfg["api_model"],
        "messages": msgs,
        **decode,
    }


def check_config(cfg):
    """启动前自检：模型/mmproj 存在、server 存在、端口不冲突。违反即抛。"""
    for f in ("server", "model", "mmproj"):
        p = cfg[f]
        if not os.path.exists(p):
            raise FileNotFoundError("引擎配置缺文件: %s=%s" % (f, p))
    if cfg.get("decode", {}).get("temperature") != 0.0:
        raise ValueError("引擎 %s 未用确定性解码（temperature 必须 0）" % cfg.get("api_model"))
    if cfg.get("ctx", 0) != decode_lock.ctx():
        raise ValueError("引擎 %s context 未焊死为 %d（当前 %s）"
                         % (cfg.get("api_model"), VLM_CTX, cfg.get("ctx")))
    return True


def port_in_use(port):
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        s.close()
        return False
    except OSError:
        return True
