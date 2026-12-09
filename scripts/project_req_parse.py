# -*- coding: utf-8 -*-
"""project_req_parse.py —— 契约 → req-parse/0.1 文档（投影 + 本地校验，RP-03）。

用法：
  python scripts/project_req_parse.py \
      --contract out/baseline_20261203/<件>/contract.json \
      --out out/req_parse/<件>.json \
      --doc-id req-20261207-001 --tenant demo

判据：
  · 投影出来的文档必须过 `req-parse.0.1.schema.json`（jsonschema，含
    additionalProperties / item_id 语法 / trace 11 键 / quote ≤40）；
  · 外发产物零 `confirmed` 字面、零未登记 path、零裸坐标进 geometry.position；
  · 任一条不过 → 退出码 1，且**不写**半成品（先校验后落盘）。

`--sha256` 不给时退回**契约文件**指纹并打 WARN——它证明"这份投影来自哪个契约"，
不是原件（脱敏副本）指纹；正式交付必须显式给源件指纹。
"""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import req_parse  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="契约 → req-parse/0.1 投影")
    ap.add_argument("--contract", required=True, help="contract.json 路径")
    ap.add_argument("--out", required=True, help="输出 req-parse JSON 路径")
    ap.add_argument("--doc-id", required=True, help="req-YYYYMMDD-NNN")
    ap.add_argument("--tenant", required=True, help="ASCII 代号")
    ap.add_argument("--model", default="req-parser/chain", help="解析模型/链路标识")
    ap.add_argument("--prompt-version", default="parse-v0.1")
    ap.add_argument("--units", default="mm", choices=("mm", "deg"))
    ap.add_argument("--kind", default="pdf",
                    choices=("text", "image", "pdf", "dwg", "mixed"))
    ap.add_argument("--sha256", default=None, help="源件（脱敏副本）指纹；缺省退契约文件")
    ap.add_argument("--page-count", type=int, default=None)
    ap.add_argument("--parsed-at", default=None)
    ap.add_argument("--project", default=None)
    args = ap.parse_args()

    with open(args.contract, encoding="utf-8") as f:
        contract = json.load(f)

    sha = args.sha256
    if not sha:
        sha = hashlib.sha256(open(args.contract, "rb").read()).hexdigest()
        print("WARN: --sha256 未给，改用契约文件指纹 %s…（非源件指纹，正式交付须显式给）"
              % sha[:12], file=sys.stderr)

    meta = {"doc_id": args.doc_id, "tenant": args.tenant, "model": args.model,
            "prompt_version": args.prompt_version, "units": args.units,
            "kind": args.kind, "sha256": sha, "parsed_at": args.parsed_at,
            "page_count": args.page_count, "project": args.project}
    try:
        doc = req_parse.build(contract, meta)
    except ValueError as e:
        print("REQ_PARSE FAIL: %s" % e)
        return 1

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("REQ_PARSE OK  %s" % req_parse.summarize(doc))
    print("  -> %s" % os.path.relpath(os.path.abspath(args.out), ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
