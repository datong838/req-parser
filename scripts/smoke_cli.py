# -*- coding: utf-8 -*-
"""CLI 冒烟：在**留出集**上跑真实命令，确认它要么给出结果、要么明确拒绝。

为什么冒烟要用留出集的图
--------------------
单元测试里我造的数据永远"刚好能跑"。真实新图才会暴露：
单位不是毫米、图框不是块、图层名不一样、代理实体缺失……
冒烟就是拿这些"不配合"的图去撞命令行入口。

判定标准（两种合法结局，一种失败）
--------------------------------
1. **成功**（rc=0）     → 三件产物存在、非空、audit.json 可解析；
                          且"图框 0"必须在报告里显式标注（不许安静地交空报告）。
2. **明确拒绝**（rc≠0） → stderr 里必须出现可操作诊断
                          （含"图框""单位""未识别"等关键词）。
3. **失败**             → rc=0 却产出空报告 / rc≠0 却只说"出错了"。

用法
----
    python scripts/smoke_cli.py [--n 3]
"""

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DIAG_WORDS = ("图框", "单位", "未识别", "模板")


def pick_samples(n=3):
    rep = os.path.join(ROOT, "tests", "validate", "dxf", "convert_report.json")
    if not os.path.exists(rep):
        return []
    with io.open(rep, encoding="utf-8") as f:
        data = json.load(f)
    seen, out = set(), []
    for r in data.get("results") or []:
        if r.get("side") != "internal" or not r.get("ok"):
            continue
        if r["group"] in seen:
            continue
        seen.add(r["group"])
        out.append(r)
        if len(out) >= n:
            break
    return out


def check_contract(src):
    """契约通道冒烟：build_contract 出结果或明确拒绝都算过，判的是假成功。

    方案表 6 收工② 的原意是"产品主链路"——审计通道只是其中一半。
    契约（feature_extract.build_contract）是另一半，此前没进冒烟。
    """
    try:
        sys.path.insert(0, os.path.join(ROOT, "src"))
        import feature_extract as fe
        import contract_v2
        r = fe.build_contract(src, only_confirmed=True, check_coverage=False)
        doc = r["doc"]
        errs = contract_v2.validate(doc)
        # cgr<0.99 的拒绝是**设计行为**（尺子不因量不够改短），
        # 冒烟只判"假成功"：cgr≥0.99 但有错 / 或 features 数与声明不符
        n_feat = len(doc.get("features") or [])
        cgr = (doc.get("quality") or {}).get("cgr")
        # 冒烟只判"假成功"，不判"拒绝"（与审计通道同一口径）：
        # ① 空 parts 但 dropped_parts 有理由 = 明确拒绝（空零件不许静默消失——
        #    留出集 g02 实测：无 INSERT 标题栏、无 φ 特征，零件如实全进 needs_review）
        # ② Schema 报 "parts non-empty" 错但 dropped 有记录 = 同上
        # ③ 真正的假成功：有 confirmed 特征但契约无 parts / 声明有但交付 0 且无理由
        dropped = r.get("dropped_parts") or []
        parts_empty_ok = (not doc.get("parts")) and dropped and all(
            d.get("reason") for d in dropped)
        real_errs = [p for p, _m in errs
                     if not p.startswith("quality/cgr")
                     and not (p == "parts" and parts_empty_ok)
                     and not (p.startswith("tech_reqs") and parts_empty_ok)]
        if real_errs:
            return False, "假成功", "契约有不可解释错误：%s" % real_errs[:2]
        if parts_empty_ok:
            return True, "明确拒绝", "空零件 %d 个进 needs_review（有理由，非静默）" % len(dropped)
        if n_feat == 0 and r.get("all_features"):
            return False, "假成功", "有声明 (%d) 但交付 0 条且无拒绝理由" % len(r["all_features"])
        return True, "契约通道", "features %d ｜ cgr=%s ｜ L4 工单 %d" % (
            n_feat, cgr, len(r.get("l4_queue") or []))
    except Exception as ex:                  # noqa: BLE001 —— 冒烟失败要报，不吞
        return False, "契约通道异常", "%s: %s" % (type(ex).__name__, ex)


def check_one(item):
    """→ (ok, verdict, detail)"""
    src = item["dst"]
    outdir = tempfile.mkdtemp(prefix="smoke_")
    try:
        p = subprocess.run([sys.executable,
                            os.path.join(ROOT, "scripts", "run_audit.py"),
                            src, "--outdir", outdir],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=ROOT, timeout=300)
        rc = p.returncode
        err = ((p.stdout or "") + (p.stderr or "")).strip()

        html = os.path.join(outdir, "audit.html")
        js = os.path.join(outdir, "audit.json")
        has_art = all(os.path.exists(x) and os.path.getsize(x) > 0
                      for x in (html, js))

        if rc == 0:
            if not has_art:
                return False, "假成功", "rc=0 但产物缺失/为空"
            try:
                with io.open(js, encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as ex:             # noqa: BLE001
                return False, "假成功", "rc=0 但 audit.json 解析失败：%s" % ex
            res = data.get("result") or {}
            n_parts = len(res.get("parts") or [])
            n_frames = res.get("n_frames", 0)
            if n_frames == 0 and n_parts == 0:
                # 过去这里就是"安静地交空报告"。现在必须显式标注才算通过。
                txt = ""
                tp = os.path.join(outdir, "audit.txt")
                if os.path.exists(tp):
                    with io.open(tp, encoding="utf-8") as f:
                        txt = f.read()
                if "未识别" not in txt and "0 / 零件 0" not in txt:
                    return False, "假成功", "rc=0 且 0 图框，但报告没有任何告警"
                return False, "交空报告", "rc=0 但 0 图框 0 零件（应 fail-closed）"
            return True, "成功", "图框 %d / 零件 %d" % (n_frames, n_parts)

        # rc != 0：必须给可操作诊断
        if not any(w in err for w in DIAG_WORDS):
            return False, "拒绝但没说清", (err.splitlines()[-1] if err else "无输出")[:120]
        tail = [l for l in err.splitlines() if any(w in l for w in DIAG_WORDS)]
        return True, "明确拒绝", (tail[-1] if tail else err.splitlines()[-1])[:110]
    except subprocess.TimeoutExpired:
        return False, "超时", "> 300s"
    finally:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3)
    args = ap.parse_args()

    samples = pick_samples(args.n)
    if not samples:
        print("SMOKE: 未就绪 — 找不到 convert_report.json（先跑 scripts/dwg2dxf.py）")
        return 2

    print("CLI 冒烟（留出集 %d 张，不同组）" % len(samples))
    fails = []
    for it in samples:
        ok, verdict, detail = check_one(it)
        print("  %s 组%-3s %-28s %-10s %s"
              % ("✅" if ok else "❌", it["group"],
                 os.path.basename(it["src"])[:26], verdict, detail))
        if not ok:
            fails.append(it["group"])
        # 契约通道（产品主链路的另一半，方案表6 收工②）
        ok2, verdict2, detail2 = check_contract(it["dst"])
        print("  %s 组%-3s %-28s %-10s %s"
              % ("✅" if ok2 else "❌", it["group"],
                 os.path.basename(it["src"])[:26], verdict2, detail2))
        if not ok2:
            fails.append(it["group"] + "/契约")

    print("")
    if fails:
        print("SMOKE 未通过：%d/%d（组 %s）" % (len(fails), len(samples),
                                            ", ".join(fails)))
        return 1
    print("SMOKE 通过：%d/%d —— 每条路径都有确定结局（出结果 或 明确拒绝）"
          % (len(samples), len(samples)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
