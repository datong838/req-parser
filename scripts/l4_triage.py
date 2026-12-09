# -*- coding: utf-8 -*-
"""l4_triage — L4 工单分诊：78 条待裁决字段，按"缺哪种证据"分类。

为什么要分诊
------------
`l4_queue.json` 只说"这些字段 L3 定不了"，没说**为什么定不了**。
不分诊的后果：下一步只会笼统地说"加数据/加模型/加人"，而不是
"dia 缺 PDF 文本、kind 缺第二几何通道"这种可执行的答案。

四类缺口（互相独立，对策完全不同）
----------------------------------
| 类 | 含义 | 对策 |
|---|---|---|
| missing_channel | 该字段根本没有第二通道（物理缺源） | 补通道（工程活）或进 DEBT |
| abstained       | 通道存在但弃权（读了没读出来） | 查读层，不是查证据学 |
| conflicted      | 通道给了但互相矛盾 | L4 裁决（本类才是 L4 的主业） |
| low_conf        | 定论了但置信 < 0.9 | 复核，不升级 |

用法：
    python scripts/l4_triage.py            # 分析 out/needs_review/*/l4_queue.json
"""

import argparse
import io
import json
import os
import sys
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import evidence as ev  # noqa: E402

CONF_MIN = 0.9

# 各字段"在当前架构下"存在的通道（手工核对，来源见注释）。
# 这个表必须与 feature_extract._evidence 的投票通道一致，否则分诊在分析一个不存在的世界。
CHANNELS = {
    "dia": {
        "cad_measurement": "DIMENSION.measurement（CAD 按真实几何算）",
        "dim_text": "标注显示文本（作者打的字符）",
        # 待补：pdf_text（留出集需求侧有 PDF 文本层可抽）
    },
    "kind": {
        "circle": "图内同直径圆（唯一几何证据）",
        # 剖视两平行线：15.9 实测否决（候选 0 组）
        # 位置关系（标注靠近圆）：15.9 否决（最近圆直径与标注值无关系）
        # VLM 读图：D4 证明不可靠（召回 2/6，f7 是幻觉）
    },
    "tol": {
        "dim_text": "标注尾部公差串（唯一来源）",
        # dimstyle 的 dimtp/dimtm：dimtol=None（显示关闭），是惰性值不是证据
    },
}


def classify(feats):
    """→ [item]（每字段一条），带 gap_type。"""
    out = []
    for f in feats or []:
        votes = ev.feature_votes(f)
        for field, r in votes.items():
            pending = r["verdict"] not in ev.SETTLED or r["conf"] < CONF_MIN
            if not pending:
                continue
            known = set(CHANNELS.get(field) or {})
            if r["verdict"] == "NO_EVIDENCE":
                gap = "missing_channel"
                why = ("该字段没有任何通道给出读数。现有通道：%s"
                       % ("、".join(known) or "无"))
            elif r["verdict"] == "SINGLE":
                gap = "missing_channel"
                why = ("只有 %s 一个通道（单源上限 0.5，最多 inferred）。"
                       "第二通道缺失：%s"
                       % (r["why"].split("只有")[1].split("一个")[0].strip()
                          if "只有" in r["why"] else "?",
                          "、".join(k for k in ("pdf_text",) if k not in known) or "（无现成候选）"))
            elif r["verdict"] == "CONFLICT":
                gap = "conflicted"
                why = r["why"]
            else:
                gap = "low_conf"
                why = "%s，但 conf=%.2f < %.2f" % (r["why"], r["conf"], CONF_MIN)
            out.append({"fid": f.get("fid"), "field": field,
                        "verdict": r["verdict"], "conf": r["conf"],
                        "gap_type": gap, "why": why,
                        "ask": ev._ask(field, r)})
    return out


def summarize(items):
    c = Counter((x["field"], x["gap_type"]) for x in items)
    by_gap = Counter(x["gap_type"] for x in items)
    return {"total": len(items),
            "by_gap": dict(by_gap),
            "by_field_gap": {"%s/%s" % k: v for k, v in sorted(c.items())}}


