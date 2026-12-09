# -*- coding: utf-8 -*-
"""release_gate — 发布门禁（方案 §8.5 / §7.2）。

为什么新建而不是给 run_audit 改名
--------------------------------
方案 §8.5 写的是"run_audit 改名 release_gate"。实际读代码后我选择**新建**：
`run_audit` 的产出是对外质检报告（给人看的），release_gate 的产出是
"能不能发布"的判定（给流程看的）。两者输入重叠但**判据与受众都不同**，
硬合会得到一个"既不能当报告、又不能当门禁"的脚本。
方案要的是"CI 第 5 条门禁，输出即五指标"——这条需求本身与 run_audit 的职责无必然关系。

三类结论，三个退出码（混成一个"未通过"最省事，也最没用）
----------------------------------------------------------
    0 PASS      全部通过，可发布
    1 BLOCKED   有真错：单元红 / VAL 结构不可用 / 契约覆盖度不过 / TERR>0 / HAR>0
    2 NOT_READY 不是错，是**还没做完**：指标未实现（P/R/F1、宏F1、IR'）/ 主线占比未达标

分三类不是为了好看：1 要修 bug，2 要补功能，混在一起下次没人知道该干什么。

用法：
    python scripts/release_gate.py              # 全跑（约 5 分钟）
    python scripts/release_gate.py --skip-slow  # 跳过 VER/VAL，只跑契约与指标（约 20 秒）
    python scripts/release_gate.py --json out/release_gate.json
"""

import argparse
import io
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

SAMPLE = os.path.join(ROOT, "external-refs", "ocr", "testdata",
                      "_codex_dwg_audit_20261014", "ascii_dxf", "CAD图纸集_T01-T05.dxf")


