# -*- coding: utf-8 -*-
"""parse_intake.py —— 解析通道 intake 启动器（RP-17）。

8768 独立进程：与 CAD serve.py（8765）无共享状态——杀本进程不影响 CAD。
端点：
  POST /v1/parse/inbound   单入口按 kind 分流（parse_task/receipt/batch_receipt/feedback/notice）
  GET  /v1/parse/health    探活 + 计数
  GET  /v1/parse/mailbox   台账最近条目（对端可拉取核对）
  GET  /v1/parse/stats     计数明细

首次运行先生成 token：
  python scripts/parse_intake.py --gen-token
"""
import argparse
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import channel_intake as CI  # noqa: E402

DEFAULT_LEDGER = os.path.join(ROOT, "runtime", "parse_channel")
DEFAULT_TOKEN = os.path.join(DEFAULT_LEDGER, "token_inbound.txt")


def gen_token(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tok = os.urandom(24).hex()
    with open(path, "w", encoding="utf-8") as f:
        f.write(tok)
    print("token 已写入:", path)
    print("（经收件包通道推给对端时，覆盖信写 sha256:",
          __import__("hashlib").sha256(tok.encode()).hexdigest()[:16], "…）")


def make_handler(token, ledger):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/v1/parse/inbound":
                return self._send(404, {"state": "NOT_FOUND",
                                        "message": "解析通道唯一入口是 /v1/parse/inbound"})
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            code, resp = CI.handle_post(
                raw, self.headers.get("Authorization"), token, ledger,
                remote=self.client_address[0])
            self._send(code, resp)

        def do_GET(self):
            if self.path == "/v1/parse/health":
                return self._send(200, {"ok": True,
                                        "service": "parse-intake",
                                        "port": self.server.server_address[1],
                                        "counters": ledger.counters()})
            if self.path == "/v1/parse/stats":
                return self._send(200, ledger.counters())
            if self.path == "/v1/parse/mailbox":
                return self._send(200, {"count": len(ledger.entries()),
                                        "entries": ledger.entries()})
            return self._send(404, {"state": "NOT_FOUND"})

        def log_message(self, fmt, *args):
            # 独立日志行：时间 + 客户端 + 请求行（与 CAD serve_lan.log 分开）
            line = "%s %s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   self.client_address[0], fmt % args)
            with open(os.path.join(ledger.dir, "intake.log"),
                      "a", encoding="utf-8") as f:
                f.write(line)

    return Handler


def main():
    ap = argparse.ArgumentParser(description="解析通道 intake（8768 独立进程）")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8768)
    ap.add_argument("--token-file", default=DEFAULT_TOKEN)
    ap.add_argument("--ledger-dir", default=DEFAULT_LEDGER)
    ap.add_argument("--gen-token", action="store_true",
                    help="生成 token 到 token-file 后退出")
    a = ap.parse_args()

    if a.gen_token:
        return gen_token(a.token_file)

    if not os.path.exists(a.token_file):
        print("!! token 文件不存在：%s\n   先跑: python scripts/parse_intake.py --gen-token" % a.token_file)
        return 2
    token = open(a.token_file, encoding="utf-8").read().strip()
    ledger = CI.Ledger(a.ledger_dir)

    srv = ThreadingHTTPServer((a.host, a.port), make_handler(token, ledger))
    print("parse-intake 监听 %s:%d ｜ 台账 %s ｜ CAD 链路不受本进程影响"
          % (a.host, a.port, a.ledger_dir))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
