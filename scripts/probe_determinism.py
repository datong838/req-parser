# -*- coding: utf-8 -*-
"""probe_determinism.py — 实测各层"同输入两次是否同输出"（回答"会不会重复执行结果不同"）。

分三层测：
  L1 PaddleOCR  ：CPU 前向，无采样 → 期望确定
  L2 HunyuanOCR ：VLM 生成，强制 temp=0/top_k=1/seed=42 → 测是否仍抖动
  M6 三票互证   ：纯规则 → 期望完全确定（用合成数据，不依赖模型）

用法：
  python scripts/probe_determinism.py [--skip-l2]
"""
import hashlib
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from engine_policy import compare_runs  # noqa: E402

IMG = os.path.join(ROOT, "tests", "artifacts", "t4_p1_300dpi.png")


def probe_l1(n=2):
    import ocr_l1
    runs = [ocr_l1.run(IMG, page=1) for _ in range(n)]
    # 去掉可能的时间戳类字段后比较
    cmp = compare_runs(runs)
    sig = [hashlib.sha256(json.dumps(
        [[t["text"], t["conf"], t["bbox"]] for t in r], ensure_ascii=False
    ).encode()).hexdigest()[:12] for r in runs]
    return {"layer": "L1_paddle", "runs": n, "counts": [len(r) for r in runs],
            "signatures": sig, **cmp}


def probe_l2(n=2):
    """L2 用 hyocr_lease 的子进程服务（temp=0 已注入）。"""
    import subprocess
    import time
    import urllib.request

    SERVER = os.path.join(ROOT, "runtime", "llamacpp", "llama-server.exe")
    import settings
    MODEL = settings.ocr_model_path("HunyuanOCR", "gguf", "HunyuanOCR-Q8_0.gguf")
    MMPROJ = settings.ocr_model_path("HunyuanOCR", "gguf",
                                     "mmproj-HunyuanOCR-Q8_0.gguf")
    PORT = 8213
    from engine_policy import DETERMINISTIC_DECODE

    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env.pop(k, None)
    proc = subprocess.Popen(
        [SERVER, "--model", MODEL, "--mmproj", MMPROJ, "--host", "127.0.0.1",
         "--port", str(PORT), "-ngl", "99", "-fa", "on", "--jinja"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    base = "http://127.0.0.1:%d" % PORT
    try:
        t0 = time.time()
        while time.time() - t0 < 180:
            try:
                with urllib.request.urlopen(base + "/health", timeout=3) as r:
                    if json.load(r).get("status") == "ok":
                        break
            except Exception:
                time.sleep(2)
        import base64
        img = base64.b64encode(open(IMG, "rb").read()).decode()
        outs = []
        for _ in range(n):
            payload = {"model": "HYOCR", "max_tokens": 1200,
                       "messages": [{"role": "user", "content": [
                           {"type": "image_url",
                            "image_url": {"url": "data:image/png;base64," + img}},
                           {"type": "text", "text": "OCR:"}]}]}
            payload.update(DETERMINISTIC_DECODE)
            req = urllib.request.Request(base + "/v1/chat/completions",
                                         data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=600) as r:
                outs.append(json.load(r)["choices"][0]["message"]["content"])
        sig = [hashlib.sha256(o.encode()).hexdigest()[:12] for o in outs]
        same = len(set(sig)) == 1
        return {"layer": "L2_hunyuan", "runs": n, "deterministic": same,
                "signatures": sig, "lens": [len(o) for o in outs],
                "diffs": [] if same else ["文本不一致（见 signatures）"]}
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()


def probe_m6(n=3):
    """M6 三票互证：纯规则，用固定合成输入跑 n 次比对（含弃权场景）。"""
    try:
        import crosscheck
    except ImportError:
        return {"layer": "M6_crosscheck", "skipped": "crosscheck 模块尚未实现"}
    payload = {
        "paddle_l1": [
            {"text": "φ48", "conf": 0.99, "bbox": [10, 20, 40, 30], "engine": "paddle_l1"},
            {"text": "160", "conf": 0.95, "bbox": [100, 200, 130, 210], "engine": "paddle_l1"},
        ],
        "hunyuan_l2": [
            {"text": "φ48", "bbox": [10, 20, 40, 30], "engine": "hunyuan_l2"},
            {"text": "16O", "bbox": [100, 200, 130, 210], "engine": "hunyuan_l2"},
        ],
        "teleocr_l3": [],   # 弃权场景也纳入确定性比对
    }
    runs = [crosscheck.fuse(payload, enforce=False) for _ in range(n)]
    sig = [hashlib.sha256(json.dumps(r, ensure_ascii=False, sort_keys=True,
                                     default=str).encode()
                          ).hexdigest()[:12] for r in runs]
    return {"layer": "M6_crosscheck", "runs": n, "deterministic": len(set(sig)) == 1,
            "signatures": sig,
            "statuses": [it["status"] for it in runs[0]["items"]]}


def main():
    skip_l2 = "--skip-l2" in sys.argv
    out = {"l1": probe_l1(), "m6": probe_m6()}
    if not skip_l2:
        out["l2"] = probe_l2()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
