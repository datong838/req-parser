# -*- coding: utf-8 -*-
"""语义覆盖度探针：待人工 86 条的 token，有多少能被国标知识库「看懂」。

## 用户的判断（2026-12-14）

「你不是已经有了国标语义知识库？解析过程中，对每个完整语义的解析一定要用上国标。
否则即使你看到了、看清晰了，你不知道是什么意思。VLM 只管看清，他看不懂意思的。
所以所有的解析都要保证看清了、看懂了，但是你不需要做决策。」

这是对的分层：**VLM 负责「看清」，知识库负责「看懂」，决策留给人。**

## 现状（本脚本要量化的事）

`docs/04-国标知识库/symbols.json` 有 40 条符号（尺寸注法 16 / 几何公差 19 / 表面结构 5），
但**解析链路里一处都没引用**（只有 src/kb/__init__.py 和构建脚本读它）。
也就是说：链路能读出 `1650.6±0.4`，但没有哪一步告诉它「这个 1 是焊接符号里的序号」。

本脚本统计：86 条的 token 里含哪些符号、知识库能否命中、命不中的是什么。
**只统计，不改代码、不下判定。**

用法：python scripts/probe_semantics_coverage.py
"""
import json
import re
import sys

ROOT = r"D:/work/projects/req-parser"
KB = ROOT + "/docs/04-国标知识库/symbols.json"
REREAD = ROOT + "/docs/04-国标知识库/tables/reread_semantic.json"


def load_symbols():
    d = json.load(open(KB, encoding="utf-8"))
    syms = d.get("symbols") or {}
    chars = {}          # 字符/标记 → 符号 id
    for sid, v in syms.items():
        if not isinstance(v, dict):
            continue
        for c in (v.get("canonical"),):
            if c:
                chars[c] = sid
        for a in (v.get("aliases") or []):
            if a:
                chars[a] = sid
    return syms, chars


# 图纸上常见、但当前知识库**没有**登记的记号（本脚本要证实这一点，不是猜）
SUSPECT = {
    "▽": "焊接符号（GB/T 324）",
    "▷": "焊接符号变体",
    "△": "焊接/形位符号变体",
    "⊕": "位置度变体/特殊记号",
    "①": "序号圈",
    "Ⓜ": "材料条件·最大实体（GB/T 1182 第 8 章）",
    "(M)": "材料条件·最大实体（文字写法）",
    "~": "范围（GB/T 4458.4）",
    "<>": "CAD 测量值占位符",
}

# 尺寸/公差的成分（语言层，不是符号）
COMPONENT = [
    (r"±\s*\d", "对称公差 ±"),
    (r"\+\s*\d.*-\s*\d|/\s*-\s*\d", "不对称公差 +x/-y"),
    (r"^\d+-\d", "数量前缀 N-"),
    (r"[A-Z]{1,2}\d?$", "基准字母"),
    (r"\bM\b|\(\s*M\s*\)", "材料条件 M"),
]


def main():
    syms, chars = load_symbols()
    rows = json.load(open(REREAD, encoding="utf-8"))["rows"]
    print("知识库符号 %d 条；待人工 %d 条\n" % (len(syms), len(rows)))

    hit_syms = {}        # 命中的符号 id → 条数
    miss_chars = {}      # 未命中的记号 → 条数
    comp_cnt = {}
    fully_explained = 0
    partial = 0
    none_ok = 0
    unknown_rows = []

    for r in rows:
        tok = (r.get("token") or "").strip()
        if not tok:
            continue
        found_known, found_unknown = [], []
        # ① 字符级：知识库登记过的符号
        for ch, sid in chars.items():
            if ch and ch in tok:
                found_known.append(sid)
        # ② 未登记的记号
        for ch, guess in SUSPECT.items():
            if ch in tok:
                found_unknown.append(ch)
        # ③ 语言成分
        comps = [name for pat, name in COMPONENT if re.search(pat, tok)]

        for sid in set(found_known):
            hit_syms[sid] = hit_syms.get(sid, 0) + 1
        for ch in found_unknown:
            miss_chars[ch] = miss_chars.get(ch, 0) + 1
        for c in comps:
            comp_cnt[c] = comp_cnt.get(c, 0) + 1

        has_any = bool(found_known or comps)
        if found_unknown:
            partial += 1
            unknown_rows.append((r["idx"], tok, found_unknown, found_known, comps))
        elif has_any:
            fully_explained += 1
        else:
            none_ok += 1
            unknown_rows.append((r["idx"], tok, [], found_known, comps))

    print("=== 覆盖度 ===")
    print("  知识库能解释（符号或语言成分命中，且无未登记记号）: %d" % fully_explained)
    print("  含**未登记记号**（看不懂的部分）: %d" % partial)
    print("  既无符号也无成分（可能是孤立数字/文字）: %d" % none_ok)
    print()
    print("=== 知识库命中的符号 ===")
    for sid, n in sorted(hit_syms.items(), key=lambda x: -x[1]):
        v = syms.get(sid) or {}
        print("  %-32s %2d 次  canonical=%s" % (sid, n, v.get("canonical")))
    print()
    print("=== 知识库**没有**的记号（缺口）===")
    for ch, n in sorted(miss_chars.items(), key=lambda x: -x[1]):
        print("  %-6r %2d 次  推测：%s" % (ch, n, SUSPECT.get(ch, "")))
    print()
    print("=== 语言成分（尺寸/公差结构）===")
    for c, n in sorted(comp_cnt.items(), key=lambda x: -x[1]):
        print("  %-24s %2d 次" % (c, n))
    print()
    print("=== 举例：含未登记记号的条目 ===")
    for idx, tok, unk, kn, comps in unknown_rows[:18]:
        print("  #%-3d %-16r 未登记=%s 命中=%s 成分=%s" % (
            idx, tok[:16], unk, [k[:12] for k in kn], comps))
    return 0


if __name__ == "__main__":
    sys.exit(main())
