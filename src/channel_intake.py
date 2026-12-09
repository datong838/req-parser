# -*- coding: utf-8 -*-
"""channel_intake.py —— KB 解析通道 intake（RP-17，2026-12-03）。

为什么这个模块必须独立存在
--------------------------
对端（KB 侧）与 CAD 链路共用一台主机、两套通道。对端验收项明确要求：
**停掉解析 intake 不得影响 CAD 链路**（kb-20261203-msg-001 §一.2）。
所以本模块只依赖标准库、只开 8768、只写 runtime/parse_channel/——
与 CAD 的 serve.py（8765）无任何共享状态，进程级隔离。

kind 纪律（两侧一致，kb-20261203-msg-001 §二 / msg-002 §四已冻结）
- kind 必填，缺省/空串/default 一律拒收（不许猜、不许补默认值）；
- 跨信箱即拒：CAD 的 12 类 kind 出现在解析通道 → 拒收并告警；
- 未知 kind 拒收（解析侧白名单只有 7 类，新增必须两侧先谈）；
- parse_task 按 task_id 幂等（重投同 task_id → duplicate_delivery）；
  其余 kind 按 body 字节指纹幂等（与对端 CAD 通道同口径）。

响应码语义（对端 parse 侧同款，我方对齐）：
  200 received / 200 duplicate_delivery / 400 REJECTED+violations[] / 401 / 413

运行：python scripts/parse_intake.py --port 8768
自测：python tests/unit/test_channel_intake.py
"""
import hashlib
import json
import os
import threading
import time

# ---- kind 清单（冻结，改动必须两侧先谈并同步改本表+对端规格） ----

CAD_KINDS = frozenset({
    "job", "duplicate_delivery", "delivery_proof", "answer", "question",
    "package", "clarify", "ask", "accept", "outgoing_note", "notice",
    "correction",
})

PARSE_KINDS = frozenset({
    "parse_task",        # 他→我 投料任务（必带 schema_version+task_id+pages[]）
    "parse_result",      # 我→他 页级交付（page-envelope/0.1）
    "parse_receipt",     # 他→我 页级回执（高频，可自动重投）
    "parse_batch_receipt",  # 他→我 批次级回执（低频，必指回页+item_id）
    "parse_feedback",    # 他→我 推翻反馈（必带证据）
    "parse_ack",         # 我→他 收条
    "parse_notice",      # 双向运维通知
})

MAX_BODY = 2 * 1024 * 1024  # 2 MiB，与对端 parse 侧一致


def body_sha(raw_bytes):
    """幂等键：body 字节指纹（不规范化——与对端 CAD 通道同口径）。"""
    return hashlib.sha256(raw_bytes).hexdigest()


def check_kind(kind):
    """kind 纪律硬判。返回 violations 列表（空 = 通过）。"""
    v = []
    if not isinstance(kind, str) or kind.strip() in ("", "default"):
        v.append({"code": "E_KIND_REQUIRED", "field": "kind",
                  "message": "kind 必填：缺失/空串/default 一律拒收，不许补默认值"})
        return v
    if kind in CAD_KINDS:
        v.append({"code": "E_KIND_CROSS_MAILBOX", "field": "kind",
                  "message": "CAD 侧 kind 出现在解析通道：跨信箱即拒并告警"})
    elif kind not in PARSE_KINDS:
        v.append({"code": "E_KIND_UNKNOWN", "field": "kind",
                  "message": "未知 kind：解析侧白名单仅 7 类，新增须两侧先谈"})
    return v


def check_auth(auth_header, token):
    """Bearer 鉴权。返回 (ok, 违规码或 None)。"""
    if not auth_header:
        return False, "E_AUTH_MISSING"
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0] != "Bearer" or parts[1] != token:
        return False, "E_AUTH_BAD"
    return True, None


