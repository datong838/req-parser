# -*- coding: utf-8 -*-
"""test_page_envelope.py —— RP-18 首投前置闸自测（2026-12-07 按 schema 正本重写）。

覆盖：schema 正本必填字段全绿 + 首投被拒的 10 类字段各至少一条负例 +
五拒收码 + provenance.page=0 边界（对端 msg-004 验收序列第 3 条）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

import page_envelope as PE  # noqa: E402

RAW = b"SYNTHETIC-PAGE-1207-002|title-block|GX-2026-019"


def good(raw=RAW):
    env = {
        "run_id": "run-20261207-01",
        "page_hash": PE.compute_page_hash(raw),
        "seq": 1,
        "source": {"file": "sample_1207.pdf", "page": 1,
                   "clearance": "internal", "authority": "primary"},
        "status_counts": {"extracted": 2, "need_confirm": 0,
                          "conflict": 0, "missing": 1},
        "confidence": 0.95,
        "extras": {"schema": PE.SCHEMA},
    }
    items = [
        {"item_id": "i001", "path": "title_block.drawing_no",
         "status": "extracted", "value": "GX-2026-019",
         "provenance": {"page": 1, "parser_version": "req-parser-0.1",
                        "locator": "x=12,y=34", "quote": "GX-2026-019"}},
        {"item_id": "dim_a", "path": "profile.diameter",
         "status": "extracted", "value": 32.5,
         "provenance": {"page": 1, "parser_version": "req-parser-0.1",
                        "entity_id": "E-21", "quote": "32.5"}},
        {"item_id": "m001", "path": "title_block.material",
         "status": "missing", "value": None,
         "provenance": {"page": 1, "parser_version": "req-parser-0.1",
                        "locator": "x=90,y=12"}},
    ]
    return {"envelope": env, "payload": {"page": 1, "items": items}}


def codes(body, raw=RAW):
    return {x["code"] for x in PE.validate_page_envelope(body, raw_page_bytes=raw)}


def main():
    n_ok = n_all = 0

    def check(name, cond):
        nonlocal n_ok, n_all
        n_all += 1
        n_ok += 1 if cond else 0
        print("  %s %s" % ("PASS" if cond else "FAIL", name))

    # ---- 合例 ----
    g = good()
    check("schema 合例全绿", PE.validate_page_envelope(g, raw_page_bytes=RAW) == [])
    try:
        PE.build_parse_result(g["envelope"], g["payload"], RAW)
        check("组包闸合例不抛", True)
    except PE.PackError as e:
        check("组包闸合例不抛 (%s)" % e, False)
    check("JSON 往返无损", json.loads(json.dumps(g, ensure_ascii=False)) == g)

    # ---- 首投 10 类字段缺失/非法（对端 violations 逐条复刻） ----
    for k in ("run_id", "page_hash", "seq", "source", "status_counts"):
        b = good(); del b["envelope"][k]
        check("envelope 缺 %s" % k,
              "E_ENVELOPE_FIELDS" in codes(b) or "E_PAGE_HASH" in codes(b))

    b = good(); b["envelope"]["run_id"] = "bad"
    check("run_id 格式 → E_RUN_ID", "E_RUN_ID" in codes(b))
    b = good(); b["envelope"]["seq"] = 0
    check("seq=0 → E_SEQ", "E_SEQ" in codes(b))
    b = good(); b["envelope"]["source"]["authority"] = None
    check("authority=None → E_AUTHORITY", "E_AUTHORITY" in codes(b))
    b = good(); b["envelope"]["source"]["page"] = 2
    check("payload.page ≠ source.page → E_PAYLOAD_PAGE", "E_PAYLOAD_PAGE" in codes(b))
    b = good(); b["payload"]["page"] = 0
    check("payload.page=0 → E_PAYLOAD_PAGE", "E_PAYLOAD_PAGE" in codes(b))
    b = good(); del b["payload"]["items"][0]["item_id"]
    check("item_id 缺 → E_ITEM_ID", "E_ITEM_ID" in codes(b))
    b = good(); b["payload"]["items"][0]["item_id"] = "Bad_ID"
    check("item_id 大写 → E_ITEM_ID", "E_ITEM_ID" in codes(b))
    b = good(); del b["payload"]["items"][0]["value"]
    check("extracted 缺 value → E_VALUE", "E_VALUE" in codes(b))
    b = good(); del b["payload"]["items"][0]["provenance"]["page"]
    check("provenance 缺 page → E_PROVENANCE", "E_PROVENANCE" in codes(b))

    # ---- 五拒收码（原规格保留） ----
    b = good(); b["extra"] = 1
    check("多顶层键 → E_TOP_KEYS", "E_TOP_KEYS" in codes(b))
    b = good(); b["envelope"]["page_hash"] = "md5:abc"
    check("hash 格式 → E_PAGE_HASH", "E_PAGE_HASH" in codes(b))
    b = good(); b["envelope"]["page_hash"] = PE.compute_page_hash(b"other")
    check("hash 内容不符 → E_PAGE_HASH", "E_PAGE_HASH" in codes(b))
    b = good(); b["payload"]["items"][0]["status"] = "CONFIRMED"
    check("CONFIRMED → STATUS_CONFIRMED_FORBIDDEN",
          "STATUS_CONFIRMED_FORBIDDEN" in codes(b))
    for bad_path in ("items[0]", "3"):
        b = good(); b["payload"]["items"][0]["path"] = bad_path
        check("path=%r → E_PATH" % bad_path, "E_PATH" in codes(b))
    b = good(); b["envelope"]["status_counts"]["extracted"] = 9
    check("计数错 → E_STATUS_COUNTS", "E_STATUS_COUNTS" in codes(b))

    # ---- schema 新增边界（对端验收序列第 3 条建议 provenance.page=0） ----
    b = good(); b["payload"]["items"][0]["provenance"]["page"] = 0
    check("provenance.page=0 → E_PROVENANCE", "E_PROVENANCE" in codes(b))
    b = good(); del b["payload"]["items"][0]["provenance"]["quote"]
    check("extracted 缺 quote → E_PROVENANCE", "E_PROVENANCE" in codes(b))
    b = good()
    b["payload"]["items"][0]["provenance"].pop("locator", None)
    b["payload"]["items"][0]["provenance"].pop("entity_id", None)
    check("locator/entity_id 全缺 → E_PROVENANCE", "E_PROVENANCE" in codes(b))
    b = good(); b["envelope"]["extras"]["unexpected_extra"] = 1
    check("extras 透传不拒", codes(b) == set())

    # ---- 组包闸拦截（空包 / 坏 hash） ----
    try:
        PE.build_page_envelope({"envelope": {}}, {"payload": {}})
        check("组包闸拦空包", False)
    except PE.PackError as e:
        check("组包闸拦空包", len(e.violations) > 0)
    try:
        PE.build_page_envelope(good()["envelope"],
                               good()["payload"], raw_page_bytes=b"other")
        check("组包闸拦 hash 不符", False)
    except PE.PackError as e:
        check("组包闸拦 hash 不符", "E_PAGE_HASH" in {x["code"] for x in e.violations})

    print("PAGE_ENVELOPE TEST %d/%d" % (n_ok, n_all))
    return 0 if n_ok == n_all else 1


if __name__ == "__main__":
    sys.exit(main())
