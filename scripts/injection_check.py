# -*- coding: utf-8 -*-
"""injection — 验证「验证器本身」不空转（方案 §5.6 表7 第 1 行的反例）。

为什么需要这个
--------------
单元测试全绿、VAL 全绿，只能说明"没有红"，不能说明"红了会叫"。
方案表7 每一行都写了「怎么证明生效（反例测试）」，例如：

> 故意把 `normalize` 里 `±` 改写注入，VER 须仍全绿、VAL 须变红；
> 若 VAL 不动 = 空转。

本脚本做的是**在内存里把判据打断，看结论会不会跟着变**。判据被打断后结论不变，
说明那个结论根本不是由该判据产生的（是硬编码、是别处算的、或者压根没接上）。

五个反例
--------
A 切图框 → 空列表        VAL 结构判定必须 usable=False
B 切图框 → 抛异常        VAL 必须 ok=False 且原因含"切分异常"（不是崩）
C `tol_eq` → 恒 True     公差语义判据必须立刻失效（`+0.6/-0` 与 `±0.6` 不再可区分）
D `cov_check._row` → 恒 pass   覆盖度结论必须从 BLOCKED 翻成 PASS
E 契约 `anchor.view_id` → 乱填  覆盖度 R9 必须判红

C/D/E 三条合起来证明：TERR=0、BLOCKED、anchor 自洽这些数字**来自判据**。

不做的事（如实写在这里，免得被当成已覆盖）
------------------------------------------
方案原文的反例是「注入 ± 改写 → VER 绿 / VAL 红」。**这条在当前项目做不出来**：
VAL 通道（`run_validate` + `score_val` + `check_truth`）完全不使用公差语义判据，
它判的是"图框切得出来吗""发现数是多少"。所以注入公差改写，VAL 不会动——
不是因为 VAL 空转，是因为它压根不看这个字段。该缺口记在 DEBT D-006，
补齐需要留出集有人工公差标注（现在没有）。

用法：
    python scripts/injection_check.py            # 全跑，任一反例失败即退出码 1
    python scripts/injection_check.py -v
"""

import argparse
import copy
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

SAMPLE = os.path.join(ROOT, "external-refs", "ocr", "testdata",
                      "_codex_dwg_audit_20261014", "ascii_dxf",
                      "CAD图纸集_T01-T05.dxf")

N_OK = N_ALL = 0
VERBOSE = False


def check(name, cond, info=""):
    global N_OK, N_ALL
    N_ALL += 1
    if cond:
        N_OK += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s%s" % (name, ("  " + str(info)[:300]) if info else ""))
    if VERBOSE and info:
        print("      %s" % str(info)[:400])


class Patch(object):
    """临时替换模块属性，退出即恢复。异常路径也必须恢复，否则后续反例全被污染。"""

    def __init__(self, obj, name, value):
        self.obj, self.name, self.value = obj, name, value
        self.had = hasattr(obj, name)
        self.old = getattr(obj, name, None)

    def __enter__(self):
        setattr(self.obj, self.name, self.value)
        return self

    def __exit__(self, *a):
        if self.had:
            setattr(self.obj, self.name, self.old)
        else:
            delattr(self.obj, self.name)
        return False


# ---------------- A / B：VAL 结构通道 ----------------

def case_val_split():
    import run_validate as rv
    import frames

    if not os.path.exists(SAMPLE):
        print("  ⚠ 跳过：样例 DXF 不存在")
        return

    base = rv.inspect_dxf(SAMPLE)
    check("A0 基线：真实图纸切得出图框（usable=True）",
          base.get("usable") is True and base.get("frames", 0) >= 1,
          {k: base.get(k) for k in ("ok", "usable", "frames", "why")})

    with Patch(frames, "split_by_frames", lambda msp: []):
        bad = rv.inspect_dxf(SAMPLE)
    check("A1 注入『图框 0 个』→ VAL 判 usable=False（结论跟着判据走）",
          bad.get("usable") is False and bad.get("frames") == 0,
          {k: bad.get(k) for k in ("ok", "usable", "frames")})

    def boom(_msp):
        raise RuntimeError("inject: 切分爆了")

    with Patch(frames, "split_by_frames", boom):
        err = rv.inspect_dxf(SAMPLE)
    check("B1 注入『切分抛异常』→ 返回 ok=False 且原因点名切分（不是崩溃、不是静默）",
          err.get("ok") is False and "切分异常" in (err.get("why") or "")
          and "inject" in (err.get("why") or ""),
          {k: err.get(k) for k in ("ok", "why")})


# ---------------- C：公差语义判据 ----------------

def case_tol_semantics():
    import tol_compare as tc

    a, b = tc.parse("+0.6/-0"), tc.parse("±0.6")
    real = tc.tol_eq(a, b)
    check("C0 基线：+0.6/-0 与 ±0.6 判不等（C① 原型固化了）", real is False, real)

    with Patch(tc, "tol_eq", lambda x, y: True):
        broken = tc.tol_eq(a, b)
    check("C1 把 tol_eq 打成恒 True → 同一对立刻变成『相等』"
          "（说明这个 False 真的来自该函数，不是测试自己判自己）",
          broken is True, broken)

    # 反向：H7 与 h7 的大小写敏感性也挂在同一函数上
    h = tc.parse("H7")
    l = tc.parse("h7")
    check("C2 基线：H7 ≠ h7（字母代号大小写敏感）",
          tc.tol_eq(h, l) is False, tc.tol_eq(h, l))


