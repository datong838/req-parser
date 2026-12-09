# -*- coding: utf-8 -*-
"""解码配置锁（方案 §7.5 第一层）。

一句话：**推理参数不许有"没传就吃默认值"这条路**。

为什么要有这个文件
------------------
E 类五条错误（不传采样参数/不传 ctx/ctx 太小/贪心死循环/引擎缺失算错）
的共同根因不是"模型不行"，是**推理配置没进版本控制**。
`config/decode.json` 把这些参数变成受检资产：
- 缺项 → 抛错（而不是后端悄悄用 temp=0.8）
- 类型错 → 抛错
- `lock` 不是 true → 抛错（防止有人图省事关掉）

`cfg_hash()` 给每次解析留指纹：同输入同配置必须同结果，
两次 hash 不同 → 说明有参数在漂（方案 §7.5 第五层）。
"""

import hashlib
import io
import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_PATH = os.path.join(ROOT, "config", "decode.json")

# 必须存在的解码参数（缺一不可：这些正是历史上"忘了传"的那几个）
REQUIRED = ("temperature", "top_k", "top_p", "repeat_penalty",
            "presence_penalty", "seed", "ctx", "max_tokens",
            "require_finish_reason")
_NUMERIC = ("temperature", "top_k", "top_p", "repeat_penalty",
            "presence_penalty", "seed", "ctx", "max_tokens")
# 允许进入请求体的键（白名单，不是黑名单）：
# deviation/risk 这些是"给人看的登记"，一旦漏进请求体会被 llama-server 当未知字段，
# 更糟的是它可能被静默忽略，让人误以为生效了。
ALLOWED_KEYS = set(REQUIRED) | {"stop", "grammar"}

_cache = None


class DecodeLockError(RuntimeError):
    pass


def _clean(d):
    """去掉 `_` 开头的注释字段——它们不是发给模型的参数。"""
    return {k: v for k, v in (d or {}).items() if not str(k).startswith("_")}


def load(path=None, force=False):
    """读取并校验。任何不合规立即抛 DecodeLockError。"""
    global _cache
    path = path or DEFAULT_PATH
    if _cache is not None and not force and path == DEFAULT_PATH:
        return _cache
    if not os.path.exists(path):
        raise DecodeLockError("缺解码配置：%s（不许用代码里的默认值兜底）" % path)
    with io.open(path, encoding="utf-8") as f:
        try:
            doc = json.load(f)
        except Exception as ex:                  # noqa: BLE001
            raise DecodeLockError("解码配置不是合法 JSON：%s" % ex)
    if doc.get("lock") is not True:
        raise DecodeLockError("config/decode.json 的 lock 必须为 true（当前 %r）"
                              % doc.get("lock"))
    g = doc.get("global")
    if not isinstance(g, dict):
        raise DecodeLockError("decode.json 缺 global 段")
    missing = [k for k in REQUIRED if k not in g]
    if missing:
        raise DecodeLockError("decode.json global 缺必需参数：%s "
                             "（这些参数历史上都曾『忘了传』，必须显式给）"
                             % ", ".join(missing))
    for k in _NUMERIC:
        if not isinstance(g[k], (int, float)) or isinstance(g[k], bool):
            raise DecodeLockError("decode.json 的 %s 必须是数字，当前 %r" % (k, g[k]))
    if not isinstance(g["require_finish_reason"], list):
        raise DecodeLockError("require_finish_reason 必须是列表")
    if _cache is None or force:
        _cache = doc
    return doc


def global_decode():
    """发给模型的解码参数（已剔除注释字段）。"""
    return _clean(load()["global"])


def ctx():
    """服务端启动参数 -c 的值（唯一来源）。"""
    return int(load()["global"]["ctx"])


def for_engine(name):
    """全局参数 + 该引擎的覆盖项。

    只接受白名单里的键：`deviation` 这类登记字段**绝不进入请求体**。
    """
    doc = load()
    out = global_decode()
    ent = _clean((doc.get("engines") or {}).get(name) or {})
    out.update({k: v for k, v in ent.items() if k in ALLOWED_KEYS})
    return out


def deviation(name):
    """该引擎相对全局的偏离登记（没有则 None）。"""
    return ((load().get("engines") or {}).get(name) or {}).get("deviation")


def escalate_to(name):
    """长度升级重试的上限（未登记则 None）。

    只解决一类事实：**某个分区/某张整图确实超过默认输出预算**。
    不用"全局调大"解决——那会把 ctx/显存账一起抬高，且掩盖真正的密集页。
    登记值必须大于全局 max_tokens，否则重试没有意义（配错直接报错）。
    """
    ent = (load().get("engines") or {}).get(name) or {}
    v = ent.get("escalate_to")
    if v is None:
        return None
    v = int(v)
    gm = int(global_decode()["max_tokens"])
    if v <= gm:
        raise DecodeLockError("%s.escalate_to=%d 必须大于全局 max_tokens=%d"
                              % (name, v, gm))
    return v


