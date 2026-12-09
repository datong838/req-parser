# -*- coding: utf-8 -*-
"""解码锁与容量断言测试（方案 §7.5 第一层）。

重点测"拦截"：缺参数、锁关掉、类型错、偏离字段泄漏、ctx 不够——
每一条都必须是**抛错**，不是"用默认值继续"。
"""

import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import decode_lock as dl  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def write_cfg(doc):
    fd, p = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    with io.open(p, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    return p


BASE = {
    "lock": True,
    "global": {
        "temperature": 0.0, "top_k": 1, "top_p": 1.0,
        "repeat_penalty": 1.0, "presence_penalty": 0.0,
        "seed": 42, "ctx": 8192, "max_tokens": 1024,
        "require_finish_reason": ["stop"],
    },
    "model_shape": {"weight_gb": 1.0, "kv_bytes_per_token": 266240,
                    "lease_gb": 16.0, "lease_ratio": 0.85, "tokens_per_mp": 1400},
}


# ============ 1. 正常路径 ============
p = write_cfg(BASE)
doc = dl.load(p, force=True)
check("正常: 读得到 global", doc["global"]["ctx"] == 8192)
check("正常: global_decode 剔除 _ 字段",
      all(not k.startswith("_") for k in dl.global_decode()))
h1, h2 = dl.cfg_hash(), dl.cfg_hash()
check("正常: cfg_hash 稳定（两次相同）", h1 == h2, "%s vs %s" % (h1, h2))

# ============ 2. 拦截侧 ============
try:
    dl.load(os.path.join(tempfile.gettempdir(), "不存在_decode.json"), force=True)
    ok = False
except dl.DecodeLockError:
    ok = True
check("拦截: 配置文件不存在 → 抛错（不用代码默认值兜底）", ok)

bad = json.loads(json.dumps(BASE))
bad["lock"] = False
try:
    dl.load(write_cfg(bad), force=True)
    ok = False
except dl.DecodeLockError:
    ok = True
check("拦截: lock=false → 抛错", ok)

bad = json.loads(json.dumps(BASE))
del bad["global"]["seed"]
try:
    dl.load(write_cfg(bad), force=True)
    ok = False
except dl.DecodeLockError as ex:
    ok = "seed" in str(ex)
check("拦截: 缺 seed → 抛错且点名缺哪个", ok)

bad = json.loads(json.dumps(BASE))
bad["global"]["temperature"] = "0"
try:
    dl.load(write_cfg(bad), force=True)
    ok = False
except dl.DecodeLockError:
    ok = True
check("拦截: temperature 是字符串 → 抛错（防 '0' 被当数字）", ok)

bad = json.loads(json.dumps(BASE))
bad["global"]["require_finish_reason"] = "stop"
try:
    dl.load(write_cfg(bad), force=True)
    ok = False
except dl.DecodeLockError:
    ok = True
check("拦截: require_finish_reason 不是列表 → 抛错", ok)

# ============ 3. deviation 不得进入请求体 ============
withdev = json.loads(json.dumps(BASE))
withdev["engines"] = {"e1": {
    "presence_penalty": 0.3,
    "deviation": {"reason": "测试用", "status": "UNRESOLVED"},
    "risk": "不该进请求体",
}}
dl.load(write_cfg(withdev), force=True)
deco = dl.for_engine("e1")
check("偏离: 覆盖项生效（presence_penalty=0.3）", deco["presence_penalty"] == 0.3)
check("偏离: deviation 未进入请求参数", "deviation" not in deco, str(sorted(deco)))
check("偏离: risk 等登记字段也被挡住", "risk" not in deco)
check("偏离: deviation() 仍可读到（供告警）",
      (dl.deviation("e1") or {}).get("status") == "UNRESOLVED")

# ============ 4. 容量与显存 ============
dl.load(write_cfg(BASE), force=True)
check("容量: 1000×1000 估出 token > 0", dl.estimate_img_tokens(1000, 1000) > 0)
try:
    dl.assert_capacity(20000, 20000, 1024)
    ok = False
except dl.DecodeLockError as ex:
    ok = "容量不足" in str(ex)
check("容量: 超大图 → 抛错并提示降 DPI", ok)
check("容量: 小图通过且返回图像 token 数",
      dl.assert_capacity(800, 600, 512) > 0)

need = dl.plan_ctx(3000, 2048)
check("plan_ctx: 向上取 64 倍数", need % 64 == 0, str(need))
check("plan_ctx: 结果 ≥ (img+out)×1.15", need >= int((3000 + 2048) * 1.15))
try:
    dl.plan_ctx(200000, 8192)
    ok = False
except dl.DecodeLockError as ex:
    ok = "显存预算" in str(ex)
check("plan_ctx: 超租约 → 抛错（fail-closed）", ok)

# ============ 5. 真实配置可用 ============
dl.load(force=True)
real = dl.global_decode()
check("真实 config/decode.json: 9 项必需参数齐全",
      all(k in real for k in dl.REQUIRED), str(sorted(real)))
check("真实配置: require_finish_reason 含 stop",
      "stop" in dl.require_finish_reason())
check("真实配置: cfg_hash 非空且 16 位", len(dl.cfg_hash()) == 16)

print("DECODE_LOCK TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
