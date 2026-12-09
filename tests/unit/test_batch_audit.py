# -*- coding: utf-8 -*-
"""批量审核（scripts/batch_audit.py）单元测试。

三条纪律必须测到：
1. 失败不静默跳过（记进 errors、索引标红、退出码 1）
2. 非 DXF 文件显式计数（否则用户以为"整个目录都审过了"）
3. 顺序确定（文件排序后再跑）

用注入的假 runner，避免依赖真实 DXF 与耗时。
"""
import io
import json
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import batch_audit as ba  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def touch(path, text="0\nEOF\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True) if os.path.dirname(path) else None
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(text)


def fake_runner(path, outdir):
    os.makedirs(outdir, exist_ok=True)
    with io.open(os.path.join(outdir, "audit.html"), "w", encoding="utf-8") as f:
        f.write("<html>ok</html>")
    return {"result": {"n_frames": 2, "n_parts": 1,
                       "counts": {"total": 3, "high": 1, "diff": 1,
                                  "medium": 1, "info": 0}}}


# ============ 1. 文件枚举 ============
tmp = tempfile.mkdtemp(prefix="batch_")
touch(os.path.join(tmp, "a.dxf"))
touch(os.path.join(tmp, "sub", "b.DXF"))
touch(os.path.join(tmp, "__MACOSX", "c.dxf"))
touch(os.path.join(tmp, "note.txt"))          # 纯文本：不属于"像图纸"的文件，不计数
touch(os.path.join(tmp, "extra.pdf"))         # 像图纸但不是 DXF：计数
touch(os.path.join(tmp, ".hidden.dxf"))       # 隐藏：不处理，计数
files, n_skip = ba.iter_dxf(tmp)
names = [os.path.relpath(p, tmp).replace(os.sep, "/") for p in files]
check("枚举: 大小写扩展名都收（.dxf/.DXF）", names == ["a.dxf", "sub/b.DXF"], str(names))
check("枚举: __MACOSX 整个目录不进入", not any("__MACOSX" in x for x in names), str(names))
check("枚举: 隐藏文件不当作图纸", ".hidden.dxf" not in names)
check("枚举: 跳过项只计'像图纸'的文件（pdf + 隐藏 dxf）", n_skip == 2, str(n_skip))
check("枚举: 顺序确定（排序）", names == sorted(names), str(names))

# ============ 2. 正常批跑 ============
out = os.path.join(tmp, "_out")
s = ba.run_batch(tmp, outdir=out, runner=fake_runner)
check("批跑: 成功 2 / 失败 0", s["n_ok"] == 2 and s["n_failed"] == 0,
      "%s/%s" % (s["n_ok"], s["n_failed"]))
check("批跑: 汇总含图框/零件/发现数", s["entries"][0]["n_frames"] == 2
      and s["entries"][0]["total"] == 3, str(s["entries"][0]))
check("批跑: 每个文件有独立子目录", all(os.path.isdir(os.path.join(out, e["dir"]))
                                        for e in s["entries"]))

for fn in ("index.html", "index.csv", "summary.json"):
    check("批跑: 生成 %s" % fn, os.path.exists(os.path.join(out, fn)))

with io.open(os.path.join(out, "index.html"), encoding="utf-8") as f:
    idx = f.read()
check("索引: 每个文件一行链接", idx.count("<a href=") == 2, str(idx.count("<a href=")))
check("索引: 显式写了跳过的非 DXF 数", "跳过非 DXF 2 个" in idx, idx[:200])
check("索引: 链接指向各自子目录", "a/audit.html" in idx)

with io.open(os.path.join(out, "index.csv"), "rb") as f:
    raw = f.read()
check("索引 CSV: 带 BOM", raw.startswith(b"\xef\xbb\xbf"))

with io.open(os.path.join(out, "summary.json"), encoding="utf-8") as f:
    summ = json.load(f)
check("汇总 JSON: 可解析且字段齐全",
      summ["n_files"] == 2 and summ["n_skipped"] == 2 and summ["errors"] == [],
      str({k: summ[k] for k in ("n_files", "n_skipped", "errors")}))

# ============ 3. 失败不静默 ============
def flaky(path, outdir):
    if "b.DXF" in path:
        raise ValueError("模拟解析失败")
    return fake_runner(path, outdir)


s2 = ba.run_batch(tmp, outdir=os.path.join(tmp, "_out2"), runner=flaky)
check("失败: 计入 n_failed", s2["n_failed"] == 1, str(s2["n_failed"]))
check("失败: 记录文件名与错误类型",
      s2["errors"][0]["file"].endswith("b.DXF")
      and "ValueError" in s2["errors"][0]["error"], str(s2["errors"]))
check("失败: 其余文件仍然完成", s2["n_ok"] == 1, str(s2["n_ok"]))

with io.open(os.path.join(tmp, "_out2", "index.html"), encoding="utf-8") as f:
    idx2 = f.read()
check("失败: 索引里标出失败明细", "处理失败" in idx2 and "模拟解析失败" in idx2)

with io.open(os.path.join(tmp, "_out2", "summary.json"), encoding="utf-8") as f:
    summ2 = json.load(f)
check("失败: summary.json 里可追溯", len(summ2["errors"]) == 1)

# ============ 4. 真实目录（只验枚举，不跑审核） ============
def _samples_root():
    try:
        import settings
        return settings.get("samples_root")
    except Exception:
        return ""


root = _samples_root()
if not root or not os.path.isdir(root):
    print("SKIP -- 真实目录枚举（样本根目录不存在）")
else:
    real_files, real_skip = ba.iter_dxf(root)
    check("真实目录: 至少找到 1 个 DXF", len(real_files) >= 1, str(len(real_files)))
    check("真实目录: 跳过项显式计数（PDF 等）", real_skip >= 1, str(real_skip))
    check("真实目录: 不含 __MACOSX 下的文件",
          not any("__MACOSX" in p for p in real_files))

print("-" * 44)
print("BATCH TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                              "" if not _fail else "  失败: %s" % ", ".join(_fail)))
sys.exit(0 if not _fail else 1)