def max_tokens_for(name, task, default=None):
    """按引擎+任务取输出上限（A19/A24：按页型/任务重标，禁止全局调大）。

    只从 config/decode.json 读；不在代码里写 2048/4096 这种数。
    未登记的任务回落到全局 max_tokens（保持旧行为），登记了就必须合法。
    """
    ent = (load().get("engines") or {}).get(name) or {}
    tasks = ent.get("tasks") or {}
    node = tasks.get(task) or {}
    if "max_tokens" not in node:
        if default is not None:
            return int(default)
        return int(global_decode()["max_tokens"])
    v = node["max_tokens"]
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        raise DecodeLockError("decode.json engines.%s.tasks.%s.max_tokens 非法：%r"
                              % (name, task, v))
    if v > int(global_decode()["ctx"]):
        raise DecodeLockError("decode.json engines.%s.tasks.%s.max_tokens=%d > ctx=%d"
                              % (name, task, v, int(global_decode()["ctx"])))
    return v


def require_finish_reason():
    return list(load()["global"]["require_finish_reason"])


def model_shape():
    return _clean(load().get("model_shape") or {})


def cfg_hash():
    """配置指纹：只对"会进请求体的参数"求哈希，注释变化不影响。"""
    payload = {"global": global_decode(),
               "engines": {k: _clean(v) for k, v in
                           (load().get("engines") or {}).items()}}
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# ---------------- 容量：先算够不够，再决定发不发 ----------------
def estimate_img_tokens(width, height):
    """视觉 token 估算（按百万像素折算）。

    标定依据（实测，2026-11-26）：A4@300dpi=17.4MP → prompt_tokens 4118，
    折合约 237 token/MP。**这是"模型内部 resize 之后"的值**，不是原始像素折算——
    早先按 1400/MP 估，把正常的 300dpi 图误拦了（估 24365，实际 4118）。
    这里用 `tokens_per_mp`（默认 1400）折算，宁可高估——高估只会多要 ctx，
    低估会重现"图像 token 吃光上下文、输出只剩几十个字符"的事故。
    """
    s = model_shape()
    per_mp = float(s.get("tokens_per_mp", 300))
    mp = max(0.0, float(width) * float(height) / 1e6)
    return int(mp * per_mp) + 1


def assert_capacity(width, height, max_out):
    """请求前容量断言：img + 输出 必须装得进 ctx。装不进就别发。"""
    img = estimate_img_tokens(width, height)
    need = img + int(max_out)
    cur = ctx()
    if need > cur:
        raise DecodeLockError(
            "容量不足：图像约 %d token + 输出 %d = %d > ctx %d。"
            "请降 DPI/裁剪后重试，不要硬发（否则会重现『输出 13 字符』截断）。"
            % (img, int(max_out), need, cur))
    return img


def image_size(path):
    from PIL import Image
    with Image.open(path) as im:
        return im.size


def assert_capacity_by_path(path, max_out):
    w, h = image_size(path)
    return assert_capacity(w, h, max_out)


# ---------------- plan_ctx：显存反算（方案 §7.5 公式） ----------------
def plan_ctx(img_tokens, max_out, shape=None, safety=1.15):
    """按"图像 token + 输出 token"估 ctx，并反算显存。

    历史两个相反事故都由这里解释：
      - 不传 ctx → 后端按默认大 ctx 预分配 → 14.9G、慢 10 倍（预分配膨胀）
      - ctx=4096 → 图像 token 先吃掉上下文，输出只剩几十 → 13 字符截断

    反算超租约 → 抛错，提示"降 img_size 重来"，而不是硬跑（fail-closed）。
    """
    s = shape if shape is not None else model_shape()
    need = int((int(img_tokens) + int(max_out)) * float(safety))
    need = (need + 63) // 64 * 64                 # 向上取 64 的倍数
    weight = float(s.get("weight_gb", 1.0))
    per_tok = float(s.get("kv_bytes_per_token", 266240))
    lease = float(s.get("lease_gb", 16.0))
    ratio = float(s.get("lease_ratio", 0.85))
    kv_gb = need * per_tok / float(2 ** 30)
    total = kv_gb + weight
    if total >= lease * ratio:
        raise DecodeLockError(
            "ctx 超显存预算：need=%d → KV≈%.2fGB + 权重 %.2fGB = %.2fGB "
            "≥ 租约 %.2fGB×%.2f=%.2fGB。请降 img_size(DPI) 重来，不要降 ctx。"
            % (need, kv_gb, weight, total, lease, ratio, lease * ratio))
    return need
