# -*- coding: utf-8 -*-
"""apply_review_verdict.py — 把 close_review_86.json 的判定写回契约。

## 写什么

| verdict | 落动作 |
|---|---|
| `CONFIRMED_UNIT_READ` / `CONFIRMED_LOOSE` | `votes[qwen_l2b#unitread]` 加票、`status=ACCEPT`、`review_required=False`、`resolved_by=P12:UNIT_READ_CONFIRM`、`l4` 记 C028；**token 不动、原票不删** |
| `SEQ_INDEX` | `domain → seq_mark`（留 `superseded_domain`）。`review_required` 保持 True，但归 aux_queue（不占标注队列） |
| `GEOM_CONFLICT` / `NOISE` / `NEEDS_HUMAN` | 不动 |

写回后重算 review_queue / aux_queue / counts / metrics / review_groups。

用法：
    python scripts/apply_review_verdict.py --dry
    python scripts/apply_review_verdict.py
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
VERDICT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "close_review_86.json")
ENGINE_VOTE = "qwen_l2b#unitread"
_ANNOT = {"dimension", "form_tol", "tolerance", "datum", "range"}


def _sync_counts(doc):
    """队列用官方 rebuild_queues（含 datum 基准字母例外），再同步 counts/metrics。"""
    import blank_scan as BS
    import output_contract as OC
    n_rev, n_aux = BS.rebuild_queues(doc)
    ra = [i for i in (doc.get("items") or []) if i.get("review_required")]
    try:
        doc["review_groups"] = OC.group_review(doc["review_queue"])
    except Exception:
        pass
    c = doc.setdefault("counts", {})
    c["review"] = len(ra)
    c["review_annotation"] = len(doc["review_queue"])
    c["review_aux"] = len(doc["aux_queue"])
    try:
        c["review_groups"] = len(doc["review_groups"])
        c["by_status"] = OC._count_by(doc["items"], "status")
    except Exception:
        pass
    m = doc.setdefault("metrics", {})
    n = max(1, len(doc.get("items") or []))
    m["review_count"] = len(ra)
    m["review_count_total"] = len(ra)
    m["review_annotation_count"] = len(doc["review_queue"])
    m["unattended_rate"] = round((len(doc.get("items") or []) - len(ra)) / n, 4)
    return n_rev, n_aux


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    d = json.load(open(VERDICT, encoding="utf-8"))
    by = {}
    for r in d["rows"]:
        by[(r.get("ctr"), r.get("id"))] = r

    n_conf = n_seq = 0
    for cp in sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json"))):
        doc = json.load(open(cp, encoding="utf-8"))
        ctr = os.path.basename(os.path.dirname(cp))
        changed = 0
        for it in (doc.get("items") or []):
            r = by.get((ctr, it.get("id")))
            if not r:
                continue
            v = r.get("verdict")
            if v in ("CONFIRMED_UNIT_READ", "CONFIRMED_LOOSE"):
                votes = dict(it.get("votes") or {})
                votes[ENGINE_VOTE] = r.get("matched") or it.get("token")
                it["votes"] = votes
                it["status"] = "ACCEPT"
                it["review_required"] = False
                it["resolved_by"] = "P12:UNIT_READ_CONFIRM"
                it["unit_read"] = {"engine": "qwen_l2b", "matched": r.get("matched"),
                                   "via": v.lower(), "src": "probe_unit_best"}
                l4 = dict(it.get("l4") or {})
                l4.update(decision="accept", chosen=it.get("token"),
                          reason_code="C028_UNIT_READ_CONFIRM",
                          note="语义单元整体读确认：%s（%r）" % (v, r.get("matched")),
                          provisional=True)
                it["l4"] = l4
                n_conf += 1
                changed += 1
            elif v == "SEQ_INDEX":
                if it.get("domain") != "seq_mark":
                    it["superseded_domain"] = it.get("domain")
                    it["domain"] = "seq_mark"
                    it["seq_by_read"] = r.get("why")
                    n_seq += 1
                    changed += 1
        old_key = (doc.get("counts", {}).get("review_annotation"),
                   doc.get("counts", {}).get("review_aux"),
                   doc.get("metrics", {}).get("review_count_total"),
                   doc.get("metrics", {}).get("review_annotation_count"))
        nr, na = _sync_counts(doc)
        if changed or (nr, na) != old_key:
            print("  %-34s 改 %2d（review %d / aux %d）" % (ctr[:34], changed, nr, na))
            if not a.dry:
                with open(cp, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=1)

    print("\n确认 %d 条（ACCEPT）+ 序号改域 %d 条%s"
          % (n_conf, n_seq, "  [dry-run 未写盘]" if a.dry else ""))


if __name__ == "__main__":
    main()