def idempotency_key(kind, obj, raw_bytes):
    """parse_task 按 task_id 幂等（对端明文要求）；其余按 body 字节指纹。"""
    if kind == "parse_task" and isinstance(obj, dict):
        tid = obj.get("task_id") or (obj.get("envelope") or {}).get("task_id")
        if tid:
            return "task:" + str(tid)
    return "fp:" + body_sha(raw_bytes)


class Ledger:
    """解析通道台账（独立于 CAD 信箱：不同文件、不同游标）。

    ledger.jsonl 追加只读台账；index.json 是幂等键索引（重启重建自 jsonl）。
    """

    def __init__(self, ledger_dir):
        self.dir = ledger_dir
        os.makedirs(ledger_dir, exist_ok=True)
        self.jsonl = os.path.join(ledger_dir, "ledger.jsonl")
        self.index_path = os.path.join(ledger_dir, "index.json")
        self._lock = threading.Lock()
        self._seen = {}
        self._load_index()

    def _load_index(self):
        if os.path.exists(self.index_path):
            try:
                with open(self.index_path, encoding="utf-8") as f:
                    self._seen = json.load(f)
            except Exception:
                self._seen = {}
        # 兜底：从 jsonl 重建（index 损坏/缺失时）
        if not self._seen and os.path.exists(self.jsonl):
            for line in open(self.jsonl, encoding="utf-8"):
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                k = e.get("idempotency_key")
                if k:
                    self._seen[k] = e.get("ts")

    def seen(self, key):
        with self._lock:
            return key in self._seen

    def append(self, kind, key, raw_bytes, remote, note=""):
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 "kind": kind,
                 "idempotency_key": key,
                 "body_sha256": hashlib.sha256(raw_bytes).hexdigest(),
                 "body_len": len(raw_bytes),
                 "remote": remote,
                 "note": note}
        with self._lock:
            with open(self.jsonl, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._seen[key] = entry["ts"]
            tmp = self.index_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._seen, f, ensure_ascii=False)
            os.replace(tmp, self.index_path)
        return entry

    def entries(self, limit=200):
        if not os.path.exists(self.jsonl):
            return []
        rows = open(self.jsonl, encoding="utf-8").read().splitlines()
        out = []
        for line in rows[-limit:]:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out

    def counters(self):
        rows = self.entries(limit=10 ** 6)
        by_kind = {}
        for r in rows:
            by_kind[r.get("kind")] = by_kind.get(r.get("kind"), 0) + 1
        return {"total": len(rows), "by_kind": by_kind,
                "distinct_keys": len(self._seen)}


def handle_post(body_bytes, auth_header, token, ledger, remote=""):
    """POST /v1/parse/inbound 的纯函数核（单测直接打这里，不起 socket）。

    返回 (http_status, response_dict)。
    """
    # 1. 鉴权
    ok, code = check_auth(auth_header, token)
    if not ok:
        return 401, {"state": "UNAUTHORIZED", "violations": [{"code": code}]}

    # 2. 大小
    if len(body_bytes) > MAX_BODY:
        return 413, {"state": "TOO_LARGE",
                     "message": "单次上限 2 MiB，请拆页/压缩后重投"}

    # 3. JSON
    try:
        obj = json.loads(body_bytes.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("top-level must be object")
    except Exception as e:
        return 400, {"state": "REJECTED", "violations": [
            {"code": "E_JSON", "field": "body",
             "message": "body 必须是 UTF-8 JSON 对象: %s" % str(e)[:80]}]}

    # 4. kind 纪律
    violations = check_kind(obj.get("kind"))
    if violations:
        return 400, {"state": "REJECTED", "violations": violations}

    # 5. 幂等
    kind = obj["kind"]
    key = idempotency_key(kind, obj, body_bytes)
    if ledger.seen(key):
        return 200, {"state": "duplicate_delivery",
                     "idempotency_key": key,
                     "message": "幂等命中，不算错、不要重试"}

    # 6. 收下
    entry = ledger.append(kind, key, body_bytes, remote)
    return 200, {"state": "received", "kind": kind,
                 "idempotency_key": key,
                 "ts": entry["ts"]}
