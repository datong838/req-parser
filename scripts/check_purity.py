# -*- coding: utf-8 -*-
"""purity — 方案 §5.1「物理隔离」的两条墙 + §5.2 开工④。

三条判据，都是**边界不许越**，不是"代码写得好不好"：

1. **主线禁止反向依赖分支**（§5.1 ci.yml 第 1 行）
   `src/mainline/` 下任何 import 落到 `config/lineage.json` 的 audit 清单里 → 红。
   反面：审计侧可以 import 主线（它是消费者），单向依赖才是隔离。

2. **留出集不可写**（§5.2 开工④）
   `tests/validate/` 下登记在册的文件必须是只读。可写 → not pass。
   理由不是"怕误改"（哈希能查出改动），是**防偷看后顺手调参**：
   哈希只能证明"改过"，证明不了"看过"。

3. **留出集内容未变**（哈希复核）
   逐件比对 `heldout_manifest.json` 里登记的 size+MD5。
   这条才是硬的：文件属性可以改，哈希不能骗。

退出码：0 全过 ｜ 1 有红 ｜ 2 只有 not_ready（可写但内容未变）

用法：
    python scripts/check_purity.py
    python scripts/check_purity.py --fix-readonly     # 把留出集设成只读
"""

import argparse
import hashlib
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
LINEAGE = os.path.join(ROOT, "config", "lineage.json")
HOLDOUT = os.path.join(ROOT, "tests", "validate", "heldout_manifest.json")

RE_IMPORT = re.compile(r"^\s*(?:from\s+([A-Za-z_][\w.]*)\s+import|import\s+([A-Za-z_][\w.]*))",
                       re.M)


def _side_map():
    """→ {模块名: "mainline"/"audit"/"tool"}。以 lineage.json 为唯一来源。

    按 basename 建索引（模块标识可能是 `mainline/report/export_csv`，
    而 import 写的是 `mainline.report.export_csv` 或 `export_csv`）。
    """
    with io.open(LINEAGE, encoding="utf-8") as f:
        conf = json.load(f)
    out = {}
    for side in ("mainline", "audit", "tool"):
        for m in conf.get(side) or []:
            key = str(m).replace("\\", "/")
            out[key] = side
            out[key.split("/")[-1]] = side
    return out


def check_no_back_dep(src=None, side_map=None):
    """主线不许 import 审计侧模块。

    只看 `src/mainline/` 一棵树——那正是方案里"只许这里被 cli import"的目录。
    判据用 import 语句，不用"文件里出现 audit 字样"：后者会把注释和字符串也算进去
    （本文件自己的 docstring 里就有 "audit"，正是这种假阳性的例子）。
    """
    src = src or SRC
    sides = side_map if side_map is not None else _side_map()
    audit_names = {k for k, v in sides.items() if v == "audit"}
    base = os.path.join(src, "mainline")
    bad, scanned = [], 0
    if not os.path.isdir(base):
        return {"checked": 0, "violations": [], "note": "src/mainline/ 不存在"}
    for dirpath, _dirs, files in os.walk(base):
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, src).replace("\\", "/")
            scanned += 1
            with io.open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
            for m in RE_IMPORT.finditer(text):
                mod = (m.group(1) or m.group(2) or "").split(".")[0]
                full = (m.group(1) or m.group(2) or "")
                if mod in audit_names or full in audit_names:
                    ln = text.count("\n", 0, m.start()) + 1
                    bad.append({"file": rel, "line": ln, "import": full,
                                "why": "主线依赖了审计侧模块 %r" % full})
    return {"checked": scanned, "violations": bad}


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _holdout_entries(manifest=None):
    """→ [(绝对路径, 元数据)]。

    路径规则来自 manifest 自身：`root/<侧目录>/<组名>/<rel>`。
    侧目录映射与 `run_validate.py` 同源（"需求客户图纸"/"结果内部图纸"）——
    两处各写一份的结果是"校验脚本说 40 件都在，打分脚本说找不到"。
    """
    manifest = manifest or HOLDOUT
    if not os.path.exists(manifest):
        return []
    with io.open(manifest, encoding="utf-8") as f:
        m = json.load(f)
    root = m.get("root") or ""
    side_dir = {"demand": "需求客户图纸", "internal": "结果内部图纸"}
    out = []
    for g in m.get("groups") or []:
        for side in ("demand", "internal"):
            d = os.path.join(root, side_dir[side], g["names"].get(side) or g["id"])
            for it in g.get(side) or []:
                out.append((os.path.join(d, it["rel"]), it))
    return out


