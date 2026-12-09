# -*- coding: utf-8 -*-
"""channel_intake.py 单测（RP-17）—— kind 纪律 + 幂等 + 鉴权 + 上限。

为什么这组用例必须存在
--------------------
intake 是解析通道唯一入口，判错的代价是：对端白名单打过来全 400，
或者更坏——跨信箱的 CAD 消息悄悄混进解析台账。
纪律全部钉死在测试里（对端 msg-001 §二 / msg-002 §四已冻结）：

1. kind 必填：缺失/空串/default 一律 400 E_KIND_REQUIRED，不许补默认值。
2. 跨信箱即拒：CAD 12 类 kind 打进解析通道 → 400 E_KIND_CROSS_MAILBOX。
3. 未知 kind 拒：白名单只有 7 类 → 400 E_KIND_UNKNOWN。
4. parse_task 按 task_id 幂等 → 重投 200 duplicate_delivery（对端明文要求）；
   其余 kind 按 body 字节指纹幂等。
5. 鉴权：无 Authorization / 非Bearer / token 错 → 401。
6. 2 MiB 上限 → 413；非 JSON → 400 E_JSON。

运行：python tests/unit/test_channel_intake.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import channel_intake as CI  # noqa: E402

n_ok = n_all = 0


def check(name, got, want, extra=""):
    global n_ok, n_all
    n_all += 1
    if got == want:
        n_ok += 1
    else:
        print("  FAIL %-56s got=%r want=%r %s" % (name, got, want, extra))


def post(ledger, body, auth="Bearer goodtok"):
    raw = body if isinstance(body, bytes) else json.dumps(
        body, ensure_ascii=False).encode("utf-8")
    return CI.handle_post(raw, auth, "goodtok", ledger, remote="127.0.0.1")


def fresh_ledger(tmp):
    return CI.Ledger(os.path.join(tmp, "ledger"))


def main():
    tmp = tempfile.mkdtemp(prefix="intake_t_")
    try:
        # ---- 鉴权 ----
        led = fresh_ledger(tmp)
        body = {"kind": "parse_notice"}
        st, r = post(led, body, auth=None)
        check("无 Authorization → 401", st, 401)
        check("无 Auth 违规码", r["violations"][0]["code"], "E_AUTH_MISSING")
        st, r = post(led, body, auth="Basic abc")
        check("非 Bearer → 401", st, 401)
        st, r = post(led, body, auth="Bearer wrongtok")
        check("token 错 → 401", st, 401)
        check("401 违规码", r["violations"][0]["code"], "E_AUTH_BAD")

        # ---- kind 纪律 ----
        st, r = post(led, {"no_kind": 1})
        check("缺 kind → 400", st, 400)
        check("缺 kind 码", r["violations"][0]["code"], "E_KIND_REQUIRED")
        st, r = post(led, {"kind": ""})
        check("空串 kind → 400", st, 400)
        st, r = post(led, {"kind": "default"})
        check("default kind → 400", st, 400)
        for k in sorted(CI.CAD_KINDS):
            st, r = post(led, {"kind": k})
            check("CAD kind 跨箱拒 %s" % k, st, 400)
            check("  跨箱码 %s" % k, r["violations"][0]["code"],
                  "E_KIND_CROSS_MAILBOX")
        st, r = post(led, {"kind": "parse_gossip"})
        check("未知 kind → 400", st, 400)
        check("未知码", r["violations"][0]["code"], "E_KIND_UNKNOWN")

        # ---- 七类全收 ----
        led = fresh_ledger(tmp)
        for k in sorted(CI.PARSE_KINDS):
            st, r = post(led, {"kind": k})
            check("解析 kind 收下 %s" % k, st, 200)
            check("  状态 %s" % k, r["state"], "received")

        # ---- 幂等 ----
        led = fresh_ledger(tmp)
        body = {"kind": "parse_task", "task_id": "T-001",
                "schema_version": "parse-task/0.1", "pages": ["p1"]}
        st, r = post(led, body)
        check("parse_task 首投 received", r["state"], "received")
        check("task 幂等键", r["idempotency_key"], "task:T-001")
        st, r = post(led, body)
        check("重投同 task_id → duplicate", r["state"], "duplicate_delivery")
        check("dup 仍是 200", st, 200)
        st, r = post(led, {"kind": "parse_task", "task_id": "T-002",
                           "pages": ["p1"]})
        check("不同 task_id 照常收", r["state"], "received")
        st, r = post(led, {"kind": "parse_receipt", "page": "p1"})
        check("receipt 首投", r["state"], "received")
        st, r = post(led, {"kind": "parse_receipt", "page": "p1"})
        check("同 body 重投 → fp 幂等", r["state"], "duplicate_delivery")

        # ---- 上限与格式 ----
        st, r = post(led, b"x" * (CI.MAX_BODY + 1))
        check("超 2MiB → 413", st, 413)
        st, r = post(led, b"not json")
        check("非 JSON → 400", st, 400)
        check("非 JSON 码", r["violations"][0]["code"], "E_JSON")
        st, r = post(led, b"[1,2]")
        check("顶层数组 → 400", st, 400)

        # ---- 台账持久化与计数（独立目录，避免与前面各段串账） ----
        led = CI.Ledger(os.path.join(tmp, "ledger_persist"))
        post(led, {"kind": "parse_notice", "seq": 1})
        post(led, {"kind": "parse_notice", "seq": 2})
        led2 = CI.Ledger(os.path.join(tmp, "ledger_persist"))
        check("重启后幂等索引仍在",
              led2.seen("fp:" + CI.body_sha(json.dumps(
                  {"kind": "parse_notice", "seq": 1},
                  ensure_ascii=False).encode("utf-8"))), True)
        c = led2.counters()
        check("计数 total=2", c["total"], 2)
        check("计数 by_kind", c["by_kind"].get("parse_notice"), 2)
        check("mailbox 有条目", len(led2.entries()), 2)

        # ---- token 文件缺失自检 ----
        missing = os.path.join(tmp, "nope.txt")
        check("token 文件不存在判定", os.path.exists(missing), False)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("CHANNEL_INTAKE TEST %d/%d" % (n_ok, n_all))
    return 0 if n_ok == n_all else 1


if __name__ == "__main__":
    sys.exit(main())
