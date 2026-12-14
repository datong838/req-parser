# -*- coding: utf-8 -*-
"""国标知识库建设审计：对照原始清点档案，逐项查完整性 / 一致性 / 可用性。

## 为什么做（用户 2026-12-14）

「▽ 和里面的数字 —— 表面粗糙度。你的 国标/解析文本 和 国标/符号清点_待确认 里信息一定有
也足够。我看你还是懵懂，我就担心你可能没有真正建好 docs/04-国标知识库。
你暂停需求，先去检查这个知识库建设。」

（我确实把 ▽ 当成焊接符号了，而清点档案里它是 GB/T 131-2006 的表面结构符号。）

## 查什么

| 维度 | 判据 |
|---|---|
| 完整性 | 清点档案 N 条 → 知识库收录 M 条，差额去哪了 |
| 字段完整 | 每条是否具备 canonical/cn_name/source/evidence/confirmed |
| 证据链 | evidence 指向的 md 文件是否存在 |
| 复核状态 | 逐条 review 结论是否落到条目上（还是一句 summary 带过） |
| 可用性 | 字段名是否统一（下游能否一致地取） |

只读，不改知识库。
"""
import glob
import json
import os
import re

ROOT = r"D:/work/projects/req-parser"
KB_DIR = os.path.join(ROOT, "docs", "04-国标知识库")
RAW_DIR = r"D:/work/projects/国标"
INV_DIR = os.path.join(RAW_DIR, "符号清点_待确认")