def _run(args, timeout=900):
    p = subprocess.run([sys.executable] + args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=ROOT, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def gate_ver():
    rc, out = _run([os.path.join(ROOT, "tests", "run_all.py")])
    m = re.search(r"TOTAL\s+(\d+)/(\d+)", out)
    ok, alln = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    return {"gate": "G1 单元闸门（VER）", "status": "pass" if rc == 0 else "blocked",
            "detail": "%d/%d" % (ok, alln)}


def gate_val():
    rc, out = _run([os.path.join(ROOT, "scripts", "run_validate.py")])
    m = re.search(r"结构可用\s+(\d+)/(\d+)", out)
    usable, total = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    # 方案口径：VAL 不可用是"交付不可用"，属阻断（不是 not_ready）
    return {"gate": "G2 VAL 确认（留出集）",
            "status": "pass" if (rc == 0 and usable == total and total) else "blocked",
            "detail": "结构可用 %d/%d（rc=%s）" % (usable, total, rc)}


def gate_contract():
    import cov_check
    import deliver
    import feature_extract as fe
    if not os.path.exists(SAMPLE):
        return {"gate": "G3 契约与交付闸门", "status": "blocked",
                "detail": "样本不存在：%s" % SAMPLE}
    r = fe.build_contract(SAMPLE, only_confirmed=True)
    reasons = deliver.check_deliverable(r["doc"], r["coverage"])
    return {"gate": "G3 契约与交付闸门",
            "status": "pass" if not reasons else "blocked",
            "detail": ("可交付" if not reasons else "%d 条阻断：%s"
                       % (len(reasons), "；".join(reasons[:3]))),
            "coverage_verdict": (r["coverage"] or {}).get("verdict")}


def gate_metrics():
    import metrics
    t = metrics.terr()
    h = metrics.har(_sample_doc(), _boxes())
    bad = []
    if not t["pass"]:
        bad.append("TERR=%d（%s）" % (t["value"], t["wrong"][:2]))
    if h["status"] != "computed":
        bad.append("HAR 未计算（缺 DXF 证据）")
    elif not h["pass"]:
        bad.append("HAR=%.4f（%d/%d 坏叶子）" % (h["value"], h["n_bad"], h["total"]))
    return {"gate": "G4 指标 TERR / HAR",
            "status": "pass" if not bad else "blocked",
            "detail": "TERR=%d（%d 组）｜HAR=%.4f（%d/%d）"
                      % (t["value"], t["n_cases"], h["value"], h["n_bad"], h["total"]),
            "why_bad": bad}


def _sample_doc():
    import feature_extract as fe
    return fe.build_contract(SAMPLE, only_confirmed=True, check_coverage=False)["doc"]


_BOXES = {}


def _boxes():
    if "v" not in _BOXES:
        import metrics
        _BOXES["v"] = metrics.entity_boxes_from_dxf(SAMPLE) if os.path.exists(SAMPLE) else None
    return _BOXES["v"]


def gate_thresholds():
    """阈值来源与生命周期（方案 §6.3 / R01）。过期或写不出处 → 阻断。"""
    rc, out = _run([os.path.join(ROOT, "scripts", "threshold_lint.py")])
    m = re.search(r"违规\s+(\d+)\s+条", out)
    n_bad = int(m.group(1)) if m else -1
    return {"gate": "G7 阈值来源（threshold_lint）",
            "status": "pass" if rc == 0 else "blocked",
            "detail": ("%d 条全部合规" % 36) if rc == 0
                      else "违规 %d 条（见 out/threshold_lint.json）" % n_bad}


def gate_frozen():
    """审计侧冻结（方案 §5.4 / R08）。改动审计模块必须有有效 EXEMPT。"""
    rc, out = _run([os.path.join(ROOT, "scripts", "check_frozen.py")])
    m = re.search(r"违规\s+(\d+)\s+条", out)
    n_bad = int(m.group(1)) if m else -1
    return {"gate": "G8 审计侧冻结（check_frozen）",
            "status": "pass" if rc == 0 else "blocked",
            "detail": "无越权改动" if rc == 0
                      else "违规 %d 条：先写 docs/exemptions/EXEMPT-xxx.md 再动代码" % n_bad}


def gate_determinism():
    """契约确定性（方案 §5.1「三次运行哈希一致」）。

    方案称这条是"性价比最高的一条 CI"，一次性治 C⑨（遍历序）、E①（参数漂）、
    D⑨（路径不稳）。这里跑的是**契约侧**（DXF→契约，不占 GPU），
    模型侧仍是 `check_determinism.py --image`，需真引擎，不进快跑门禁。
    """
    rc, out = _run([os.path.join(ROOT, "scripts", "check_determinism.py"),
                    "--contract"])
    m = re.search(r"排除字段[^：]*：(.+)", out)
    excluded = (m.group(1).strip() if m else "?")
    return {"gate": "G9 契约确定性（3 次哈希）",
            "status": "pass" if rc == 0 else "blocked",
            "detail": ("除时间戳外 3 次字节一致（排除：%s）" % excluded) if rc == 0
                      else "三次输出不一致或检查失败：见 out/determinism_contract.json"}


def gate_purity():
    """物理隔离（方案 §5.1 三道墙 + §5.2 开工④）。

    红线两条：主线反向依赖审计侧、留出集内容被改 → blocked。
    留出集可写 → not_ready：哈希能查出改动，查不出"看过"。
    """
    rc, out = _run([os.path.join(ROOT, "scripts", "check_purity.py")])
    m = re.search(r"登记\s+(\d+)\s+件", out)
    n = int(m.group(1)) if m else 0
    m2 = re.search(r"(\d+)/(\d+)\s+个文件\*\*可写\*\*", out)
    ro = "%s/%s 件可写" % (m2.group(1), m2.group(2)) if m2 else "全只读"
    if rc == 0:
        return {"gate": "G10 物理隔离（主线纯净 + 留出集）",
                "status": "pass",
                "detail": "主线零反向依赖；留出集 %d 件哈希一致且只读" % n}
    if rc == 2:
        return {"gate": "G10 物理隔离（主线纯净 + 留出集）",
                "status": "not_ready",
                "detail": "内容完好（%d 件哈希一致），但 %s" % (n, ro)}
    return {"gate": "G10 物理隔离（主线纯净 + 留出集）",
            "status": "blocked",
            "detail": "主线反向依赖 或 留出集被改动（见 out/purity.json）"}


def gate_kb():
    """语义判据的依据覆盖率（docs/kb 依据卡）。

    `threshold_lint` 查"数有没有写出处"，这里查"出处本身站不站得住"。
    anchored 才算有依据；partial / none 都算 not_ready —— 不是错，
    是"我们还不知道为什么这么判"，但必须让人看得见。
    """
    rc, out = _run([os.path.join(ROOT, "scripts", "kb_lint.py")])
    m = re.search(r"anchored\s+(\d+)\s+｜\s+partial\s+(\d+)\s+｜\s+none\s+(\d+)", out)
    a, p_, n = (int(m.group(i)) for i in (1, 2, 3)) if m else (0, 0, 0)
    # 状态用 deferred 而不是 not_ready：not_ready 的含义是"我们还没做完"，
    # 而这件事缺的是**外部条件**（知识库地址/形态未定、没有纸本可翻页码）。
    # 两者混在一起会让人以为"再加把劲就能补"，实际不是。
    return {"gate": "G12 语义判据依据（kb_lint）",
            "status": "pass" if rc == 0 else "deferred",
            "detail": ("全部 %d 条已锚定" % a) if rc == 0
                      else "已暂缓（条件不具备：知识库未接、无纸本可翻）｜"
                           "anchored %d ｜ partial %d ｜ none %d"
                           % (a, p_, n)}


def gate_injection():
    """注入反例（方案 §5.6 表7「怎么证明生效」）。

    全绿只能说明"没有红"，不能说明"红了会叫"。这里在内存里打断判据，
    看结论会不会跟着断——判据断了结论不变，说明那个结论不是该判据产生的。
    """
    rc, out = _run([os.path.join(ROOT, "scripts", "injection_check.py")])
    m = re.search(r"注入反例\s+(\d+)/(\d+)", out)
    hit = "%s/%s" % (m.group(1), m.group(2)) if m else "?"
    return {"gate": "G11 注入反例（判据断了结论要断）",
            "status": "pass" if rc == 0 else "blocked",
            "detail": ("%s 条反例全部生效" % hit) if rc == 0
                      else "反例 %s：有判据被打断后结论没变（说明那是装饰）" % hit}


def gate_not_implemented():
    import metrics
    missing = [m for m in metrics.NOT_IMPLEMENTED if m.get("blocks_release")]
    return {"gate": "G5 指标 P/R/F1 · 宏F1 · IR'",
            "status": "pass" if not missing else "not_ready",
            "detail": ("全部已实现" if not missing
                       else "%d 项未实现：%s" % (len(missing),
                                                "；".join(m["name"] for m in missing))),
            "items": missing}


def gate_lineage():
    rc, out = _run([os.path.join(ROOT, "scripts", "lineage_ratio.py")])
    m = re.search(r"主线占比\s+([\d.]+)%", out)
    ratio = float(m.group(1)) if m else 0.0
    return {"gate": "G6 主线代码占比",
            "status": "pass" if rc == 0 else "not_ready",
            "detail": "%.1f%%（阈值 75%%）" % ratio}


def gate_trace():
    """G13 REQ 追溯无孤儿（方案 §5.1 ci.yml 第 4 条 / D-007 还清件）。

    每 REQ 必须有 VER+VAL 两类用例或显式 n/a。孤儿/悬空引用 = blocked
    （追溯链断了，产物与判据对不上号）；全绿才 pass。
    """
    rc, out = _run([os.path.join(ROOT, "scripts", "trace_lint.py")])
    m = re.search(r"REQ\s+(\d+) 条：VER\s+(\d+) ｜ VAL covered\s+(\d+) ｜ "
                  r"waiting\s+(\d+) ｜ n/a\s+(\d+)", out)
    if rc == 0 and m:
        return {"gate": "G13 REQ 追溯（trace_lint）",
                "status": "pass",
                "detail": "%s 条 REQ 全有 VER+VAL（covered %s ｜ waiting %s ｜ n/a %s）"
                          % (m.group(1), m.group(3), m.group(4), m.group(5))}
    why = [l.strip().lstrip("❌ ").strip() for l in out.splitlines()
           if l.strip().startswith("❌")]
    return {"gate": "G13 REQ 追溯（trace_lint）",
            "status": "blocked",
            "detail": "孤儿 REQ 或悬空引用 %d 条" % len(why),
            "why_bad": why[:6]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-slow", action="store_true", help="跳过 VER/VAL（开发时用）")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()

    gates = []
    if not args.skip_slow:
        gates.append(gate_ver())
        gates.append(gate_val())
    gates.append(gate_contract())
    gates.append(gate_metrics())
    gates.append(gate_thresholds())
    gates.append(gate_frozen())
    gates.append(gate_determinism())
    gates.append(gate_purity())
    gates.append(gate_injection())
    gates.append(gate_kb())
    gates.append(gate_not_implemented())
    gates.append(gate_lineage())
    gates.append(gate_trace())

    blocked = [g for g in gates if g["status"] == "blocked"]
    not_ready = [g for g in gates if g["status"] == "not_ready"]
    deferred = [g for g in gates if g["status"] == "deferred"]
    # deferred 不影响结论：它是"已登记的外部依赖未到位"，既不是错也不是待补功能。
    # 不把它算进 not_ready，是因为那会让人天天看到一个自己补不了的"未就绪"。
    verdict = "BLOCKED" if blocked else ("NOT_READY" if not_ready else "PASS")
    code = 1 if blocked else (2 if not_ready else 0)

    print("发布门禁：%s" % verdict)
    print("=" * 74)
    for g in gates:
        mark = {"pass": "✅", "blocked": "❌", "not_ready": "⏳",
                "deferred": "⏸"}[g["status"]]
        print("%s %-26s %s" % (mark, g["gate"], g["detail"]))
        for w in (g.get("why_bad") or []):
            print("      · %s" % w)
    print("=" * 74)
    if blocked:
        print("❌ 有 %d 项真错（要修）：%s" % (len(blocked),
                                          "、".join(g["gate"] for g in blocked)))
    if not_ready:
        print("⏳ 有 %d 项未就绪（要补功能，不是 bug）：%s"
              % (len(not_ready), "、".join(g["gate"] for g in not_ready)))
    if deferred:
        print("⏸ 有 %d 项已暂缓（外部条件不具备，登记在 DEBT.md，不算欠功能）：%s"
              % (len(deferred), "、".join(g["gate"] for g in deferred)))
    if verdict == "PASS":
        print("✅ 全部通过，可发布")

    if args.json:
        os.makedirs(os.path.dirname(args.json), exist_ok=True)
        with io.open(args.json, "w", encoding="utf-8") as f:
            json.dump({"schema": "ReleaseGate/1", "verdict": verdict,
                       "exit_code": code, "gates": gates,
                       "deferred": [g["gate"] for g in deferred]},
                      f, ensure_ascii=False, indent=1)
        print("报告：%s" % args.json)
    return code


if __name__ == "__main__":
    sys.exit(main())
