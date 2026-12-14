# -*- coding: utf-8 -*-
"""逐条对照：清点档案 → 04 知识库，一条都不许漏。

## 为什么（用户 2026-12-14）

「你要花大的精力把知识库维护好，不允许遗漏。你从 国标/解析文本 和 国标/符号清点_待确认
里的信息一个个的过滤一遍，看看是否已经在你的 04 知识库里。」

## 对照方法（用证据链，不靠名字猜）

知识库里每条都带 `evidence` 字段，指向清点档案里的某个 md。
所以：

    清点档案的所有条目 md  −  被 evidence 引用的 md  =  **未收录**

比"按名字相似度猜"可靠得多：名字可能改（`滚动轴承的标记` → `要素符号`），
但 evidence 路径是硬链接。

## 三种来源

1. `符号清点_待确认/<标准>/layout.json` 的 `rows` → 结构化条目清单（最准）
2. 没有 layout.json 的目录 → 扫 `*.md`（排除 README）
3. `解析文本/*.txt` → 标准正文，用于查"清点档案本身有没有漏"

用法：python scripts/audit_kb_coverage.py
      python scripts/audit_kb_coverage.py --detail
"""
import argparse
import glob
import json
import os
import re

ROOT = r"D:/work/projects/req-parser"
KB_DIR = os.path.join(ROOT, "docs", "04-国标知识库")
RAW = r"D:/work/projects/国标"
INV = os.path.join(RAW, "符号清点_待确认")
TXT = os.path.join(RAW, "解析文本")


def load_kb():
    """收集知识库所有条目及其 evidence（归一成绝对路径）。"""
    items = []
    for fn, key in (("symbols.json", "symbols"), ("conventions.json", "entries")):
        p = os.path.join(KB_DIR, fn)
        if not os.path.exists(p):
            continue
        d = json.load(open(p, encoding="utf-8"))
        for sid, v in (d.get(key) or {}).items():
            if not isinstance(v, dict):
                continue
            ev = v.get("evidence") or ""
            ev_norm = os.path.normcase(os.path.abspath(ev.replace("/", os.sep))) if ev else ""
            items.append({
                "file": fn, "id": sid, "ev": ev_norm, "ev_raw": ev,
                "title": v.get("cn_name") or v.get("title") or "",
                "std": (v.get("source") or {}).get("std") or v.get("std") or "",
                "confirmed": v.get("confirmed"),
            })
    return items


def scan_inventory():
    """扫清点档案，返回 [(标准目录, code, name, md路径)]"""
    out = []
    for d in sorted(glob.glob(os.path.join(INV, "*"))):
        if not os.path.isdir(d):
            continue
        dname = os.path.basename(d)
        lay = os.path.join(d, "layout.json")
        rows = []
        if os.path.exists(lay):
            try:
                j = json.load(open(lay, encoding="utf-8"))
                for r in j.get("rows") or []:
                    rows.append((r.get("code"), r.get("name") or r.get("ocr_name")))
            except Exception:
                pass
        mds = sorted(x for x in glob.glob(os.path.join(d, "*.md"))
                     if os.path.basename(x).lower() != "readme.md")
        if rows:
            # 用 layout 的行序去配 md（md 名形如 S01_直径.md）
            for code, name in rows:
                hit = [m for m in mds if os.path.basename(m).startswith(str(code) + "_")]
                md = hit[0] if hit else None
                out.append((dname, code, name, md))
            # layout 里没有的 md 也补上（可能是后加的）
            used = {os.path.basename(o[3]) for o in out if o[0] == dname and o[3]}
            for m in mds:
                if os.path.basename(m) not in used:
                    out.append((dname, None, os.path.basename(m)[:-3], m))
        else:
            for m in mds:
                base = os.path.basename(m)[:-3]
                code = base.split("_")[0] if "_" in base else None
                name = base.split("_", 1)[1] if "_" in base else base
                out.append((dname, code, name, m))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--detail", action="store_true")
    a = ap.parse_args()

    kb = load_kb()
    ev_set = {k["ev"] for k in kb if k["ev"]}
    inv = scan_inventory()

    print("知识库条目 %d（symbols + conventions），带 evidence 的 %d" % (
        len(kb), sum(1 for k in kb if k["ev"])))
    print("清点档案条目 %d（%d 个标准目录）" % (len(inv), len(set(x[0] for x in inv))))
    print()

    # 按标准目录分组对照
    from collections import defaultdict
    by_std = defaultdict(list)
    for dname, code, name, md in inv:
        by_std[dname].append((code, name, md))

    tot_in = tot_out = 0
    missing_all = []
    print("%-52s %5s %5s %5s" % ("标准目录", "清点", "已收", "未收"))
    print("-" * 72)
    for dname in sorted(by_std):
        rows = by_std[dname]
        inn, outn = 0, 0
        for code, name, md in rows:
            key = os.path.normcase(os.path.abspath(md.replace("/", os.sep))) if md else ""
            if key and key in ev_set:
                inn += 1
            else:
                outn += 1
                missing_all.append((dname, code, name, md))
        tot_in += inn
        tot_out += outn
        flag = "" if outn == 0 else "  ← %d 条未收" % outn
        print("%-52s %5d %5d %5d%s" % (dname[:50], len(rows), inn, outn, flag))
    print("-" * 72)
    print("%-52s %5d %5d %5d" % ("合计", tot_in + tot_out, tot_in, tot_out))
    print()

    if missing_all:
        print("=== 未收录明细 ===")
        cur = None
        for dname, code, name, md in missing_all:
            if dname != cur:
                print("\n[%s]" % dname)
                cur = dname
            print("   %-6s %-30s %s" % (code or "-", str(name)[:30],
                                        os.path.basename(md) if md else "（无 md）"))
    else:
        print("=== 全部已收录，0 条遗漏 ===")
    print()

    # 反向检查：知识库有、清点档案找不到的（可能是编的）
    print("=== 反向检查：知识库的 evidence 能否对上清点档案 ===")
    inv_paths = {os.path.normcase(os.path.abspath(md.replace("/", os.sep)))
                 for _d, _c, _n, md in inv if md}
    orphan = [k for k in kb if k["ev"] and k["ev"] not in inv_paths]
    print("  对不上的条目: %d" % len(orphan))
    for k in orphan[:10]:
        print("    %-24s %s" % (k["id"], str(k["ev_raw"])[-64:]))
    print()

    # 解析文本的覆盖
    print("=== 解析文本（标准正文）覆盖 ===")
    txts = sorted(glob.glob(os.path.join(TXT, "*.txt")))
    stds_with_inv = {x[0] for x in inv}
    print("  txt 文件 %d 份" % len(txts))
    # 每个清点目录对应一份标准 PDF/文本，检查有没有正文
    no_txt = []
    for dname in sorted(stds_with_inv):
        num = re.search(r"(\d{4})", dname)
        key = num.group(1) if num else dname[:6]
        hit = [t for t in txts if key in os.path.basename(t)]
        if not hit:
            no_txt.append(dname)
    print("  找不到对应正文的清点目录: %d" % len(no_txt))
    for x in no_txt[:8]:
        print("    ", x)
    return 0


if __name__ == "__main__":
    main()
