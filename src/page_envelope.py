# -*- coding: utf-8 -*-
"""page_envelope.py —— page-envelope/0.1 组包器与校验器（RP-18 / 2026-12-07 重写）。

为什么重写
----------
2026-12-07 首投暴露契约缺口：msg-001 摘要只给五拒收码 + 顶层两键，
我方“合法页”被 KB 侧 400 拒了 10 类字段（run_id/seq/source/authority/
payload.page/item_id/value/provenance.page…）。对端随后交付契约正本 pkg
kb-20261207-pkg-01：page-envelope.schema.json（draft 2020-12，
sha256 d1ab4b652380…）。**形态以 schema 为唯一判据，md 只作说明。**

本模块按该 schema 逐字段复刻（含 additionalProperties 与 allOf 条件分支），
组包闸本地先判——不许带病出仓。对端校验器另有更细的 code 分派，我方本地
码取其语义即可：关键是"本地红 = 对端必红"，不许本地绿而对端红。

正本在 cad_adapter_agent/runtime/inbox_package/kb-20261207-pkg-01/。
自测：python tests/unit/test_page_envelope.py
"""
import hashlib
import json
import re

SCHEMA = "page-envelope/0.1"
SCHEMA_SHA256 = "d1ab4b652380abfda4e9d9af3d51d27c2f1b55fae9a99db53812ae5607960a3a"

ALLOWED_TOP = frozenset({"envelope", "payload"})
ALLOWED_ENV = frozenset({"run_id", "page_hash", "seq", "source",
                         "status_counts", "confidence", "extras"})
ALLOWED_SOURCE = frozenset({"file", "page", "clearance", "authority"})
ALLOWED_COUNTS = frozenset({"extracted", "need_confirm", "conflict", "missing"})
ALLOWED_PAYLOAD = frozenset({"page", "items", "part_id", "text_requirement"})
ALLOWED_ITEM = frozenset({"item_id", "path", "status", "value",
                          "provenance", "content"})
ALLOWED_PROV = frozenset({"page", "parser_version", "locator",
                          "entity_id", "quote"})

RUN_ID_RE = re.compile(r"^run-[A-Za-z0-9._-]+$")
PAGE_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ITEM_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
PATH_BAD_RE = re.compile(r"^\d+$|\[\d+\]")

STATUSES = ("extracted", "need_confirm", "conflict", "missing")
CLEARANCES = ("internal", "customer_confidential")
AUTHORITIES = ("primary", "supplementary")


class PackError(Exception):
    """组包闸违例。violations 与对端 400 REJECTED 的 violations[] 同构。"""

    def __init__(self, violations):
        self.violations = violations
        super().__init__("REJECTED " + json.dumps(violations, ensure_ascii=False))


def compute_page_hash(raw_page_bytes):
    """page_hash = sha256:<64hex>，哈希**原始页字节**而非渲染图。"""
    if not isinstance(raw_page_bytes, (bytes, bytearray)):
        raise TypeError("raw_page_bytes 必须是字节（原始页，不是清洗后文本/渲染图）")
    return "sha256:" + hashlib.sha256(bytes(raw_page_bytes)).hexdigest()


