# -*- coding: utf-8 -*-
"""check_frozen — 审计侧冻结检查（方案 §5.4 / 表15 R08）。

R08 反例原话：新建 `src/audit/foo.py` 直接提 PR → 冻结 CI 必须红，提示需 EXEMPT 文件。
没触发就说明"分支冻结是纸糊的，A② 必复发"。

本项目没有 git，怎么落实"PR 里不含 EXEMPT 就红"
-------------------------------------------------
用**基线哈希**替代 git diff：`config/freeze_baseline.json` 记录 audit 侧每个模块的
sha256 与行数（相当于方案里的 `src/audit/FROZEN` 文件）。
检查时逐项比对：

    新增模块（基线里没有）        → 红
    哈希变化（内容被改）          → 红
    行数增长 >5%（悄悄加功能）    → 红

红的时候要求 `docs/exemptions/EXEMPT-*.md` 里有一条**未过期**的例外，
且 front-matter 的 `涉及模块` 含该路径。找不到 → 退出码 1。

为什么要"未过期"
----------------
例外是时间盒，不是永久通行证。方案 §5.4 的模板里有 `时间盒: 2 小时`；
这里用 `有效期至: YYYY-MM-DD` 简化（时间盒靠自觉 + 隔日自审，日期靠机器）。

用法：
    python scripts/check_frozen.py                 # 检查（红 → 退出码 1）
    python scripts/check_frozen.py --update        # 记录当前状态为新基线（改完并留档后跑）
    python scripts/check_frozen.py --json out/frozen.json
"""

import argparse
import datetime
import hashlib
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
LINEAGE = os.path.join(ROOT, "config", "lineage.json")
BASELINE = os.path.join(ROOT, "config", "freeze_baseline.json")
EXEMPT_DIR = os.path.join(ROOT, "docs", "exemptions")
GROWTH_MAX = 0.05          # 行数增长容忍度：5%


def _sha(path):
    h = hashlib.sha256()
    with io.open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _loc(path):
    n = 0
    with io.open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                n += 1
    return n


def audit_modules(src=None, lineage=None):
    """按 config/lineage.json 的 audit 侧清单，收集实际存在的模块路径。

    `src` / `lineage` 可注入：测试要造"新建审计模块"的场景，不能动真仓库。
    """
    src = src or SRC
    with io.open(lineage or LINEAGE, encoding="utf-8") as f:
        conf = json.load(f)
    names = set(conf.get("audit") or [])
    out = {}
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for fn in sorted(filenames):
            if not fn.endswith(".py") or fn.startswith("_"):
                continue
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, src).replace("\\", "/")
            if rel[:-3].split("/")[-1] in names or rel[:-3] in names:
                out[rel] = p
    return out


def load_exemptions(today=None, exempt_dir=None):
    """→ [{id, modules:[...], valid_until, path}]，只收未过期且字段齐全的。"""
    today = today or datetime.date.today()
    out = []
    edir = exempt_dir or EXEMPT_DIR
    if not os.path.isdir(edir):
        return out
    for fn in sorted(os.listdir(edir)):
        if not fn.endswith(".md") or "template" in fn.lower():
            continue
        p = os.path.join(edir, fn)
        txt = io.open(p, encoding="utf-8").read()
        m = re.search(r"^---\s*\n(.*?)\n---", txt, re.S | re.M)
        head = m.group(1) if m else ""
        mods = []
        mm = re.search(r"^涉及模块\s*[:：]\s*(.+)$", head, re.M)
        if mm:
            mods = [x.strip() for x in re.split(r"[,，]", mm.group(1)) if x.strip()]
        vu = None
        mv = re.search(r"^有效期至\s*[:：]\s*(\d{4}-\d{2}-\d{2})", head, re.M)
        if mv:
            vu = datetime.date(*[int(x) for x in mv.group(1).split("-")])
        elif re.search(r"^时间盒\s*[:：]", head, re.M):
            # 只有时间盒没有日期：按"当天有效"处理（隔日自审的最短承诺）
            vu = today
        eid = None
        mi = re.search(r"^id\s*[:：]\s*(\S+)", head, re.M)
        if mi:
            eid = mi.group(1)
        out.append({"id": eid, "modules": mods, "valid_until": vu, "path": p,
                    "expired": bool(vu and vu < today)})
    return out