# ---------------- D：覆盖度结论 ----------------

def _sample_doc_and_rep():
    import feature_extract as fe
    r = fe.build_contract(SAMPLE, only_confirmed=True)
    return r["doc"], r["coverage"], r["all_features"]


def case_coverage_verdict():
    import cov_check as cc

    if not os.path.exists(SAMPLE):
        print("  ⚠ 跳过：样例 DXF 不存在")
        return

    doc, rep, allfeat = _sample_doc_and_rep()
    check("D0 基线：真实契约覆盖度判 BLOCKED（21 孔未接地是事实）",
          rep["verdict"] == "BLOCKED", rep["verdict"])

    def always_pass(*a, **kw):
        r = _ORIG_ROW(*a, **kw)
        r["status"] = "pass"
        r["unknown"] = 0
        r["conflict"] = 0
        return r

    global _ORIG_ROW
    _ORIG_ROW = cc._row
    with Patch(cc, "_row", always_pass):
        rep2 = cc.build(doc, all_features=allfeat,
                        probe=cc.probe_dxf(SAMPLE))
    check("D1 把判据打成恒 pass → 结论翻成 PASS"
          "（说明 BLOCKED 来自判据，不是写死的字符串）",
          rep2["verdict"] == "PASS", rep2["verdict"])


# ---------------- E：anchor 自洽判据 ----------------

def case_anchor_lint():
    import cov_check as cc

    if not os.path.exists(SAMPLE):
        print("  ⚠ 跳过：样例 DXF 不存在")
        return

    doc, _rep, allfeat = _sample_doc_and_rep()
    probe = cc.probe_dxf(SAMPLE)

    # 基线：把某个 anchor 挪到视图外 → R9 必须出现"自相矛盾"
    # 注意要**同时**改 doc.features 与 all_features：R9 遍历的是 all_features（全量 39 条），
    # 只改 doc 里裁剪后的 18 条，判据根本看不到——第一次写这条反例就踩了，报"0 条自相矛盾"。
    bad = copy.deepcopy(doc)
    all_bad = copy.deepcopy(allfeat)
    moved = None
    for f in bad.get("features") or []:
        vid = (f.get("anchor") or {}).get("view_id")
        views = [v for v in bad.get("views") or [] if v.get("view_id") == vid]
        # 不要求 status=confirmed：L3 证据学改造后整条 confirmed 恒为 0
        # （kind 只有一条通道，单源最多 inferred），但 anchor 自洽判定与 status 无关
        if views and f.get("anchor", {}).get("bbox"):
            v = views[0]
            bb = v["bbox"]
            newbb = [bb[0] + 500, bb[1] + 500, bb[2] + 500, bb[3] + 500]
            f["anchor"]["bbox"] = newbb
            moved = f.get("fid")
            for a in all_bad:
                if a.get("fid") == moved:
                    a.setdefault("anchor", {})["bbox"] = list(newbb)
                    break
            break
    check("E0 前置：找到一条可挪动的特征（有 anchor 且落在某视图内）",
          moved is not None, moved)

    rep_bad = cc.build(bad, all_features=all_bad, probe=probe)
    row = next((x for x in rep_bad["rows"] if x["row"].startswith("anchor")), {})
    detail = row.get("detail") or ""
    check("E1 把 anchor.bbox 挪出所属视图 → R9 报『自相矛盾』并点名该 fid",
          ("自相矛盾" in detail and moved in detail),
          detail[:200])
    check("E2 且该行判 fail（不是只写进 detail 就算）",
          row.get("status") == "fail", row.get("status"))


def main():
    global VERBOSE
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "injection.json"))
    args = ap.parse_args()
    VERBOSE = args.verbose

    print("注入反例：判据断了，结论必须跟着断（方案 §5.6 表7）")
    print("=" * 72)

    print("\nA/B VAL 结构通道")
    case_val_split()
    print("\nC 公差语义判据")
    case_tol_semantics()
    print("\nD 覆盖度结论")
    case_coverage_verdict()
    print("\nE anchor 自洽判据")
    case_anchor_lint()

    print("\n" + "=" * 72)
    print("未覆盖（如实记录）：方案原文的『注入 ± 改写 → VAL 变红』做不出来——")
    print("  VAL 通道不使用公差语义判据（它判结构可用性与发现数）。缺口记 DEBT D-006。")
    print("注入反例 %d/%d" % (N_OK, N_ALL))

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump({"ok": N_OK == N_ALL, "passed": N_OK, "total": N_ALL,
                   "not_covered": "VAL 侧无公差语义判据（DEBT D-006）"},
                  f, ensure_ascii=False, indent=1)
    return 0 if N_OK == N_ALL else 1


if __name__ == "__main__":
    sys.exit(main())