def _bad(out, code, detail):
    out.append({"code": code, "detail": detail})


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate_page_envelope(body, raw_page_bytes=None):
    """按 schema 全量判定。返回 violations[]（空 = 通过）。

    raw_page_bytes 提供时额外校验 page_hash 与原始页字节一致（我方比 KB 多验
    内容一致性——首投前置闸的意义）。
    """
    v = []

    if not isinstance(body, dict):
        _bad(v, "E_TOP_KEYS", "body 必须是对象")
        return v
    extra = set(body) - ALLOWED_TOP
    if extra:
        _bad(v, "E_TOP_KEYS", "顶层多余键: %s" % sorted(extra))
    if "envelope" not in body or "payload" not in body:
        _bad(v, "E_TOP_KEYS", "顶层必须恰含 envelope+payload")
        return v

    env = body["envelope"]
    pay = body["payload"]
    if not isinstance(env, dict):
        _bad(v, "E_ENVELOPE_FIELDS", "envelope 必须是对象")
        env = {}
    if not isinstance(pay, dict):
        _bad(v, "E_PAYLOAD_PAGE", "payload 必须是对象")
        pay = {}

    # ---------- envelope ----------
    for k in ("run_id", "page_hash", "seq", "source", "status_counts"):
        if k not in env:
            _bad(v, "E_ENVELOPE_FIELDS", "envelope 缺 %s" % k)

    rid = env.get("run_id")
    if not isinstance(rid, str) or not (1 <= len(rid) <= 64) or not RUN_ID_RE.match(rid):
        _bad(v, "E_RUN_ID", "run_id 须 ^run-[A-Za-z0-9._-]+$（1–64），实为 %r" % (rid,))
    ph = env.get("page_hash")
    if not isinstance(ph, str) or not PAGE_HASH_RE.match(ph):
        _bad(v, "E_PAGE_HASH", "page_hash 须 sha256:<64hex>，实为 %r" % (ph,))
    elif raw_page_bytes is not None:
        expect = compute_page_hash(raw_page_bytes)
        if ph != expect:
            _bad(v, "E_PAGE_HASH", "page_hash 与原始页字节不符（报 %s… 应 %s…）"
                 % (ph[:16], expect[:16]))
    seq = env.get("seq")
    if not _is_int(seq) or seq < 1:
        _bad(v, "E_SEQ", "seq 须 ≥1 整数，实为 %r" % (seq,))

    src = env.get("source")
    if not isinstance(src, dict):
        _bad(v, "E_AUTHORITY", "source 必须是对象（含 file/page/clearance/authority）")
    else:
        for k in ALLOWED_SOURCE - set(src):
            _bad(v, "E_ENVELOPE_FIELDS", "source 缺 %s" % k)
        for k in set(src) - ALLOWED_SOURCE:
            _bad(v, "E_ENVELOPE_FIELDS", "source 多余键 %s" % k)
        if not isinstance(src.get("file"), str) or not src["file"]:
            _bad(v, "E_ENVELOPE_FIELDS", "source.file 须非空字符串")
        sp = src.get("page")
        if not _is_int(sp) or sp < 1:
            _bad(v, "E_PAYLOAD_PAGE", "source.page 须 ≥1 整数，实为 %r" % (sp,))
        if src.get("clearance") not in CLEARANCES:
            _bad(v, "E_AUTHORITY", "clearance 须 %s，实为 %r" % (CLEARANCES, src.get("clearance")))
        if src.get("authority") not in AUTHORITIES:
            _bad(v, "E_AUTHORITY", "authority 须 %s，实为 %r" % (AUTHORITIES, src.get("authority")))

    conf = env.get("confidence")
    if conf is not None and (not isinstance(conf, (int, float)) or isinstance(conf, bool)
                             or not (0 <= conf <= 1)):
        _bad(v, "E_VALUE", "envelope.confidence 须 0–1 数值，实为 %r" % (conf,))

    for k in set(env) - ALLOWED_ENV:
        _bad(v, "E_ENVELOPE_FIELDS", "envelope 多余键 %s" % k)

    # ---------- payload ----------
    for k in set(pay) - ALLOWED_PAYLOAD:
        _bad(v, "E_PAYLOAD_PAGE", "payload 多余键 %s" % k)
    pnum = pay.get("page")
    if not _is_int(pnum) or pnum < 1:
        _bad(v, "E_PAYLOAD_PAGE", "payload.page 须 ≥1 整数，实为 %r" % (pnum,))
    if isinstance(src, dict) and pnum is not None and src.get("page") is not None \
            and pnum != src.get("page"):
        _bad(v, "E_PAYLOAD_PAGE", "payload.page(%s) ≠ envelope.source.page(%s)"
             % (pnum, src.get("page")))

    items = pay.get("items")
    if not isinstance(items, list):
        _bad(v, "E_PAYLOAD_PAGE", "payload.items 必须是列表")
        items = []

    counts = {k: 0 for k in ALLOWED_COUNTS}
    seen_ids = set()

    for i, it in enumerate(items):
        ref = "items[%d]" % i
        if not isinstance(it, dict):
            _bad(v, "E_ITEM_ID", "%s 必须是对象" % ref)
            continue
        for k in set(it) - ALLOWED_ITEM:
            _bad(v, "E_ITEM_ID", "%s 多余键 %s" % (ref, k))

        iid = it.get("item_id")
        if not isinstance(iid, str) or not ITEM_ID_RE.match(iid):
            _bad(v, "E_ITEM_ID", "%s.item_id 非法: %r（须 ^[a-z][a-z0-9_]{1,31}$）" % (ref, iid))
        elif iid in seen_ids:
            _bad(v, "E_ITEM_ID", "%s.item_id 页内重复: %s" % (ref, iid))
        else:
            seen_ids.add(iid)

        path = it.get("path")
        if not isinstance(path, str) or not path:
            _bad(v, "E_PATH", "%s.path 必填稳定 ID" % ref)
        elif PATH_BAD_RE.search(path):
            _bad(v, "E_PATH", "%s.path 禁纯数字/数组下标: %r" % (ref, path))

        st = it.get("status")
        if st == "CONFIRMED":
            _bad(v, "STATUS_CONFIRMED_FORBIDDEN", "%s.status=CONFIRMED 严禁（四态上限 extracted）" % ref)
        if st not in STATUSES:
            _bad(v, "E_VALUE", "%s.status 须 %s，实为 %r" % (ref, STATUSES, st))
        else:
            counts[st] += 1

        if "value" in it and st == "missing" and it["value"] is not None:
            _bad(v, "E_VALUE", "%s.status=missing 时 value 必须 null" % ref)
        if st == "extracted":
            if "value" not in it or it.get("value") is None:
                _bad(v, "E_VALUE", "%s.status=extracted 必须有非 null value" % ref)

        prov = it.get("provenance")
        if not isinstance(prov, dict):
            _bad(v, "E_PROVENANCE", "%s.provenance 必须是对象" % ref)
            prov = {}
        for k in set(prov) - ALLOWED_PROV:
            _bad(v, "E_PROVENANCE", "%s.provenance 多余键 %s" % (ref, k))
        pp = prov.get("page")
        if not _is_int(pp) or pp < 1:
            _bad(v, "E_PROVENANCE", "%s.provenance.page 须 ≥1 整数，实为 %r" % (ref, pp))
        if not isinstance(prov.get("parser_version"), str) or not prov["parser_version"]:
            _bad(v, "E_PROVENANCE", "%s.provenance.parser_version 须非空字符串" % ref)
        if not prov.get("locator") and not prov.get("entity_id"):
            _bad(v, "E_PROVENANCE", "%s.provenance 须至少给 locator 或 entity_id" % ref)
        quote = prov.get("quote")
        if st == "extracted":
            if not isinstance(quote, str) or not quote:
                _bad(v, "E_PROVENANCE", "%s.status=extracted 必须有 provenance.quote" % ref)
            elif len(quote) > 40:
                _bad(v, "E_PROVENANCE", "%s.provenance.quote 超 40 字（%d）" % (ref, len(quote)))

    # ---------- status_counts 对账 ----------
    sc = env.get("status_counts")
    if not isinstance(sc, dict):
        _bad(v, "E_STATUS_COUNTS", "envelope.status_counts 必须是对象")
    else:
        for k in ALLOWED_COUNTS:
            if k not in sc:
                _bad(v, "E_STATUS_COUNTS", "status_counts 缺键 %s" % k)
            elif not _is_int(sc[k]) or sc[k] < 0:
                _bad(v, "E_STATUS_COUNTS", "status_counts.%s 须 ≥0 整数" % k)
            elif sc[k] != counts[k]:
                _bad(v, "E_STATUS_COUNTS", "status_counts.%s 报 %d ≠ items 实际 %d"
                     % (k, sc[k], counts[k]))
        for k in set(sc) - ALLOWED_COUNTS:
            _bad(v, "E_STATUS_COUNTS", "status_counts 多余键 %s" % k)
        total = sum(sc.get(k, 0) for k in ALLOWED_COUNTS)
        if total != len(items):
            _bad(v, "E_STATUS_COUNTS", "status_counts 合计 %d ≠ items 长度 %d"
                 % (total, len(items)))

    return v


def build_page_envelope(envelope, payload, raw_page_bytes=None):
    """组包闸：本地跑 schema 判定，违例抛 PackError（不许带病出仓）。"""
    body = {"envelope": dict(envelope or {}),
            "payload": dict(payload or {})}
    violations = validate_page_envelope(body, raw_page_bytes=raw_page_bytes)
    if violations:
        raise PackError(violations)
    return body


def build_parse_result(envelope, payload, raw_page_bytes):
    """投递特化：强制 page_hash 重算 + schema 标识放 extras（透传不解释）。"""
    env = dict(envelope or {})
    extras = dict(env.get("extras") or {})
    extras.setdefault("schema", SCHEMA)
    extras.setdefault("schema_sha256", SCHEMA_SHA256)
    env["extras"] = extras
    env["page_hash"] = compute_page_hash(raw_page_bytes)
    return build_page_envelope(env, payload, raw_page_bytes=raw_page_bytes)
