# -*- coding: utf-8 -*-
"""l1_svc.py — L1（PaddleOCR/CPU）批次常驻服务。

为什么是"常驻"而不是"每页起一次"
--------------------------------
实测（2026-12-02）：**装载只要 2.2s**，单页推理 86~134s。所以常驻省的不是那 2 秒，
真正省的是"每页重复初始化 + worker 冷启动"，并且让 N 个 worker 保持热态，
批量吞吐才上得去。**它不占显存**，与 GPU 的串行租约零冲突，可以独立常驻。

能力优先（本服务不改任何识别参数）
--------------------------------
不降 dpi、不改 `limit_side_len`、不动 det/rec 阈值 —— 提速只靠"并行 + 线程配比"，
并用 token 指纹（`bench_l1.py`）验证提速前后逐条一致。

用法
----
  python scripts/l1_svc.py serve --workers 4 --threads 8 --idle-exit 300
  python scripts/l1_svc.py ocr "path/a.png" "path/b.png"
  python scripts/l1_svc.py health

空闲退出：默认 300s 无请求即整体退出（连同 worker），避免长期占内存。
"""
import argparse
import json
import multiprocessing as mp
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

DEFAULT_PORT = 8214          # 8211/8212/8213 是 GPU 引擎，L1 单独占一个

_POOL = None
_STATE = {"workers": 0, "done": 0, "last": time.time(), "started": time.time()}


def _init_worker(threads):
    if threads:
        os.environ["OCR_THREADS"] = str(threads)
    import ocr_l1
    ocr_l1._engine("en")     # 预热：把 2.2s 装载成本放在启动期，不摊到首帧


def _ocr_one(path):
    import ocr_l1
    t0 = time.time()
    toks = ocr_l1.run(path)
    # numpy 标量不能直接进 JSON，统一转原生类型
    return {"tokens": [{"text": t.get("text", ""),
                        "bbox": [round(float(v), 1) for v in (t.get("bbox") or [])],
                        "conf": float(t.get("conf") or 0.0),
                        "page": t.get("page", 1)} for t in toks],
            "sec": round(time.time() - t0, 1)}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):        # 静音：服务日志不刷屏
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/health"):
            # 注意：健康检查**不算活跃**，否则监控探针会把空闲退出永久顶住
            return self._send(200, {"ok": True, "workers": _STATE["workers"],
                                    "done": _STATE["done"],
                                    "idle_s": round(time.time() - _STATE["last"], 1),
                                    "uptime_s": round(time.time() - _STATE["started"], 1),
                                    "pid": os.getpid()})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.startswith("/ocr"):
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(n) or b"{}")
            paths = req.get("images") or ([req["image"]] if req.get("image") else [])
            if not paths:
                return self._send(400, {"error": "缺 images"})
            missing = [p for p in paths if not os.path.exists(p)]
            if missing:
                return self._send(400, {"error": "文件不存在", "paths": missing})
            t0 = time.time()
            outs = _POOL.map(_ocr_one, paths)
            _STATE["last"] = time.time()
            _STATE["done"] += len(paths)
            self._send(200, {"results": outs, "wall_s": round(time.time() - t0, 1)})
        except Exception as e:                       # noqa: BLE001
            self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})


def _idle_watchdog(server, idle_exit):
    """空闲超时即整体退出：L1 不占显存，但白占几 GB 内存也没意义。"""
    while True:
        time.sleep(5)
        idle = time.time() - _STATE["last"]
        if idle >= idle_exit:
            print("[l1_svc] 空闲 %.0fs ≥ %ds，退出" % (idle, idle_exit), flush=True)
            server.shutdown()
            return


def serve(workers, threads, idle_exit, port):
    global _POOL
    ctx = mp.get_context("spawn")
    _POOL = ctx.Pool(processes=workers, initializer=_init_worker, initargs=(threads,))
    # 预热：让每个 worker 真正装载完再对外服务（首帧不带装载成本）
    _POOL.map(_init_worker_noop, list(range(workers)))
    _STATE["workers"] = workers
    _STATE["last"] = time.time()

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=_idle_watchdog, args=(srv, idle_exit), daemon=True).start()
    print("[l1_svc] 就绪 http://127.0.0.1:%d workers=%d threads=%s idle_exit=%ds"
          % (port, workers, threads, idle_exit), flush=True)
    try:
        srv.serve_forever()
    finally:
        _POOL.terminate()
        _POOL.join()
        print("[l1_svc] 已退出，worker 全部回收", flush=True)


def _init_worker_noop(_):
    """只为了让每个 worker 走一次 initializer 的预热（装载模型）。"""
    import ocr_l1
    return bool(ocr_l1._engine("en"))


def _post(url, obj):
    req = urllib.request.Request(url, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=3600) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    # 默认 6：实测吞吐拐点（4→2.2×、6→2.9×、8→2.9× 不再涨，见 A26 实测表）
    s.add_argument("--workers", type=int, default=min(6, max(2, (os.cpu_count() or 4) // 4)))
    s.add_argument("--threads", type=int, default=8)
    s.add_argument("--idle-exit", type=int, default=300)
    s.add_argument("--port", type=int, default=DEFAULT_PORT)
    c = sub.add_parser("ocr")
    c.add_argument("images", nargs="+")
    c.add_argument("--url", default="http://127.0.0.1:%d" % DEFAULT_PORT)
    h = sub.add_parser("health")
    h.add_argument("--url", default="http://127.0.0.1:%d" % DEFAULT_PORT)
    a = ap.parse_args()

    if a.cmd == "serve":
        return serve(a.workers, a.threads, a.idle_exit, a.port)
    if a.cmd == "health":
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(a.url + "/health", timeout=10) as r:
            print(r.read().decode())
        return 0
    out = _post(a.url + "/ocr", {"images": [os.path.abspath(p) for p in a.images]})
    for p, r in zip(a.images, out["results"]):
        print("%-52s %3d tokens / %ss" % (os.path.basename(p)[:52], len(r["tokens"]), r["sec"]))
    print("总墙钟 %ss" % out["wall_s"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