def render(rep, items):
    L = ["L4 工单分诊（按缺哪种证据分类）", "=" * 74]
    L.append("待裁决 %d 条" % rep["total"])
    L.append("")
    L.append("按缺口类型：")
    for k, v in sorted(rep["by_gap"].items()):
        hint = {"missing_channel": "→ 补通道（工程活）或进 DEBT",
                "conflicted": "→ L4 裁决（本类才是 L4 主业）",
                "abstained": "→ 查读层",
                "low_conf": "→ 复核"}.get(k, "")
        L.append("  %-16s %3d  %s" % (k, v, hint))
    L.append("")
    L.append("按字段×缺口：")
    for k, v in sorted(rep["by_field_gap"].items()):
        L.append("  %-24s %3d" % (k, v))
    L.append("")
    L.append("对策（按本类缺口给，不给笼统答案）：")
    seen = set()
    for x in items:
        key = (x["field"], x["gap_type"])
        if key in seen:
            continue
        seen.add(key)
        L.append("  · %s 缺 %s：%s" % (x["field"], x["gap_type"],
                                       _remedy(x["field"], x["gap_type"])))
    return "\n".join(L)


def _remedy(field, gap):
    if gap == "conflicted":
        return "L4 裁决：按 ask 查图/查知识库，给出定论与依据卡"
    ch = CHANNELS.get(field) or {}
    if field == "dia":
        return ("第二通道缺 pdf_text：留出集需求侧 PDF 文本层可抽（g02 有对照件）；"
                "本机已有 pdf_channel 能力")
    if field == "kind":
        return ("唯一通道是图内圆。候选第二通道全部实测否决过：剖视两平行线（15.9，"
                "候选 0 组）、位置关系（15.9，无关系）、VLM（D4，幻觉）。"
                "→ 进 DEBT，等 L4 知识库或人工")
    if field == "tol":
        return ("唯一通道是标注文本。dimstyle 的 dimtp/dimtm 因 dimtol=None（显示关闭）"
                "不构成证据。→ 需 L4 依据卡（GB/T 1800 的等级→数值换算属语义）")
    return "、".join(ch) or "无通道"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=None, help="l4_queue.json（默认自动找）")
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "l4_triage.json"))
    args = ap.parse_args()

    # 找最新的 l4_queue.json
    src = args.src
    if not src:
        cands = []
        for dp, _dn, fns in os.walk(os.path.join(ROOT, "out", "needs_review")):
            for fn in fns:
                if fn == "l4_queue.json":
                    cands.append(os.path.join(dp, fn))
        if not cands:
            print("找不到 l4_queue.json（先跑 scripts/make_v2_sample.py）")
            return 1
        src = max(cands, key=os.path.getmtime)
    print("分析对象：%s" % os.path.relpath(src, ROOT))

    with io.open(src, encoding="utf-8") as f:
        q = json.load(f)

    # **只分诊工单里的项**（不是全量特征）。第一版从契约草稿全量分类，
    # 把 39 条已定论的 dia 也算成"缺通道"，虚增 39 条待裁决——
    # 定论了就不缺证据，缺的是工单之外的"复核"（那是另一件事）。
    items = []
    for x in q.get("items") or []:
        for p in x.get("pending") or []:
            known = set(CHANNELS.get(p["field"]) or {})
            if p["verdict"] in ("NO_EVIDENCE", "SINGLE"):
                gap = "missing_channel"
            elif p["verdict"] == "CONFLICT":
                gap = "conflicted"
            else:
                gap = "low_conf"
            items.append({"fid": x.get("fid"), "part_id": x.get("part_id"),
                          "field": p["field"], "verdict": p["verdict"],
                          "conf": p.get("conf"), "why": p.get("why"),
                          "ask": p.get("ask"), "gap_type": gap,
                          "n_channels": len(known)})
    rep = summarize(items)
    print(render(rep, items))

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump({"source": os.path.relpath(src, ROOT), "summary": rep,
                   "items": items, "channels": CHANNELS},
                  f, ensure_ascii=False, indent=1)
    print("\n报告：%s" % os.path.relpath(args.json, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
