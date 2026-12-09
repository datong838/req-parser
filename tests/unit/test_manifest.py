# -*- coding: utf-8 -*-
"""manifest（方案 §8.3「每图必出，进 manifest」）。

manifest 不是"再写一个 JSON"，它回答三个契约与覆盖度都答不了的问题：

    这份结论对应哪个文件？我能不能复现？目录里还有没有没登记的东西？

四条最要紧的断言：
  1. 输入哈希与 doc_id 一致 —— 不一致说明结论与图纸失联（换过文件/拿错输入）
  2. 输出哈希可校验 —— 事后被改能发现
  3. manifest 不登记自己 —— 否则循环哈希
  4. 目录里多出的文件要报 untracked —— D② 的另一面：丢项和多项都得看见
"""

import io
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import manifest as mf  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def doc(doc_id="abc123def4567890-p1"):
    return {
        "schema_version": "1.1.0", "doc_id": doc_id,
        "parts": [{"part_id": "T01"}], "features": [{"fid": "F001"}, {"fid": "F002"}],
        "tech_reqs": [{"idx": 1}], "heat_treatment": [{"value": "淬火"}],
        "views": [{"view_id": "V1"}],
        "deferred": ["projection_inference", "shape_semantics"],
        "quality": {"cgr": 0.4615},
        "provenance_meta": {"parser_version": "0.10.0", "cfg_hash": "x",
                            "ts": "2026-11-26T18:00:00+08:00"},
    }


def cov():
    return {"verdict": "BLOCKED",
            "stats": {"scope": "full", "cgr_full": 0.4615, "cs_fail": 2},
            "rows": [{"row": "特征kind与计数", "level": "CS", "status": "fail",
                      "expected": 39, "found": 18, "unknown": 21, "conflict": 0},
                     {"row": "几何公差框格与基准", "level": "CS", "status": "n/a",
                      "expected": 0, "found": 0, "unknown": 0, "conflict": 0},
                     {"row": "热处理", "level": "BS", "status": "fail",
                      "expected": 3, "found": 0, "unknown": 0, "conflict": 0}],
            "blocking": ["CS/特征kind与计数：expected 39 / found 18"]}


tmp = tempfile.mkdtemp(prefix="manifest_")
try:
    src = os.path.join(tmp, "in.dxf")
    io.open(src, "w", encoding="utf-8").write("DXF-CONTENT-1")
    real_sha = mf.sha256_of(src)

    out2 = os.path.join(tmp, "contract.json")
    io.open(out2, "w", encoding="utf-8").write('{"a":1}')
    out3 = os.path.join(tmp, "coverage.json")
    io.open(out3, "w", encoding="utf-8").write('{"b":2}')

    d = doc(doc_id=real_sha[:16] + "-p1")
    m = mf.build(d, cov(), outdir=tmp, inputs=[src], outputs=[out2, out3],
                 deliverable=False)
    check("输入登记了哈希与大小",
          m["inputs"] and m["inputs"][0]["sha256"] == real_sha)
    check("输出登记了两个文件", len(m["outputs"]) == 2)
    check("manifest 不登记自己（无循环哈希）",
          all("manifest.json" not in o["path"] for o in m["outputs"]))
    check("doc_id 与输入哈希一致 → doc_id_matches_input=True",
          m["doc_id_matches_input"] is True)

    b = mf.build(doc(doc_id="ffffffffffffffff-p1"), cov(), outdir=tmp,
                 inputs=[src], outputs=[out2])
    check("doc_id 与输入哈希不一致 → False（结论与图纸失联）",
          b["doc_id_matches_input"] is False)

    check("覆盖度摘要进 manifest（11 行的 key 子集，不是全量拷贝）",
          m["coverage"]["rows"] and set(m["coverage"]["rows"][0]) ==
          {"row", "level", "status", "expected", "found", "unknown", "conflict"},
          str(list(m["coverage"]["rows"][0])))
    check("CS/BS 失败项在 manifest 里单列，不用翻 coverage.json",
          m["coverage"]["cs_fail"] == ["特征kind与计数"]
          and m["coverage"]["bs_fail"] == ["热处理"], str(m["coverage"]["cs_fail"]))
    check("counts 齐全（parts/features/tech_reqs/heat_treatment/views）",
          m["counts"] == {"parts": 1, "features": 2, "tech_reqs": 1,
                          "heat_treatment": 1, "views": 1}, str(m["counts"]))
    check("deliverable=False 写进清单（与交付闸门一致）", m["deliverable"] is False)

    mp = mf.write(m, os.path.join(tmp, "manifest.json"))
    v = mf.verify(mp)
    check("刚写完：校验通过", v["ok"] and not v["untracked"], str(v))

    # 输出被改
    io.open(out2, "w", encoding="utf-8").write('{"a":999}')
    v = mf.verify(mp)
    check("输出被改 → changed 里点名", v["ok"] is False
          and any("contract.json" in c for c in v["changed"]), str(v))

    # 输出被删
    os.remove(out3)
    v = mf.verify(mp)
    check("输出被删 → missing 里点名", v["ok"] is False
          and any("coverage.json" in x for x in v["missing"]), str(v))

    # 目录里多出没登记的文件
    io.open(os.path.join(tmp, "stray.txt"), "w", encoding="utf-8").write("x")
    v = mf.verify(mp)
    check("多出未登记文件 → untracked（丢项与多项都要看见）",
          "stray.txt" in v["untracked"], str(v))

    # 输入被替换（同名不同内容）
    io.open(src, "w", encoding="utf-8").write("DXF-CONTENT-2")
    v = mf.verify(mp)
    check("输入被替换 → changed 里标注『输入被替换』",
          any("输入被替换" in c for c in v["changed"]), str(v))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 真实产物 ============
REAL = os.path.join(ROOT, "out", "needs_review", "0e8393aa2a12516a-p1", "manifest.json")
if os.path.exists(REAL):
    rm = json.load(io.open(REAL, encoding="utf-8"))
    check("真实产物：doc_id 与输入哈希一致", rm["doc_id_matches_input"] is True)
    check("真实产物：可交付=False（覆盖度 BLOCKED）", rm["deliverable"] is False)
    # 4 条：kind 无确认 / 公差单源推断 / 材料 conflict / 2 个 conflict 叶子
    # 12 行（+材料互证）/ 5 条 CS（材料互证行如报告 conflict）
    check("真实产物：覆盖度 12 行摘要 + 5 条 CS 失败",
          len(rm["coverage"]["rows"]) == 12 and len(rm["coverage"]["cs_fail"]) == 5,
          "%d / %d %s" % (len(rm["coverage"]["rows"]),
                          len(rm["coverage"]["cs_fail"]), rm["coverage"]["cs_fail"]))
    rv = mf.verify(REAL)
    check("真实产物：当前校验通过", rv["ok"], str(rv))

print("MANIFEST TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
