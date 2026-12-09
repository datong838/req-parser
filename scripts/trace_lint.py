# -*- coding: utf-8 -*-
"""trace_lint — REQ 追溯无孤儿（方案 §5.1 ci.yml 第 4 条 / D-007 还清件）。

规则（方案原话）：**每个 REQ 必须有 VER 和 VAL 两类用例**。
本项目的落法（与方案"pytest tests/verify + tests/validate"不同，但语义等价）：

    VER 用例 = tests/unit/test_*.py（构造输入、打桩验证逻辑）
    VAL 用例 = scripts/ 下真实跑留出集/冒烟的脚本（真数据、真输出）

n/a 通道：字段在留出集 40 件里**物理不存在**（如几何公差、Ra），
VAL 无从施加——这不是孤儿，是如实。必须显式声明 `not_applicable`，
不许空着（空着 = "没想过"，n/a = "想过且确认没有"）。

检查三条：
  1. 每个 REQ 有 VER 用例（文件存在）
  2. 每个 REQ 有 VAL 用例（脚本存在）或显式 not_applicable
  3. ver_case / val_case 里的文件真实存在（防指向已删脚本的悬空引用）

不检查"用例质量"——那是 G11 注入反例的事。这里只保证追溯链不断。
"""
import argparse
import csv
import io
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def lint(csv_path):
    """→ (violations, n_req, rows)。violations 空 = 通过。"""
    if not os.path.exists(csv_path):
        return ["trace.csv 不存在：%s" % csv_path], 0, []
    with io.open(csv_path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return ["trace.csv 0 行（REQ 体系为空）"], 0, []

    violations = []
    for r in rows:
        rid = (r.get("req_id") or "").strip()
        if not rid or not rid.startswith("REQ-"):
            violations.append("req_id 非法：%r（须 REQ- 前缀）" % rid)
            continue
        ver = (r.get("ver_case") or "").strip()
        val = (r.get("val_case") or "").strip()
        status = (r.get("val_status") or "").strip()

        # 1. VER 必须有且文件存在
        if not ver or ver == "—":
            violations.append("%s：无 VER 用例（孤儿 REQ）" % rid)
        else:
            for p in ver.split(";"):
                p = p.strip()
                if p and not os.path.exists(os.path.join(ROOT, p)):
                    violations.append("%s：VER 文件不存在：%s" % (rid, p))

        # 2. VAL 要么有用例（文件存在），要么显式 not_applicable
        if status == "not_applicable":
            if val not in ("", "—"):
                violations.append("%s：声明 n/a 但 val_case 非空——矛盾" % rid)
        elif not val or val == "—":
            violations.append("%s：无 VAL 用例且未声明 not_applicable" % rid)
        else:
            for p in val.split(";"):
                p = p.strip()
                # run_validate.py+scan_agree 这种拼接拆开
                for q in p.split("+"):
                    q = q.strip()
                    if q and not os.path.exists(os.path.join(ROOT, q)):
                        violations.append("%s：VAL 文件不存在：%s" % (rid, q))

        # 3. waiting 状态必须能说清在等什么（note 不为空）
        if status == "waiting" and not (r.get("note") or "").strip():
            violations.append("%s：waiting 但 note 空——在等什么必须写明" % rid)

    return violations, len(rows), rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join(ROOT, "tests", "trace.csv"))
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    violations, n_req, rows = lint(args.csv)

    print("REQ 追溯检查（方案 §5.1 第 4 条 / D-007）")
    print("=" * 64)
    n_ver = sum(1 for r in rows if (r.get("ver_case") or "").strip() not in ("", "—"))
    n_cov = sum(1 for r in rows if r.get("val_status") == "covered")
    n_wait = sum(1 for r in rows if r.get("val_status") == "waiting")
    n_na = sum(1 for r in rows if r.get("val_status") == "not_applicable")
    print("REQ %d 条：VER %d ｜ VAL covered %d ｜ waiting %d ｜ n/a %d"
          % (n_req, n_ver, n_cov, n_wait, n_na))
    for r in rows:
        st = r.get("val_status") or "?"
        mark = {"covered": "✅", "waiting": "⏳", "not_applicable": "—"}.get(st, "❓")
        print("  %s %-22s VER=%s ｜ VAL=%s" % (
            mark, r.get("req_id"), (r.get("ver_case") or "—").split(";")[0].strip()[:40],
            (r.get("val_case") or "—")[:40]))
    if violations:
        print()
        for v in violations:
            print("  ❌ %s" % v)
        print("=" * 64)
        print("结论：❌ %d 条违规" % len(violations))
        rc = 1
    else:
        print("=" * 64)
        print("结论：✅ 无孤儿 REQ，追溯链完整")
        rc = 0

    if args.json:
        import json
        with io.open(args.json, "w", encoding="utf-8") as f:
            json.dump({"n_req": n_req, "violations": violations,
                       "waiting": [r["req_id"] for r in rows
                                   if r.get("val_status") == "waiting"],
                       "not_applicable": [r["req_id"] for r in rows
                                          if r.get("val_status") == "not_applicable"]},
                      f, ensure_ascii=False, indent=1)
    return rc


if __name__ == "__main__":
    sys.exit(main())
