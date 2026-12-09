# -*- coding: utf-8 -*-
"""engine_policy.py — 引擎解码策略与指纹（把"确定性"变成可执行约束）。

为什么需要：
  L2/L3 是生成式 VLM，**默认采样（temp 0.8）→ 同一张图两次结果可能不同**。
  工程判据要求可复现、可审计，所以：
    1) 统一强制确定性解码：temperature=0, top_k=1, top_p=1.0, 固定 seed
    2) 每次输出附带**引擎指纹**（模型文件 sha256 前 16 + 解码参数），
       使"这个结论是哪套模型+参数产生的"可追溯
  注意：即使 temp=0，浮点归约顺序/batch 差异仍可能带来微小非确定性；
  **所以三票互证绝不把单次 VLM 输出当权威**（见 crosscheck：1/3 单源必须复核）。

用法：
  from engine_policy import DETERMINISTIC_DECODE, engine_fingerprint
  payload = {..., **DETERMINISTIC_DECODE}
"""
import hashlib
import json
import os

import decode_lock

# 确定性解码参数：**唯一来源是 config/decode.json**（方案 §7.5 第一层）。
# 2026-11-26 改造前这里是代码里的字面量 —— 那正是"改了一处、漏了一处"的根源
# （lease 脚本焊死了，别的调用点还吃默认 temp=0.8）。
# 现在：配置缺失/缺项/lock!=true 都会在**导入期**直接抛错，不给"吃默认值"的机会。
DETERMINISTIC_DECODE = decode_lock.global_decode()
DECODE_CFG_HASH = decode_lock.cfg_hash()

# 各引擎默认模型（路径来自 settings，禁止写死）
def _default_models():
    import settings
    return {
        "hunyuanocr": settings.ocr_model_path("HunyuanOCR", "gguf", "HunyuanOCR-Q8_0.gguf"),
        "teleocr": settings.model_path("teleocr", "NaviDC-OCR-Q8_0.gguf"),
        "qwen_l2b": settings.model_path("qwen_vl25", "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf"),
    }


DEFAULT_MODELS = None   # 惰性初始化（避免导入期读配置）


def _models():
    global DEFAULT_MODELS
    if DEFAULT_MODELS is None:
        DEFAULT_MODELS = _default_models()
    return DEFAULT_MODELS


def file_sha256(path, chunk=1 << 20, max_bytes=None):
    """文件哈希（大文件可只取前 N 字节，用 max_bytes 加速）。"""
    h = hashlib.sha256()
    read = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
            read += len(b)
            if max_bytes and read >= max_bytes:
                break
    return h.hexdigest()


def engine_fingerprint(engine, model_path=None, extra=None, prompt=None):
    """引擎指纹：{engine, model, model_sha16, decode, prompt_sha8, extra}。

    **prompt 必须进指纹**（2026-12-02 补）：实测 TeleOCR 换 prompt 后同一页输出
    从「2 个 <box:> 坐标串」变成「5 列 × 7 行完整 BOM」，但只要模型文件和
    decode 参数没动，旧版指纹就**完全一样**——审计时无法区分"结论是哪套 prompt
    产生的"。prompt 是任务分支的开关（见 engines.TELEOCR_PROMPTS），
    和 temperature 一样属于"决定输出"的参数，必须可追溯。
    """
    mp = model_path or _models().get(engine)
    sha = None
    if mp and os.path.exists(mp):
        # 只取头部 4MB：够区分模型版本，成本可控
        sha = file_sha256(mp, max_bytes=4 << 20)[:16]
    fp = {
        "engine": engine,
        "model": os.path.basename(mp) if mp else None,
        "model_sha16": sha,
        "decode": DETERMINISTIC_DECODE,
    }
    if prompt is not None:
        fp["prompt_sha8"] = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]
        fp["prompt_head"] = prompt.strip().split("\n")[0][:48]
    if extra:
        fp["extra"] = extra
    return fp


def fingerprint_id(fp):
    """把指纹压成短 id（写进每条 token，便于追溯）。"""
    raw = json.dumps(fp, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()[:12]


def compare_runs(runs):
    """对比多次运行的 token 序列，判断是否确定性。

    runs: [[token,...], [token,...]]（同图同参数）
    返回 {"deterministic": bool, "n": int, "diffs": [...]}
    比较口径：token 的 text + bbox（四舍五入到 0.1），忽略 trace 等元字段。
    """
    def key(t):
        b = t.get("bbox") or [0, 0, 0, 0]
        return (t.get("text", ""),) + tuple(round(float(v), 1) for v in b)

    if len(runs) < 2:
        return {"deterministic": True, "n": len(runs), "diffs": []}
    base = [key(t) for t in runs[0]]
    diffs = []
    for i, other in enumerate(runs[1:], 1):
        cur = [key(t) for t in other]
        if cur != base:
            only_a = [x for x in base if x not in cur][:3]
            only_b = [x for x in cur if x not in base][:3]
            diffs.append({"run": i, "len_a": len(base), "len_b": len(cur),
                          "only_in_first": only_a, "only_in_this": only_b})
    return {"deterministic": not diffs, "n": len(runs), "diffs": diffs}
