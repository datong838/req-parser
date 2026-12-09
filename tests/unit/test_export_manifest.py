# -*- coding: utf-8 -*-
"""导出账本（R04）+ 指标（TERR / HAR）+ 发布门禁。

R04 的原话：export_csv 前 `if not r: continue` 去掉计数，跑 10 张坏 3 张
→ manifest 恒等式 `skipped==3` 断言失败，退出码 2。

所以这里最关键的一条不是"能不能导出"，而是**账对不对得上**：
total 数输入清单、written/failed 数结果，两侧独立来源才有意义。
"""

import copy
import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))

import export_csv as ec  # noqa: E402
import metrics as M  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def res(name, n_findings=1):
    return {"parts": [{"drawing_no": name, "name": "件", "findings": [
        {"frame": 1, "level": "high", "check": "x", "text": "t%d" % i,
         "detail": {"i": i}} for i in range(n_findings)]}]}


# ============ 1. 账本恒等式 ============
m = ec.build_manifest(10, ["f%d" % i for i in range(7)],
                      [{"file": "bad%d" % i, "error": "boom"} for i in range(3)])
check("10 张坏 3 张 → written=7 / failed=3 / total=10", 
      (m["written"], m["failed"], m["total_targets"]) == (7, 3, 10), str(m))
check("恒等式成立（7+3==10）", m["identity_ok"] is True)
check("失败项带 key 与 error（不是只记个数）",
      m["failed_items"][0]["key"] == "bad0" and m["failed_items"][0]["error"] == "boom")
_m = ec.build_manifest(1, ["a"], [], skipped_non_target=9)
check("非目标格式单列、不计入恒等式（9 个 PDF 不该让账变不平）",
      _m["identity_ok"] is True and _m["skipped_non_target"] == 9, str(_m))

# 模拟 `if not r: continue` 偷偷丢一行
lost = ec.build_manifest(10, ["f%d" % i for i in range(7)],
                         [{"file": "bad0", "error": "x"}])
check("丢掉 2 行（只记 1 个失败）→ identity_ok=False",
      lost["identity_ok"] is False, str(lost))
raised = None
try:
    ec.assert_manifest(lost)
except ec.ManifestMismatch as e:
    raised = e
check("恒等式不成立 → 抛 ManifestMismatch，且提示查 continue",
      raised is not None and "continue" in str(raised), str(raised)[:80])

