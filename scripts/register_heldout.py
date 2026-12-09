# -*- coding: utf-8 -*-
"""留出集登记：只记录**元数据**，不读几何、不做任何判据调整。

为什么要这一步
--------------
留出集的价值全在"开发时没见过"。一旦有人（包括我）中途替换、改名、另存，
它就悄悄退化成开发集。所以登记时把 大小 + MD5 焊死，
以后每次跑 VAL 前先校验哈希：对不上 → 不是当初那批图 → 拒绝打分。

只记录什么
----------
路径 / 大小 / MD5 / 扩展名 / 所属组。**不记录内容**（不打开 DXF 读实体、
不 OCR、不解析）。元数据不构成"看过内容"。

目录层次（实测）
----------------
    测试例子批次2/
      结果内部图纸/          ← 类别：internal（车间用图，DWG）
        1 VW416-6/          ← 组：一个产品
        2 M50/
        ...
      需求客户图纸/          ← 类别：demand（客户原始资料，PDF/STP/DWG）
        1 VW416/
        2 M50/
        ...

两侧的组名并不完全一致（`1 VW416` vs `1 VW416-6`、`4 Blanc` vs `4 Blamc`、
`9 761` vs `9 761外管`），所以**按组号（数字前缀）归并**，两侧真实目录名另存备查。

第 1 组 VW416 与开发集 `工程实例/测试例子/` **字节相同**（MD5 已验），
不是留出集，必须排除；排除理由与哈希一起写进 manifest，留作凭据。

用法
----
    python scripts/register_heldout.py "D:/work/projects/工程实例/测试例子批次2" \
        --out tests/validate/heldout_manifest.json
"""

import argparse
import hashlib
import io
import json
import os
import re
import sys

SCHEMA = "HeldoutSet/1"
DOC_EXT = {".dxf", ".dwg", ".pdf", ".stp", ".step", ".igs", ".iges", ".prt", ".catpart"}
DEFAULT_EXCLUDE = ["1"]          # 组号；第 1 组与开发集重复


def md5_of(path, chunk=1 << 20):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def classify(name):
    if "需求" in name or "客户" in name:
        return "demand"
    if "结果" in name or "内部" in name:
        return "internal"
    return "other"


def group_no(name):
    """取目录名的数字前缀作为组号；没有数字则用原名。"""
    m = re.match(r"\s*(\d+)", name)
    return m.group(1) if m else name.strip()


def collect_files(d):
    out = []
    for base, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x != "__MACOSX"]
        for fn in sorted(files):
            if fn.startswith("._") or fn == ".DS_Store":
                continue
            p = os.path.join(base, fn)
            ext = os.path.splitext(fn)[1].lower()
            if ext not in DOC_EXT:
                continue
            out.append({"rel": os.path.relpath(p, d), "ext": ext.lstrip("."),
                        "size": os.path.getsize(p), "md5": md5_of(p)})
    return out


def scan(root):
    """→ {"<组号>": {"names": {...}, "demand": [...], "internal": [...]}}"""
    if not os.path.isdir(root):
        raise SystemExit("目录不存在：%s" % root)
    by = {}
    for batch in sorted(os.listdir(root)):
        bdir = os.path.join(root, batch)
        if not os.path.isdir(bdir) or batch == "__MACOSX":
            continue
        kind = classify(batch)
        subs = [d for d in sorted(os.listdir(bdir))
                if os.path.isdir(os.path.join(bdir, d)) and d != "__MACOSX"]
        if not subs:                      # 兼容"没有子目录"的平铺结构
            subs = [""]
        for sub in subs:
            gdir = os.path.join(bdir, sub) if sub else bdir
            label = sub or batch
            gno = group_no(label)
            g = by.setdefault(gno, {"names": {}, "demand": [], "internal": []})
            g["names"][kind] = label
            g[kind].extend(collect_files(gdir))
    return by


def sort_key(gno):
    return (0, int(gno)) if gno.isdigit() else (1, gno)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--out", default=os.path.join("tests", "validate",
                                                 "heldout_manifest.json"))
    ap.add_argument("--exclude", nargs="*", default=DEFAULT_EXCLUDE,
                    help="排除的组号（与开发集重复的组）")
    args = ap.parse_args()

    by = scan(args.root)
    excluded, kept = [], []
    for gno in sorted(by, key=sort_key):
        g = by[gno]
        item = {"id": gno, "names": g["names"],
                "demand": g["demand"], "internal": g["internal"]}
        if gno in set(args.exclude):
            excluded.append({
                "id": gno, "names": g["names"],
                "reason": "与开发集 工程实例/测试例子/ 字节一致（MD5 相同），非留出集",
                "files": [{"rel": f["rel"], "md5": f["md5"]}
                          for f in (g["demand"] + g["internal"])],
            })
        else:
            kept.append(item)

    counts = {"groups": len(kept), "excluded": len(excluded),
              "demand": sum(len(g["demand"]) for g in kept),
              "internal": sum(len(g["internal"]) for g in kept)}
    counts["files"] = counts["demand"] + counts["internal"]
    counts["by_ext"] = {}
    for g in kept:
        for f in g["demand"] + g["internal"]:
            counts["by_ext"][f["ext"]] = counts["by_ext"].get(f["ext"], 0) + 1

    doc = {
        "schema": SCHEMA,
        "root": os.path.abspath(args.root),
        "note": ("留出集：仅登记元数据（路径/大小/MD5），不记录内容。"
                 "跑 VAL 前必须校验哈希，对不上即拒绝打分。"
                 "结果只用于打分，不得据此修改判据。"),
        "excluded": excluded,
        "groups": kept,
        "counts": counts,
    }
    out = args.out
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with io.open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)

    print("留出集登记完成：%s" % out)
    print("  组 %d（排除 %d）｜ 需求侧 %d 件 ｜ 结果侧 %d 件 ｜ 合计 %d"
          % (counts["groups"], counts["excluded"], counts["demand"],
             counts["internal"], counts["files"]))
    print("  类型分布：%s" % (", ".join("%s×%d" % (k, v)
                                   for k, v in sorted(counts["by_ext"].items())) or "—"))
    for g in kept:
        print("  ✅ 组%-3s %-14s 需求 %d ｜ 结果 %d"
              % (g["id"], (g["names"].get("demand") or g["names"].get("internal") or ""),
                 len(g["demand"]), len(g["internal"])))
    for e in excluded:
        print("  ⛔ 组%-3s %-14s 已排除：%s"
              % (e["id"], e["names"].get("internal", ""), e["reason"]))


if __name__ == "__main__":
    sys.exit(main())
