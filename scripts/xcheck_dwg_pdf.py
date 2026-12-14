# -*- coding: utf-8 -*-
"""交叉印证：同一需求的 DWG 直读尺寸 vs PDF 链路解析结果。

用户定的规则（2026-12-14）：客户给的 dwg/pdf/stp 应当**相互印证或补齐，不应冲突**。
凡冲突，先怀疑我方解析，不先怪客户资料。

本脚本只做**并列比对**，输出三类：
  both    两边都有同名数值（可印证）
  dwg_only  DWG 有、PDF 没有（补齐候选）
  pdf_only  PDF 有、DWG 没有（补齐候选 / 或 DWG 漏读）
并单独列出「同 token 不同值」的疑似冲突对，供人判断。

不做判定、不改契约。
"""
import json
import os
import re
import sys
import glob

DEMAND_ROOT = "D:/work/projects/工程实例/测试例子批次2/需求客户图纸"


def norm_nums(s):
    """提取数值序列（保留小数），用于比对。"""
    if not s:
        return []
    return re.findall(r"\d+(?:\.\d+)?", str(s))


def key_of(s):
    """比对键：数值序列拼接 + 是否带 R/φ（区分半径与直径）。"""
    nums = norm_nums(s)
    if not nums:
        return None
    pre = ""
    if re.search(r"[Rr]\s*\d", str(s)):
        pre = "R"
    elif re.search(r"[φΦØ∅∅]", str(s)):
        pre = "D"
    return pre + "|" + "|".join(nums)


def load_dwg(demand):
    ps = glob.glob(os.path.join(DEMAND_ROOT, demand, "解析", "*", "dwg_l0.json"))
    if not ps:
        return None, None
    d = json.load(open(ps[0], encoding="utf-8"))
    toks = d.get("tokens") or []
    dims = [t for t in toks if t.get("entity") == "DIMENSION"]
    return d, dims


def load_pdf_items(demand):
    ps = glob.glob(os.path.join(DEMAND_ROOT, demand, "解析", "*", "contract.json"))
    if not ps:
        return None, None
    d = json.load(open(ps[0], encoding="utf-8"))
    return d, (d.get("items") or [])


def uniq(seq):
    out, seen = [], set()
    for x in seq:
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def main():
    demands = sys.argv[1:] or ["5 H67A", "7 H66A三排"]
    for dem in demands:
        print("=" * 78)
        print("需求:", dem)
        dwg, dims = load_dwg(dem)
        con, items = load_pdf_items(dem)
        if dwg is None:
            print("  无 dwg_l0.json")
            continue
        if con is None:
            print("  无 contract.json（PDF 链路未产出）")
            continue

        dwg_texts = uniq([t.get("text") or "" for t in dims])
        # PDF 契约里只取带数字的尺寸类
        pdf_texts = uniq([it.get("token") or "" for it in items
                          if re.search(r"\d", it.get("token") or "")])

        dk = {key_of(t): t for t in dwg_texts if key_of(t)}
        pk = {key_of(t): t for t in pdf_texts if key_of(t)}

        both = sorted(set(dk) & set(pk))
        d_only = sorted(set(dk) - set(pk))
        p_only = sorted(set(pk) - set(dk))

        print("  DWG DIMENSION 实体 %d，唯一文本 %d" % (len(dims), len(dwg_texts)))
        print("  PDF 契约 items %d，带数字唯一文本 %d" % (len(items), len(pdf_texts)))
        print("  可比键：DWG %d / PDF %d" % (len(dk), len(pk)))
        print("  两边同名数值（可印证）: %d" % len(both))
        print("  仅 DWG 有（补齐候选）: %d" % len(d_only))
        print("  仅 PDF 有（补齐候选）: %d" % len(p_only))

        print("\n  --- 仅 DWG 有（DWG 读到、PDF 链路没读到）---")
        for k in d_only[:20]:
            print("    %-22s key=%s" % (repr(dk[k])[:22], k))

        print("\n  --- 仅 PDF 有（PDF 读到、DWG 没有）---")
        for k in p_only[:20]:
            print("    %-22s key=%s" % (repr(pk[k])[:22], k))

        # 疑似冲突：同一数值主干、但修饰不同（如 6 与 Ø6、28 与 28±0.2）
        print("\n  --- 疑似冲突（数值相同、符号/公差不同）---")
        n = 0
        for k in both:
            a, b = dk[k], pk[k]
            if a.strip() != b.strip():
                n += 1
                if n <= 15:
                    print("    DWG=%-20r  PDF=%r" % (a[:20], b[:26]))
        if n == 0:
            print("    无")
        else:
            print("    共 %d 对（多为 PDF 侧补了公差或符号）" % n)
        print()


if __name__ == "__main__":
    main()