def check_holdout_integrity(manifest=None):
    """逐件复核 size + MD5。→ {n, missing, changed}

    **登记 0 件必须当错误**：清单结构变了却查不出来，这条检查就变成
    "永远绿的装饰"（本文件第一版就踩了——groups/files 键名猜错，报"40→0 件全过"）。
    """
    entries = _holdout_entries(manifest)
    if not entries:
        return {"n": 0, "missing": [], "changed": [],
                "error": "清单解析出 0 件——结构可能变了，检查本身失效"}
    missing, changed = [], []
    for p, it in entries:
        rel = os.path.relpath(p, os.path.dirname(os.path.dirname(p)))
        if not os.path.exists(p):
            missing.append(rel)
            continue
        if os.path.getsize(p) != it.get("size"):
            changed.append({"path": rel, "why": "大小 %s→%d"
                            % (it.get("size"), os.path.getsize(p))})
            continue
        if it.get("md5") and _md5(p) != it["md5"]:
            changed.append({"path": rel, "why": "MD5 不符"})
    return {"n": len(entries), "missing": missing, "changed": changed}


def holdout_files(manifest=None):
    return [p for p, _ in _holdout_entries(manifest) if os.path.exists(p)]


def writable_holdout(manifest=None):
    """→ 可写的留出集文件列表（空 = 全部只读）。"""
    return [p for p in holdout_files(manifest) if os.access(p, os.W_OK)]


def fix_readonly(manifest=None, allow_outside=False):
    """把留出集设成只读。**默认只动项目内的文件。**

    留出集登记的是 `D:\\work\\projects\\工程实例\\...` 下的真实客户图纸——
    那是用户自己的资料，不是本项目的产物。改它的文件属性必须由用户决定，
    脚本不许替用户做主（哪怕只是 +R）。所以项目外的文件只报不改。
    """
    n, skipped = 0, 0
    for p in holdout_files(manifest):
        inside = os.path.abspath(p).startswith(ROOT + os.sep)
        if not inside and not allow_outside:
            skipped += 1
            continue
        try:
            os.chmod(p, 0o444)
            if os.name == "nt":
                import subprocess
                subprocess.run(["attrib", "+R", p], capture_output=True, timeout=10)
            n += 1
        except Exception:                # noqa: BLE001 —— 失败要报，不能装扮成功
            print("  ⚠ 无法设为只读：%s" % p)
    return n, skipped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix-readonly", action="store_true",
                    help="把**项目内**的留出集设成只读（工程实例目录下的客户图纸不动）")
    ap.add_argument("--allow-outside", action="store_true",
                    help="连同项目外的留出集一起设只读（会改用户目录下真实图纸的属性，需你自己决定）")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "purity.json"))
    args = ap.parse_args()

    if args.fix_readonly:
        n, skipped = fix_readonly(allow_outside=args.allow_outside)
        print("已设只读：%d 个文件；跳过项目外 %d 个（要动请加 --allow-outside）"
              % (n, skipped))
    if args.allow_outside:
        print("⚠ 已按你的要求改动项目外文件属性：%d 个" % len(holdout_files()))

    dep = check_no_back_dep()
    integ = check_holdout_integrity()
    ro = writable_holdout()

    print("物理隔离检查（方案 §5.1 / §5.2 开工④）")
    print("=" * 72)
    print("1) 主线反向依赖")
    if dep.get("note"):
        print("   ⚠ %s" % dep["note"])
    else:
        print("   扫描 %d 个文件，违规 %d 条" % (dep["checked"], len(dep["violations"])))
        for v in dep["violations"]:
            print("   ❌ %s:%d  %s" % (v["file"], v["line"], v["why"]))

    print("2) 留出集内容（哈希复核）")
    if integ.get("error"):
        print("   ❌ %s" % integ["error"])
    else:
        print("   登记 %d 件 ｜ 缺失 %d ｜ 内容变 %d"
              % (integ["n"], len(integ["missing"]), len(integ["changed"])))
        for x in integ["missing"]:
            print("   ❌ 缺失：%s" % x)
        for c in integ["changed"]:
            print("   ❌ 变了：%s（%s）" % (c["path"], c["why"]))

    print("3) 留出集可写性（防偷看后调参）")
    if ro:
        print("   ⚠ %d/%d 个文件**可写**：哈希能查出改动，查不出'看过'"
              % (len(ro), len(holdout_files())))
        print("     → 修：python scripts/check_purity.py --fix-readonly")
    else:
        print("   ✅ 全部只读")

    report = {"dep": dep, "integrity": integ, "writable": len(ro),
              "holdout_files": len(holdout_files())}
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    hard = (bool(dep["violations"]) or bool(integ.get("error"))
            or bool(integ["missing"]) or bool(integ["changed"]))
    print("=" * 72)
    if hard:
        print("结论：❌ 有硬违规（依赖反向 / 留出集被改）")
        return 1
    if ro:
        print("结论：⚠ 内容完好，但留出集可写（not_ready）")
        return 2
    print("结论：✅ 三道墙全过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
