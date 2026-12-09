# -*- coding: utf-8 -*-
"""kb_probe — 探测一台机器上有没有「专业知识库」服务，以及它是什么形态。

为什么要先探形态
----------------
"知识库"至少有四种完全不同的东西，接法互不兼容：

| 形态 | 探测点 | 能给我们什么 |
|---|---|---|
| 本地 LLM（Ollama / llama.cpp / LM Studio） | 11434 / 8080 / 1234 | 检索与总结（**线索，不是依据**） |
| 文档问答（AnythingLLM / Dify / Open WebUI） | 3001 / 5001 / 3000 | 带引用的原文片段 |
| 共享目录（SMB / WebDAV） | 445 / 80 | 手册原件（最可信） |
| CAD 本地帮助（NX/CATIA/SolidWorks） | 本机文件系统 | 厂商文档（要人翻） |

**不扫网段**。只探你给的地址，避免把"发现邻机"变成越界行为。

用法：
    python scripts/kb_probe.py --host 192.168.8.x
    python scripts/kb_probe.py --host 192.168.8.x --port 11434 --port 8080

输出：
    活着的服务 + 它自报的模型/知识库清单 → out/kb_probe.json
"""

import argparse
import io
import json
import os
import socket
import sys
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# (名字, 端口, 路径, 期望形态, 怎么解读响应)
PROBES = [
    ("ollama", 11434, "/api/tags", "本地 LLM", "models[].name"),
    ("llama.cpp", 8080, "/v1/models", "本地 LLM", "data[].id"),
    ("lmstudio", 1234, "/v1/models", "本地 LLM", "data[].id"),
    ("open-webui", 3000, "/api/config", "文档问答", "-"),
    ("anythingllm", 3001, "/api/v1/auth", "文档问答", "-"),
    ("dify", 5001, "/console/api/setup", "文档问答", "-"),
    ("http", 80, "/", "可能是网盘/文档站", "-"),
]


def _get(url, timeout=3):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(req, timeout=timeout) as r:
        raw = r.read(65536)
    return r.status, raw


def probe(host, ports=None):
    out = []
    for name, port, path, kind, how in PROBES:
        if ports and port not in ports:
            continue
        url = "http://%s:%d%s" % (host, port, path)
        rec = {"name": name, "port": port, "kind": kind, "url": url}
        try:
            status, raw = _get(url)
            rec["status"] = status
            text = raw.decode("utf-8", "replace")
            try:
                data = json.loads(text)
            except ValueError:
                data = None
            rec["alive"] = True
            # 尽量把"它有什么"读出来，而不是只说"端口开着"
            if name == "ollama" and isinstance(data, dict):
                rec["models"] = [m.get("name") for m in data.get("models") or []]
            elif isinstance(data, dict) and "data" in data:
                rec["models"] = [m.get("id") for m in data.get("data") or []]
            elif isinstance(data, dict) and "model" in data:
                rec["models"] = [data.get("model")]
            rec["preview"] = text[:200].replace("\n", " ")
        except (urllib.error.URLError, socket.timeout, OSError) as ex:
            rec["alive"] = False
            rec["why"] = "%s: %s" % (type(ex).__name__, ex)
        out.append(rec)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True, help="目标机器地址（IP 或主机名）")
    ap.add_argument("--port", action="append", type=int, default=None,
                    help="只探这些端口（可多次）")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "kb_probe.json"))
    args = ap.parse_args()

    print("探测 %s" % args.host)
    print("=" * 72)
    rows = probe(args.host, set(args.port) if args.port else None)
    alive = [r for r in rows if r.get("alive")]
    for r in rows:
        mark = "✅" if r.get("alive") else "·"
        line = "%s %-12s :%-5d %-16s" % (mark, r["name"], r["port"], r["kind"])
        if r.get("alive"):
            ms = r.get("models")
            line += ("模型/条目 %d 个 %s" % (len(ms), ms[:4])) if ms else "已响应"
        print(line)

    print("=" * 72)
    if not alive:
        print("结论：❌ 没有任何已知服务响应。")
        print("  可能原因：地址不对 / 服务只听 localhost（--host 127.0.0.1 才算） / 防火墙 /")
        print("  或者知识库是**共享目录或本机文档**而不是服务（那就用文件路径给我，别用这个脚本）。")
        code = 1
    else:
        print("结论：✅ 发现 %d 个服务。" % len(alive))
        kinds = sorted({r["kind"] for r in alive})
        print("  形态：%s" % "、".join(kinds))
        print("  下一步（关键）：**不要把它当判据用**。")
        print("  LLM/文档问答给的是线索，要落到『哪本书、第几章、第几页、原文怎么写的』")
        print("  才算依据。落到 docs/kb/*.md 依据卡里，再由 kb_lint 检查覆盖率。")
        code = 0

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump({"host": args.host, "probes": rows,
                   "alive": [r["name"] for r in alive]}, f,
                  ensure_ascii=False, indent=1)
    print("报告：%s" % args.json)
    return code


if __name__ == "__main__":
    sys.exit(main())
