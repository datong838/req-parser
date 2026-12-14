# -*- coding: utf-8 -*-
"""gpu_lease.py — 统一的"用完即退"推理循环（GpuLease 单一实现）。

背景：hyocr_lease / teleocr_lease 两脚本同构但各写一份，已出现参数漂移
（TeleOCR 漏 -fa/--jinja、两个都没限 context）。结论：**推理循环只此一份**，
引擎差异全在 engines.py 配置里。

流程（全部焊死，不靠调用方守规矩）：
  get(engine) → check_config → 端口冲突检测 → 起子进程(server_args) →
  等就绪 → 确定性解码请求(request_payload) → 返回结果 →
  finally: terminate + guards.assert_gpu_released + assert_no_orphan_servers

用法：
  from gpu_lease import run_lease
  out = run_lease("hunyuan_l2", "page.png")   # {"text", "fingerprint", "engine", ...}
"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import guards  # noqa: E402
import engines
import decode_lock  # noqa: E402
from engine_policy import engine_fingerprint  # noqa: E402


def gpu_used():
    return guards.gpu_used_mib()


def wait_ready(base, proc, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            raise RuntimeError("llama-server 提前退出 rc=%s" % proc.returncode)
        try:
            with urllib.request.urlopen(base + "/health", timeout=3) as r:
                if json.load(r).get("status") == "ok":
                    return time.time() - t0
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("服务 %ds 未就绪" % timeout)


def _no_proxy_env():
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env.pop(k, None)
    return env


def release_and_time(proc, base_gpu, timeout=30, port=None):
    """退出服务，并测「显存真正回落到基线」耗时。

    判据是**进程事实**（进程消失 + 端口空），不是总显存：
    本机 WDDM 不按 pid 报显存，同机别的项目一加载模型，总显存就涨 6G，
    拿总显存当判据会把别人的账算到我们头上（2026-12-02 两次误报）。

    返回 (elapsed_release 秒, vram_after_release MiB)。
    """
    t0 = time.time()
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            # Windows 上 terminate/kill 偶发"进程还在"：兜底 taskkill /F /T
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
    while time.time() - t0 < timeout:
        dead = proc.poll() is not None
        busy = False
        if port:
            try:
                busy = engines.port_in_use(int(port), timeout=1.0)
            except Exception:                        # noqa: BLE001
                busy = False
        if dead and not busy:
            if gpu_used() <= base_gpu + 200:
                break
            if time.time() - t0 > 5:                 # 进程已退、端口已空：差额归别人
                break
        time.sleep(0.25)
    if proc.poll() is None:                          # 最后一道：仍在就强杀
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True)
    return round(time.time() - t0, 1), gpu_used()


def run_batch(engine, requests, keep=False, escalate_to=None, escalate_guard=None):
    """一个服务会话内跑多条请求（省去反复加载模型，仍遵守 G8 用完即退）。

    requests: [{"image": 路径, "prompt": str|None, "max_tokens": int|None}, ...]
    escalate_to: 某条 `finish=length` 时抬到该上限**同会话重发一次**。
    escalate_guard: 可选的升级前判定 `guard(text) -> bool`。
        2026-12-02 批次2 实测：密集图区被砍断时多半是**退化复读**，
        抬高上限只是把垃圾拉长（`<fcel>6` 复读 6431 字符 / L2-b 复读 8087 字符）。
        所以升级必须带"像不像复读"这道闸，只有**真内容被截断**才值得重发。
    返回 [{"text","finish_reason","truncated"}, ...]（顺序与输入一致）
    """
    cfg = engines.get(engine)
    engines.check_config(cfg)
    base = "http://127.0.0.1:%d" % cfg["port"]
    if engines.port_in_use(cfg["port"]):
        raise RuntimeError("端口 %d 已被占用" % cfg["port"])

    base_gpu = gpu_used()
    log = os.path.join(ROOT, "runtime", "%s_batch.log" % engine)
    proc = subprocess.Popen(engines.server_args(cfg),
                            stdout=open(log, "w"), stderr=subprocess.STDOUT,
                            env=_no_proxy_env())
    outs = []
    try:
        t_load = wait_ready(base, proc)
        peak = gpu_used()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def _call(payload):
            r = urllib.request.Request(base + "/v1/chat/completions",
                                       data=json.dumps(payload).encode(),
                                       headers={"Content-Type": "application/json"})
            t_one = time.time()
            with opener.open(r, timeout=900) as resp:
                out = json.load(resp)
            ch = out["choices"][0]
            return ch, out.get("usage") or {}, time.time() - t_one

        for req in requests:
            mt = req.get("max_tokens") or cfg["max_tokens"]
            decode_lock.assert_capacity_by_path(req["image"], mt)
            img_b64 = base64.b64encode(open(req["image"], "rb").read()).decode()
            ch, usage, dt = _call(engines.request_payload(
                cfg, img_b64, prompt=req.get("prompt"), max_tokens=req.get("max_tokens"),
                system=req.get("system")))
            # 长度升级重试（分区场景专用）：单区被上限砍断，就在**同一会话内**
            # 抬到 escalate_to 重发一次。分区图很小，抬高只影响本次请求的
            # 输出预算，不动全局 max_tokens / ctx 账。
            escalated_from = None
            if (escalate_to and ch.get("finish_reason") == "length" and mt < escalate_to
                    and (escalate_guard is None
                         or escalate_guard(ch["message"]["content"]))):
                decode_lock.assert_capacity_by_path(req["image"], escalate_to)
                escalated_from = mt
                ch, usage, dt2 = _call(engines.request_payload(
                    cfg, img_b64, prompt=req.get("prompt"), max_tokens=escalate_to))
                dt += dt2
            item = {"text": ch["message"]["content"],
                    "finish_reason": ch.get("finish_reason"),
                    "truncated": ch.get("finish_reason") == "length",
                    # 单页耗时：SLA/工期口径的唯一分母（DEBT D-013）
                    "elapsed_ocr": round(dt, 2),
                    "elapsed_load": round(t_load, 1),
                    "vram_baseline": base_gpu,
                    "vram_peak": peak,
                    "usage": usage}
            if escalated_from:
                item["escalated_from"] = escalated_from
                item["max_tokens"] = escalate_to
            outs.append(item)
        return outs
    finally:
        if not keep:
            el, after = release_and_time(proc, base_gpu, port=cfg["port"])
            for o in outs:                      # 批量：释放是一次的，摊到每条上
                o["elapsed_release"] = el
                o["vram_after_release"] = after
            for o in outs:
                o["vram_after_release"] = after
            guards.assert_gpu_released(base_gpu, pid=proc.pid, port=cfg["port"])
            guards.assert_no_orphan_servers()


def run_lease(engine, image_path, keep=False, max_tokens=None, prompt=None,
              return_payload=False, escalate_to=None, system=None):
    """完整跑一次"起服务→识别→退显存"。返回 dict 或抛异常。

    escalate_to：`finish=length` 时同会话抬到该上限重发一次（密集整图专用）。
    返回：{"engine","text","fingerprint","elapsed_load","elapsed_ocr",
          "elapsed_release","vram_baseline","vram_peak","vram_after_release"}
    """
    cfg = engines.get(engine)
    engines.check_config(cfg)
    base = "http://127.0.0.1:%d" % cfg["port"]
    if engines.port_in_use(cfg["port"]):
        raise RuntimeError("端口 %d 已被占用（可能有残留服务或并发冲突）" % cfg["port"])

    base_gpu = gpu_used()
    # 容量先算：图像 token + 输出装不进 ctx 就别起服务（方案 §7.5：请求前 fail）
    # 历史事故：ctx=4096 时图像 token 先吃光上下文，输出只剩 13 字符（finish=length）
    decode_lock.assert_capacity_by_path(image_path, max_tokens or cfg["max_tokens"])

    fp = engine_fingerprint(engine, model_path=cfg["model"],
                            prompt=prompt or cfg.get("prompt"))
    log = os.path.join(ROOT, "runtime", "%s_server.log" % engine)
    proc = subprocess.Popen(engines.server_args(cfg),
                            stdout=open(log, "w"), stderr=subprocess.STDOUT,
                            env=_no_proxy_env())
    result = {}
    try:
        t_load = wait_ready(base, proc)
        peak = gpu_used()

        img_b64 = base64.b64encode(open(image_path, "rb").read()).decode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        last_payload = {}

        def _call(mt):
            payload = engines.request_payload(cfg, img_b64, prompt=prompt, max_tokens=mt,
                                              system=system)
            req = urllib.request.Request(base + "/v1/chat/completions",
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
            t_one = time.time()
            with opener.open(req, timeout=900) as r:
                o = json.load(r)
            return o, time.time() - t_one, payload

        out, used, last_payload = _call(max_tokens)
        choice = out["choices"][0]
        escalated_from = None
        if escalate_to and choice.get("finish_reason") == "length" \
                and (max_tokens or cfg["max_tokens"]) < escalate_to:
            decode_lock.assert_capacity_by_path(image_path, escalate_to)
            escalated_from = max_tokens or cfg["max_tokens"]
            out, used2, last_payload = _call(escalate_to)
            choice = out["choices"][0]
            used += used2
        text = choice["message"]["content"]
        finish = choice.get("finish_reason")
        result = {
            "engine": engine,
            "text": text,
            "usage": out.get("usage") or {},   # prompt_tokens 用来校准容量估算
            # 截断检测：finish=length 说明输出被上限砍断，内容不完整（不可当完整证据）
            "finish_reason": finish,
            "truncated": (finish == "length"),
            "fingerprint": fp,
            "elapsed_load": round(t_load, 1),
            "elapsed_ocr": round(used, 1),
            "vram_baseline": base_gpu,
            "vram_peak": peak,
        }
        if escalated_from:
            result["escalated_from"] = escalated_from
            result["max_tokens"] = escalate_to
        if return_payload:
            result["payload"] = last_payload
        return result
    finally:
        if not keep:
            el, after = release_and_time(proc, base_gpu, port=cfg["port"])
            result["elapsed_release"] = el
            result["vram_after_release"] = after
            # G8：按进程/端口判（总显存受同机其他项目干扰，不能当判据）
            guards.assert_gpu_released(base_gpu, pid=proc.pid, port=cfg["port"])
            guards.assert_no_orphan_servers()