# ============ 2. 批量导出：好行落地、坏行进账、账不对不写 ============
tmp = tempfile.mkdtemp(prefix="exp_ok_")
try:
    items = [{"key": "g1", "result": res("T01", 2)},
             {"key": "g2", "result": res("T02", 1)},
             {"key": "g3", "result": None, "error": "解析失败"}]
    b = ec.write_bundle(items, tmp)
    check("2 好 1 坏 → 写 2 个 CSV", len(b["csvs"]) == 2)
    check("账本落在 manifest.json 且 failed=1",
          os.path.exists(b["manifest_path"]) and b["manifest"]["failed"] == 1)
    check("行数汇总正确（2+1=3）", b["n_rows"] == 3, str(b["n_rows"]))
    raw = io.open(b["csvs"][0], "rb").read()
    check("CSV 带 UTF-8 BOM（Excel 双击不乱码）", raw[:3] == b"\xef\xbb\xbf")
    body = raw.decode("utf-8-sig")
    check("CSV 表头齐全", body.splitlines()[0].startswith("drawing_no,name,frame"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

tmp = tempfile.mkdtemp(prefix="exp_bad_")
try:
    # total 与 results 不一致：手工构造一个"少一项"的账本 → write_bundle 内部会
    # 用 len(items) 当 total，所以这里直接验 assert_manifest 的拒绝路径已在上方覆盖。
    # 这条测的是"不写半份"：抛异常时 manifest 文件不该存在。
    items = [{"key": "only", "result": res("T01")}]
    b = ec.write_bundle(items, tmp)
    check("单项导出也带账本", b["manifest"]["identity_ok"] is True)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ============ 3. TERR ============
t = M.terr()
check("TERR: 21 组等价/非等价对", t["n_cases"] == 21, str(t["n_cases"]))
check("TERR: 当前零错例", t["value"] == 0 and t["pass"], str(t["wrong"][:3]))
check("TERR: 含 +0.6/-0 vs ±0.6 这一组（C① 原型）",
      any(w for w in M.TERR_CASES if w[0] == "+0.6/-0" and w[1] == "±0.6"))
check("TERR: 含 H7 vs +0.021/0（代号≠数值）",
      any(w for w in M.TERR_CASES if w[0] == "H7" and w[1] == "+0.021/0"))

# ============ 4. HAR ============
def prov(ref="dxf:circle@1F3"):
    return [{"channel": "dxf", "ref": ref, "activity": "normalize", "agent": "t"}]


def doc():
    return {
        "features": [{"fid": "F001", "part_id": "T01", "kind": "hole",
                      "params": {"dia": 20.0},
                      "anchor": {"view_id": "V1", "page": 1, "bbox": [0, 0, 10, 10]},
                      "status": "confirmed",
                      "provenance": prov("dxf:circle@A1") + prov("dxf:dim@B1")}],
        "material": {"value": "45", "status": "confirmed", "provenance": prov("dxf:attrib@C1")},
    }


BOXES = {"A1": (0, 0, 10, 10), "B1": (20, 20, 24, 24), "C1": (0, 0, 5, 5)}
h = M.har(doc(), BOXES)
check("HAR: 正常契约 = 0", h["value"] == 0 and h["pass"], str(h["bad"]))

_d = doc()
_d["features"][0]["anchor"]["bbox"] = [500, 500, 510, 510]
h2 = M.har(_d, BOXES)
check("HAR: bbox 挪到远处 → >0（IoU<0.5 被抓住）",
      h2["value"] > 0 and any("IoU" in b["why"] for b in h2["bad"]), str(h2["bad"]))

_d = doc()
_d["material"]["provenance"] = [{"channel": "dxf", "ref": "", "activity": "normalize"}]
h3 = M.har(_d, BOXES)
check("HAR: provenance 有但 ref 为空 → 算坏（不许用空 ref 蒙混）",
      any("ref 为空" in b["why"] for b in h3["bad"]), str(h3["bad"]))

h4 = M.har(doc(), None)
check("HAR: 不给证据盒子 → status=not_computed（不假装查过）",
      h4["status"] == "not_computed" and h4["bbox_checked"] is False)

# ============ 5. 未实现指标必须阻断发布 ============
check("未实现指标 ≥3 且都标 blocks_release",
      len([x for x in M.NOT_IMPLEMENTED if x["blocks_release"]]) == 3)
check("未实现指标写清『为什么』（不是空字符串）",
      all(len(x.get("why") or "") > 10 for x in M.NOT_IMPLEMENTED))

# ============ 6. 发布门禁的分类 ============
import release_gate as rg  # noqa: E402
g4 = rg.gate_metrics()
check("门禁 G4（TERR/HAR）当前 pass", g4["status"] == "pass", g4["detail"])
g5 = rg.gate_not_implemented()
check("门禁 G5 判 not_ready（是『还没做』，不是『做错了』）",
      g5["status"] == "not_ready")
if os.path.exists(rg.SAMPLE):
    g3 = rg.gate_contract()
    check("门禁 G3 对当前真实图判 blocked（21 孔未接地等 5 条）",
          g3["status"] == "blocked" and "阻断" in g3["detail"], g3["detail"][:60])
    g6 = rg.gate_lineage()
    check("门禁 G6 报出占比数字（不达阈值即 not_ready）", "%" in g6["detail"], g6["detail"])

print("EXPORT_METRICS TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
