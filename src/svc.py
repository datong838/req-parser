# -*- coding: utf-8 -*-
"""svc.py — 推理服务的**生命周期**管理（起、停、查、体检）。

与 gpu_lease.py 的分工（这两个常被混淆，先说清楚）：

| | gpu_lease | svc |
|---|---|---|
| 粒度 | 一次请求 | 一个引擎的常驻进程 |
| 生命周期 | 函数返回即退（finally 里 terminate） | 跨命令存活，靠 `state/svc/*.json` 记账 |
| 适用 | 生产链路 / 批量 / 回归 | 交互调试、连续试图、留出集盲测 |
| 显存纪律 | 由 `guards.assert_gpu_released` 强制 | 由 `svc down` + `assert_gpu_released` 强制 |

**为什么要有 svc**：gpu_lease 每请求重载模型（L2 2.5s / L3 2.5s），单页试图时
光加载就占了 40%；但**常驻**会破坏 G8「用完即退」，一旦忘关就占着 5G 显存，
后续 gpu_lease 直接报「端口被占用」。折中：svc 允许常驻，但
① 必须显式 `down`，② pid 落盘可追溯，③ `down` 时校验显存真的回落，
④ `svc status` 一眼能看出「有服务没关」。

配置来源：**不在这里定义任何模型/端口**。一切读 `engines.ENGINES`。
本模块只回答四个问题：起没起？占多少显存？文件齐不齐？怎么关干净？
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import engines   # noqa: E402
import guards    # noqa: E402

STATE_DIR = os.path.join(ROOT, "state", "svc")
LOG_DIR = os.path.join(ROOT, "runtime")


# ---------- 记账（pid 文件） ----------

def _state_path(engine):
    return os.path.join(STATE_DIR, "%s.json" % engine)


def _read_state(engine):
    p = _state_path(engine)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_state(engine, rec):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(_state_path(engine), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=2)


def _clear_state(engine):
    p = _state_path(engine)
    if os.path.exists(p):
        os.remove(p)


# ---------- 进程探测 ----------

def _run_text(args, timeout=20):
    """跑外部命令并**容错解码**。

    坑（2026-12-02 实测）：中文 Windows 下 `netstat -ano` 输出是 GBK，
    `text=True` 会按 UTF-8 解，抛 UnicodeDecodeError → 子线程吞掉异常 →
    stdout 变 None → 上层报 'NoneType' has no attribute 'splitlines'。
    这类"编码炸在子线程、崩在别处"的失败极难定位，所以统一在这里兜住。
    """
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout)
    except Exception:
        return ""
    raw = p.stdout or b""
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def pid_alive(pid):
    """Windows 无 os.kill(pid,0) 的可靠语义，用 tasklist 精确问。"""
    if not pid:
        return False
    out = _run_text(["tasklist", "/FI", "PID eq %d" % int(pid)], timeout=10)
    return str(pid) in out


def port_owner(port):
    """谁占着端口 → pid（找不到返回 None）。"""
    out = _run_text(["netstat", "-ano"], timeout=20)
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) < 5 or "LISTENING" not in ln:
            continue
        if parts[1].endswith(":%d" % port):
            try:
                return int(parts[-1])
            except ValueError:
                return None
    return None


def _wait_health(base, pid, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pid and not pid_alive(pid):
            raise RuntimeError("服务进程已退出（pid=%s）" % pid)
        try:
            with urllib.request.urlopen(base + "/health", timeout=3) as r:
                if json.load(r).get("status") == "ok":
                    return round(time.time() - t0, 1)
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("服务 %ds 未就绪：%s" % (timeout, base))


def _no_proxy_env():
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env.pop(k, None)
    return env


# ---------- 清单 ----------

def registry():
    """可常驻的服务清单（进程内的 paddle_l1 不算服务，单列在 doctor 里）。"""
    out = []
    for name, cfg in sorted(engines.ENGINES.items()):
        if cfg.get("kind") != "vlm":
            continue
        out.append({
            "engine": name,
            "port": cfg["port"],
            "server": cfg["server"],
            "model": cfg["model"],
            "mmproj": cfg["mmproj"],
            "ctx": cfg.get("ctx"),
        })
    return out


def status():
    """每个引擎的实况：文件齐否 / 端口谁占 / pid 记账是否一致。"""
    rows = []
    for r in registry():
        st = _read_state(r["engine"])
        owner = port_owner(r["port"])
        missing = [k for k in ("server", "model", "mmproj")
                   if not os.path.exists(r[k])]
        # 记账与实况的一致性检查：这三类偏差都会导致"以为关了其实没关"或反之
        if owner and not st:
            consistency = "端口被占但无记账（野进程）"
        elif owner and st and owner != st.get("pid"):
            consistency = "记账 pid=%s ≠ 实占 pid=%s" % (st.get("pid"), owner)
        elif not owner and st:
            consistency = "有记账但端口无监听（记账过期）"
        else:
            consistency = "ok"
        rows.append(dict(r, missing=missing, listening=bool(owner),
                         pid=owner, recorded=(st or {}).get("pid"),
                         uptime=(round(time.time() - st["started_at"], 1)
                                 if st and st.get("started_at") else None),
                         consistency=consistency))
    return rows


def gpu_mib():
    try:
        return guards.gpu_used_mib()
    except Exception:
        return None


# ---------- 起停 ----------

def up(engine, timeout=180):
    """后台起一个常驻服务。已起则直接返回（幂等）。"""
    cfg = engines.get(engine)
    if cfg.get("kind") != "vlm":
        raise ValueError("引擎 %s 不是可常驻服务（kind=%s）" % (engine, cfg.get("kind")))
    engines.check_config(cfg)                 # 文件齐 + 温度=0 + ctx 焊死
    if engines.port_in_use(cfg["port"]):
        raise RuntimeError("端口 %d 已被占用（先 `svc status` 看是谁）" % cfg["port"])

    os.makedirs(LOG_DIR, exist_ok=True)
    log = os.path.join(LOG_DIR, "%s_svc.log" % engine)
    base_gpu = gpu_mib()
    # DETACHED_PROCESS：CLI 退出后服务继续活（常驻的语义就是这个）
    proc = subprocess.Popen(
        engines.server_args(cfg),
        stdout=open(log, "w"), stderr=subprocess.STDOUT,
        env=_no_proxy_env(),
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
    )
    base = "http://127.0.0.1:%d" % cfg["port"]
    try:
        load = _wait_health(base, proc.pid, timeout)
    except Exception:
        _force_kill(proc.pid)
        raise
    peak = gpu_mib()
    _write_state(engine, {
        "engine": engine, "pid": proc.pid, "port": cfg["port"],
        "started_at": time.time(), "load_s": load,
        "vram_baseline": base_gpu, "vram_peak": peak,
        "model": os.path.basename(cfg["model"]),
        "server": os.path.basename(os.path.dirname(cfg["server"])),
        "log": log,
    })
    return {"engine": engine, "pid": proc.pid, "port": cfg["port"],
            "load_s": load, "vram_mib": peak, "log": log}


def _force_kill(pid):
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(int(pid))],
                       capture_output=True, timeout=20)
    except Exception:
        pass


def down(engine=None, keep_vram_check=True):
    """关服务并**验证显存回落**。engine=None = 全关。

    为什么不用 taskkill 就算完：DETACHED_PROCESS 起的进程可能留下子进程，
    llama-server 被杀后驱动回收显存有延迟。`assert_gpu_released` 是唯一的
    "真的退干净了"的证据，不是打印自检。
    """
    targets = [engine] if engine else [r["engine"] for r in registry()]
    # 基线必须**在清账之前**收集：清完 _read_state 就没了，后面的显存断言会
    # 静默拿不到 ref → 永远不校验（"看起来做了"的典型）
    baselines = {}
    for n in targets:
        v = (_read_state(n) or {}).get("vram_baseline")
        if v is not None:
            baselines[n] = v
    out = []
    for name in targets:
        cfg = engines.get(name)
        st = _read_state(name)
        listening = port_owner(cfg["port"])
        pid = listening or (st or {}).get("pid")
        if not pid:
            _clear_state(name)
            out.append({"engine": name, "action": "not_running"})
            continue
        if not listening:
            # 端口已无监听、只剩记账（跨命令被宿主回收后的常态）。
            # **不能报 "killed"** —— 那会让日志显示"杀了一个进程"而实际没杀，
            # 下次排障会去查一个不存在的进程。
            _clear_state(name)
            out.append({"engine": name, "action": "stale_state_cleared",
                        "pid": pid})
            continue
        _force_kill(pid)
        # 等端口真的释放（kill 是异步的）
        for _ in range(30):
            if not engines.port_in_use(cfg["port"]):
                break
            time.sleep(0.5)
        _clear_state(name)
        out.append({"engine": name, "action": "killed", "pid": pid})

    if keep_vram_check and any(o["action"] == "killed" for o in out):
        time.sleep(3)
        guards.assert_no_orphan_servers()
        # 有 baseline 才校验；没有（服务非本模块起的）只查残留进程
        if baselines:
            guards.assert_gpu_released(min(baselines.values()))
    return out


# ---------- 会话式运行（本环境的正确用法） ----------

# 本环境的实测约束（2026-12-02，两次对照）：
#   同一 shell 命令内 `up` → 3s 后 /health 仍 ok；
#   跨命令边界再查 → 端口无监听、连接被拒。
# 原因是执行沙箱在命令结束时回收整个进程树（含 DETACHED_PROCESS 子进程）。
# **这不是 bug，是环境事实**：所以不假装常驻可用，改为提供 `run()` ——
# 一条命令内完成"起 → 跑 → 关 + 校验显存"，既拿到批量收益，又不违反 G8。

def run_batch(engine, images, prompt_key=None, prompt=None, max_tokens=None):
    """单命令内：起服务 → 跑一批图 → 关服务 → 校验显存回落。

    prompt_key: 按引擎的 prompts 表取任务（如 TeleOCR 的 table/text/layout）。
                这是**唯一正确的切换方式**——自写 prompt 会让模型走错分支
                （实测：自造 "convert to markdown" → 输出 <box:> 版面串）。
    返回 [{image, text, structured, elapsed_ocr, finish_reason, truncated}]
    """
    import gpu_lease
    import vlm_parse

    cfg = engines.get(engine)
    if prompt_key:
        table = cfg.get("prompts") or {}
        if prompt_key not in table:
            raise KeyError("引擎 %s 无任务 %r（可用: %s）"
                           % (engine, prompt_key, sorted(table)))
        prompt = table[prompt_key]

    reqs = [{"image": p, "prompt": prompt, "max_tokens": max_tokens}
            for p in images]
    outs = gpu_lease.run_batch(engine, reqs)
    result = []
    for path, o in zip(images, outs):
        item = {"image": path, "engine": engine,
                "elapsed_ocr": o.get("elapsed_ocr"),
                "finish_reason": o.get("finish_reason"),
                "truncated": o.get("truncated"),
                "text": o["text"], "structured": None}
        # TeleOCR 的产出既可能是表格也可能不是，统一走 structured 让它自己判
        if engine == "teleocr_l3":
            item["structured"] = vlm_parse.structured(o["text"])
        result.append(item)
    return result


# ---------- 体检 ----------

def doctor():
    """回答「这台机器现在能不能跑」，逐项给可执行的下一步。

    检查顺序按"错在哪一层"排：二进制 → 权重 → 依赖 → 端口 → 显存。
    前一层挂了后面的结论没有意义，所以 **遇到 missing 就标 blocking**。
    """
    checks = []

    # 1. 二进制
    for label, path in (("llama-server(原版)", engines.LLAMACPP_STOCK),
                        ("llama-server(补丁版)", engines.LLAMACPP_PATCHED)):
        ok = os.path.exists(path)
        checks.append({"item": label, "ok": ok, "path": path,
                       "fix": "" if ok else "runtime/ 缺二进制，见 docs/02-执行/服务与模型管理.md"})

    # 2. 每个引擎的文件三件套
    for r in registry():
        for k in ("model", "mmproj"):
            ok = os.path.exists(r[k])
            checks.append({"item": "%s.%s" % (r["engine"], k), "ok": ok,
                           "path": r[k],
                           "fix": "" if ok else "权重缺失，先补权重再谈起服务"})

    # 3. Python 依赖（文档说装了不算）
    # 2026-12-02 纠正：L2-b 改走 GGUF+mmproj 后，torch/transformers/autoawq
    # **不再是前置**。旧判据把它们列为必需，导致 doctor 长期 11/14 假红，
    # 真正的缺口（L2-b 权重没下）反而被淹没在三个无关 ❌ 里。
    # 判据必须跟着技术路线走，否则"体检红"就失去意义。
    import importlib.metadata as md
    want = {"paddleocr": "L1", "paddlepaddle": "L1", "onnxruntime": "bge-m3",
            "pymupdf": "渲染"}
    for pkg, why in want.items():
        try:
            v = md.version(pkg)
            ok = True
        except Exception:
            v, ok = None, False
        checks.append({"item": "pkg:%s" % pkg, "ok": ok, "path": v or "-",
                       "fix": "" if ok else "缺（用于 %s）" % why})

    # 3b. L2-b 的 GGUF 技术路线前置：llama-server 必须支持 qwen2vl/mmproj。
    # 这不是 python 包，是二进制能力——用 --help 里有没有 --mmproj 判定，
    # 避免"装了 torch 却仍跑不起来"的误判。
    try:
        p = subprocess.run([engines.LLAMACPP_STOCK, "--help"],
                           capture_output=True, timeout=15)
        hp = (p.stdout or b"").decode("utf-8", "ignore") + \
             (p.stderr or b"").decode("utf-8", "ignore")
    except Exception:
        hp = ""
    ok = "--mmproj" in hp
    checks.append({"item": "llama-server:mmproj(VL 能力)", "ok": ok,
                   "path": "原版二进制" if ok else "-",
                   "fix": "" if ok else "原版 llama-server 不支持 --mmproj，检查 runtime/llamacpp/"})

    # 4. 端口 / 记账一致性
    for row in status():
        if row["consistency"] != "ok":
            checks.append({"item": "port:%s" % row["engine"], "ok": False,
                           "path": row["consistency"],
                           "fix": "python scripts/svc.py down"})

    # 5. GPU
    g = gpu_mib()
    checks.append({"item": "gpu", "ok": g is not None, "path": "%s MiB" % g,
                   "fix": "" if g is not None else "nvidia-smi 不可用"})
    return checks


if __name__ == "__main__":
    print(json.dumps([r for r in status()], ensure_ascii=False, indent=2))