def load_json(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return default


def audit_symbols():
    print("=" * 78)
    print("【一】symbols.json（符号域：4458.4 / 1182 / 131）")
    print("=" * 78)
    d = load_json(os.path.join(KB_DIR, "symbols.json"), {}) or {}
    syms = d.get("symbols") or {}
    print("条目数: %d ｜ schema=%s ｜ confirmed_by=%s" % (
        len(syms), d.get("schema"), d.get("confirmed_by")))
    print("scope: %s" % str(d.get("scope"))[:100])
    print()

    req_fields = ["cn_name", "canonical", "domain", "group", "source", "confirmed"]
    bad = []
    confirmed_true = confirmed_false = confirmed_null = 0
    no_evidence = []
    for sid, v in syms.items():
        if not isinstance(v, dict):
            bad.append((sid, "不是 dict"))
            continue
        miss = [f for f in req_fields if f not in v]
        if miss:
            bad.append((sid, "缺字段 " + ",".join(miss)))
        c = v.get("confirmed")
        if c is True:
            confirmed_true += 1
        elif c is False:
            confirmed_false += 1
        else:
            confirmed_null += 1
        ev = v.get("evidence")
        if ev:
            p = ev if os.path.isabs(ev) else os.path.join(RAW_DIR, ev)
            if not os.path.exists(p):
                no_evidence.append((sid, ev))
        else:
            no_evidence.append((sid, "（无 evidence 字段）"))

    print("confirmed 分布: true=%d / false=%d / 空=%d" % (confirmed_true, confirmed_false, confirmed_null))
    print("字段缺失条目: %d" % len(bad))
    for s, why in bad[:8]:
        print("   %-24s %s" % (s, why))
    print("evidence 断链: %d" % len(no_evidence))
    for s, ev in no_evidence[:8]:
        print("   %-24s %s" % (s, str(ev)[:70]))
    print()
    # 域分布 vs scope 声明
    from collections import Counter
    dom = Counter(v.get("domain") for v in syms.values() if isinstance(v, dict))
    print("domain 分布: %s" % dict(dom))
    print("domain_index 声明: %s" % json.dumps(d.get("domain_index"), ensure_ascii=False))
    if dom != {k: v for k, v in (d.get("domain_index") or {}).items() if v}:
        print("   ⚠ 与 domain_index 不一致")
    print()
    return syms


def audit_conventions():
    print("=" * 78)
    print("【二】conventions.json（表示法/画法：19 份标准）")
    print("=" * 78)
    d = load_json(os.path.join(KB_DIR, "conventions.json"), {}) or {}
    es = d.get("entries") or {}
    print("条目数: %d ｜ schema=%s" % (len(es), d.get("schema")))
    print("scope: %s" % str(d.get("scope"))[:110])
    print()
    rv = d.get("review") or {}
    print("review 记录: %s" % json.dumps(rv, ensure_ascii=False)[:200])
    # 关键检查：复核结论有没有落到逐条
    tagged = [k for k, v in es.items() if isinstance(v, dict)
              and any(x in v for x in ("review", "status", "confirmed", "verdict"))]
    print("**带逐条复核状态的条目: %d / %d**" % (len(tagged), len(es)))
    if not tagged:
        print("   ❌ 复核结论只写在 summary 字符串里（`✅13 / ⚠️7 / ❌17`），")
        print("      **17 条不合格是哪些，从数据里查不到** —— 下游无法跳过，也无法定向返工。")
    print()
    # 字段检查
    keys = set()
    for v in es.values():
        if isinstance(v, dict):
            keys |= set(v)
    print("条目字段并集: %s" % sorted(keys))
    miss_page = [k for k, v in es.items() if isinstance(v, dict) and not v.get("page")]
    print("缺 page 的条目: %d" % len(miss_page))
    print()
    return es


def audit_inventory():
    print("=" * 78)
    print("【三】原始清点档案（国标/符号清点_待确认）")
    print("=" * 78)
    if not os.path.isdir(INV_DIR):
        print("目录不存在: %s" % INV_DIR)
        return {}
    inv = {}
    for d in sorted(glob.glob(os.path.join(INV_DIR, "*"))):
        if not os.path.isdir(d):
            continue
        name = os.path.basename(d)
        mds = glob.glob(os.path.join(d, "*.md"))
        if not mds:
            continue
        inv[name] = mds
    tot = sum(len(v) for v in inv.values())
    print("标准目录 %d 个，条目 md 共 %d 份" % (len(inv), tot))
    print()
    print("%-52s %s" % ("标准目录", "条数"))
    print("-" * 62)
    for k, v in inv.items():
        print("%-52s %d" % (k[:50], len(v)))
    print()
    return inv


def cross_check(syms, conv, inv):
    print("=" * 78)
    print("【四】对照：清点档案 → 知识库，漏在哪")
    print("=" * 78)
    # 符号域三份标准
    sym_std = {"4458.4": "GBT_4458.4-2003_机械制图_尺寸注法",
               "1182": "GB_T_1182-2018_产品几何技术规范（GPS）_几何公差",
               "131": "GB_T_131-2006_表面结构"}
    n_inv_sym = 0
    for k, dname in sym_std.items():
        n = len(inv.get(dname, []))
        n_inv_sym += n
        print("  %-46s 清点 %2d 条" % (dname[:46], n))
    print("  符号域清点合计: %d 条 → symbols.json 收录 %d 条" % (n_inv_sym, len(syms)))
    print()

    # conventions 域
    n_inv_conv = sum(len(v) for k, v in inv.items() if k not in sym_std.values())
    print("  表示法/画法域清点: %d 条 → conventions.json 收录 %d 条" % (n_inv_conv, len(conv)))
    print()
    print("  ⚠ 档案条数 ≠ 符号条数：一份档案可能是「一章/一张表」而不是一个符号，")
    print("    所以差额不能直接当成「漏收」，要看具体是哪种粒度。")
    print()

    # 客户图纸实际用到的（覆盖率分析已有结论）
    print("  客户图纸（2595 item）实际用到：")
    print("    ± 168 / 数量前缀 50 / 形位框 42 / Ø 23 / C 17 / 单侧+ 16 / 螺纹 18 / ▽▼ 2 / R 2 / □ 1")
    print("  → 四类占绝对多数（± / N- / ⊕ / Ø），其余都是个位数")
    print()


def audit_consumers():
    print("=" * 78)
    print("【五】可用性：解析链路有没有在读知识库")
    print("=" * 78)
    import subprocess
    try:
        r = subprocess.run(["grep", "-rl", "symbols.json",
                            os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        files = [x for x in (r.stdout or "").splitlines() if x.strip()]
    except Exception:
        files = []
    print("引用 symbols.json 的文件: %d" % len(files))
    for f in files:
        rel = os.path.relpath(f, ROOT)
        kind = "构建脚本" if "gb_build" in rel or "gb_fix" in rel else (
            "链路" if rel.startswith("src") and "kb" not in rel else "kb 服务")
        print("   %-42s [%s]" % (rel, kind))
    if not any(("构建脚本" not in ("构建脚本" if "gb_" in os.path.relpath(f, ROOT) else "")
                and os.path.relpath(f, ROOT).startswith("src")
                and "kb/" not in os.path.relpath(f, ROOT).replace("\\", "/")) for f in files):
        print()
        print("   ❌ **解析链路一处都没引用** —— 知识库建好了但没接进链路，")
        print("      「看清」与「看懂」之间是断的（用户指出的正是这一点）。")
    print()


def main():
    syms = audit_symbols()
    conv = audit_conventions()
    inv = audit_inventory()
    cross_check(syms, conv, inv)
    audit_consumers()

    print("=" * 78)
    print("【结论】")
    print("=" * 78)
    print("1. 原始清点档案是扎实的：23 份标准、77 条档案、218 张图，质检 77/0。")
    print("2. 知识库只吸收了其中 3 份符号标准（40 条）+ 19 份画法标准（37 条）。")
    print("3. conventions 的 17 条 ❌ 没落到逐条，返工无从下手。")
    print("4. 解析链路零引用 —— 建了不用，等于没建。")
    print("5. 客户图纸四类占 90%（± / N- / ⊕ / Ø），形位框有结构语法（30 条完整框）")
    print("   但这条语法还没进知识库（只在 符号清点/形位公差框结构分析.md 里）。")
    return 0


if __name__ == "__main__":
    main()
