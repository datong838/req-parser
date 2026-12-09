# -*- coding: utf-8 -*-
"""threshold_lint — 阈值的来源与生命周期检查（方案 §6.3 / 表15 R01）。

为什么要有这一层
----------------
阈值外置（config/thresholds.json）只是把"写死在代码里"变成"写死在 JSON 里"。
真正的风险是**没人记得它是怎么来的**：半年后看到 `VIEW_GAP=8.0`，
没人知道那是"9 个图框量出来的"，也不知道换个企业模板还成不成立。

所以每条阈值必须回答三个问题，答不出的不许留在库里：
  1. 它凭什么？（source + gb/expr/derived_from）
  2. 什么时候复核？（measured/assumed 必须有 expires，过期即红）
  3. 兜不住时怎么办？（fallback，禁止 "ignore"/"best-effort"）

R01 反例（方案表15）
-------------------
把 `line_merge_ratio` 改成"真图量出值"0.75 → 若它没有 measured_on/expires，
CI 必须红。这条不是形式主义：measured 阈值的定义就是"从我们唯一那套真图量出来的"，
而真图会变（新客户、新设备），过期不复核就等于用去年的尺子量今年的活。

字段规则（照抄方案 §6.3 的示例，改这里要同步文档）
--------------------------------------------------
    source    gb | geom | measured | assumed | project
    gb        source=gb 必填，形如 "GB/T 4458.4"
    expr      source=geom 必填，必须是表达式（含字母），禁止裸数字
    derived_from   source=measured/project/assumed 必填
    measured_on    source=measured 必填（哪张图、哪天）
    expires        source=measured/assumed 必填，ISO 日期；过期即红
    holdout_check  source=measured 必填（在留出集哪个用例上被间接验证）
    fallback      必填，∈ {fail-closed, needs_zoom, human_review}

用法：
    python scripts/threshold_lint.py            # 违规 → 退出码 1
    python scripts/threshold_lint.py --json out/threshold_lint.json
"""

import argparse
import datetime
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CONF = os.path.join(ROOT, "config", "thresholds.json")
VALUES = os.path.join(ROOT, "config", "thresholds.json")

SOURCE_ENUM = ("gb", "geom", "measured", "assumed", "project")
FALLBACK_ENUM = ("fail-closed", "needs_zoom", "human_review")
RE_GB = re.compile(r"^(GB/T|GB|JB/T|ISO)\s?\d+(\.\d+)?")
RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_HAS_VAR = re.compile(r"[A-Za-z_]")          # expr 里必须有变量，不许是裸数字


def _today():
    return datetime.date.today()


def lint(conf, today=None):
    """→ {"violations": [...], "by_source": {...}, "n": N}"""
    today = today or _today()
    vals = conf.get("values") or {}
    meta = conf.get("meta") or {}
    out = []

    for key in sorted(vals):
        m = meta.get(key)
        if not m:
            out.append((key, "缺 meta：必须写明来源与生命周期（见 docs 方案 §6.3）"))
            continue
        src = m.get("source")
        if src not in SOURCE_ENUM:
            out.append((key, "source=%r 不在枚举 %s 内" % (src, list(SOURCE_ENUM))))
            continue

        if src == "gb":
            if not RE_GB.match((m.get("gb") or "").strip()):
                out.append((key, "source=gb 但 gb=%r 不是标准号（应形如 GB/T 4458.4）"
                            % m.get("gb")))
        if src == "geom":
            expr = (m.get("expr") or "").strip()
            if not expr:
                out.append((key, "source=geom 但缺 expr（几何推导链）"))
            elif not RE_HAS_VAR.search(expr):
                out.append((key, "expr=%r 是裸数字，不是推导链（geom 必须写出量纲关系）"
                            % expr))
        if src in ("measured", "project", "assumed") and not (m.get("derived_from") or "").strip():
            out.append((key, "source=%s 但缺 derived_from（凭什么取这个值）" % src))
        if src == "measured":
            if not (m.get("measured_on") or "").strip():
                out.append((key, "source=measured 但缺 measured_on（哪张图、哪天量）"
                            "——这正是 R01 反例要抓的"))
            if not (m.get("holdout_check") or "").strip():
                out.append((key, "source=measured 但缺 holdout_check（留出集哪个用例验证过）"))
        if src in ("measured", "assumed"):
            exp = (m.get("expires") or "").strip()
            if not RE_DATE.match(exp):
                out.append((key, "source=%s 但 expires=%r 不是 YYYY-MM-DD"
                            % (src, m.get("expires"))))
            else:
                d = datetime.date(*[int(x) for x in exp.split("-")])
                if d < today:
                    out.append((key, "expires=%s 已过期（今天是 %s）——过期阈值等于用去年"
                                     "的尺子量今年的活" % (exp, today.isoformat())))
        fb = m.get("fallback")
        if fb not in FALLBACK_ENUM:
            out.append((key, "fallback=%r 不在 %s 内（禁止 ignore/best-effort：兜不住时"
                            "必须显式降级）" % (fb, list(FALLBACK_ENUM))))

    by_source = {}
    for key in vals:
        s = ((meta.get(key) or {}).get("source") or "missing")
        by_source[s] = by_source.get(s, 0) + 1

    return {"violations": [{"key": k, "why": w} for k, w in out],
            "by_source": by_source, "n_values": len(vals),
            "n_meta": len(meta)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=CONF)
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "threshold_lint.json"))
    ap.add_argument("--today", default=None, help="覆盖今天（测试过期规则用）")
    args = ap.parse_args()

    with io.open(args.config, encoding="utf-8") as f:
        conf = json.load(f)
    today = None
    if args.today:
        today = datetime.date(*[int(x) for x in args.today.split("-")])

    r = lint(conf, today)
    print("阈值来源检查：%d 条阈值，%d 条有 meta，违规 %d 条"
          % (r["n_values"], r["n_meta"], len(r["violations"])))
    print("按来源：%s" % "、".join("%s %d" % (k, v) for k, v in sorted(r["by_source"].items())))
    if r["violations"]:
        print("")
        for v in r["violations"]:
            print("  ❌ %-26s %s" % (v["key"], v["why"]))
    else:
        print("✅ 全部合规")

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    print("清单：%s" % args.json)
    return 0 if not r["violations"] else 1


if __name__ == "__main__":
    sys.exit(main())