def _covered(rel, exemptions):
    for ex in exemptions:
        if ex["expired"]:
            continue
        for mod in ex["modules"]:
            m = mod.replace("\\", "/").strip()
            if m == rel or rel.endswith(m.split("/")[-1]) and "/" not in m:
                return ex
            if m.endswith(rel) or rel.endswith(m):
                return ex
    return None


def check(today=None, src=None, baseline=None, exempt_dir=None, lineage=None):
    base = {}
    bp = baseline or BASELINE
    if os.path.exists(bp):
        with io.open(bp, encoding="utf-8") as f:
            base = (json.load(f) or {}).get("modules") or {}
    mods = audit_modules(src, lineage)
    # 冻结集合 = 当前 audit 清单 ∪ **基线里已登记的模块**。
    # 只用前者会留一个后门：把模块从 audit 挪到 mainline（改分类），
    # 它就自动脱离冻结，改动不再需要 EXEMPT——2026-11-26 实测踩到
    # （report_check 转分类后改了 100 行，冻结检查一句话没说）。
    # 要脱离冻结，必须显式 --update 基线，而那一步本身就该有 EXEMPT。
    for rel in (base or {}):
        p = os.path.join(src or SRC, rel)
        if os.path.exists(p):
            mods.setdefault(rel, p)
    exempts = load_exemptions(today, exempt_dir)
    findings = []

    for rel, p in sorted(mods.items()):
        cur = {"sha256": _sha(p), "loc": _loc(p)}
        old = base.get(rel)
        reason = None
        if old is None:
            reason = "新增审计模块（基线里没有）"
        elif old.get("sha256") != cur["sha256"]:
            reason = "内容变化（哈希不同）"
            if old.get("loc") and cur["loc"] > old["loc"] * (1 + GROWTH_MAX):
                reason += "，且行数 %d→%d（>%d%%）" % (old["loc"], cur["loc"],
                                                     GROWTH_MAX * 100)
        if reason:
            ex = _covered(rel, exempts)
            findings.append({"module": rel, "reason": reason,
                             "exempt": (ex or {}).get("id"),
                             "ok": ex is not None})

    removed = sorted(set(base) - set(mods))
    return {"findings": findings, "removed": removed,
            "n_modules": len(mods), "n_exemptions": len(exempts),
            "n_violations": len([f for f in findings if not f["ok"]]),
            "modules": {rel: {"sha256": _sha(p), "loc": _loc(p),
                              "updated": (today or datetime.date.today()).isoformat()}
                        for rel, p in sorted(mods.items())}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true", help="把当前状态写成新基线")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "frozen.json"))
    args = ap.parse_args()

    r = check()
    if args.update:
        os.makedirs(os.path.dirname(BASELINE), exist_ok=True)
        with io.open(BASELINE, "w", encoding="utf-8") as f:
            json.dump({"schema": "FreezeBaseline/1",
                       "note": "审计侧模块的哈希基线（等价于方案的 src/audit/FROZEN）。"
                               "改动必须先有 docs/exemptions/EXEMPT-xxx.md，再 --update。",
                       "modules": r["modules"]}, f, ensure_ascii=False, indent=1)
        print("基线已更新：%d 个审计模块 → %s" % (len(r["modules"]), BASELINE))
        return 0

    print("冻结检查：%d 个审计模块，%d 条例外，违规 %d 条"
          % (r["n_modules"], r["n_exemptions"], r["n_violations"]))
    for f in r["findings"]:
        mark = "✅" if f["ok"] else "❌"
        print("  %s %-28s %s%s" % (mark, f["module"], f["reason"],
                                   ("（EXEMPT %s）" % f["exempt"]) if f["exempt"] else ""))
    if r["removed"]:
        print("  已删除：%s（删除不需例外，但要记 DEBT）" % ", ".join(r["removed"]))
    if not r["findings"]:
        print("  （无变化）")
    if r["n_violations"]:
        print("")
        print("审计侧被改动但无有效 EXEMPT：先在 docs/exemptions/ 写清四问"
              "（触发事实/为何不能绕开/最小改动/回滚点），再动代码。")

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump({k: r[k] for k in ("findings", "removed", "n_modules",
                                     "n_exemptions", "n_violations")},
                  f, ensure_ascii=False, indent=1)
    return 0 if r["n_violations"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
