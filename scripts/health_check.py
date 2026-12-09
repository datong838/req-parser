# -*- coding: utf-8 -*-
"""health_check.py — 指标健康度闸门（Loop 的判据，不是口号）。

为什么需要它
------------
"待人工降到 0、覆盖/召回 100%" 这种话没法直接当判据，必须拆成**可算的指标**，
否则每轮实验都只能凭感觉说"好一点了"。本脚本把健康度拆成 6 项，逐项给阈值和结论。

六项指标（都从一次独立运行的产物算，不引用历史）

| 指标 | 算法 | 健康阈值 | 说明 |
|---|---|---|---|
| 收录率 coverage | 契约中出现的原始 token / 原始 token | **100%** | 引擎读数不许被丢（用户铁律） |
| 参与率 participation | 有坐标（item 级）的 token / 原始 token | ≥ 95% | 有坐标才能投票；低=有事实在旁观 |
| 无人值守 unattended | 1 - review/items | ≥ 60% | 交付效率 |
| 冲突可见 conflict_seen | CONFLICT 项数 | >0 且 <15% | 0 说明引擎没机会说话 |
| 幻觉嫌疑 suspect_bind | 多源项里两票无公共二字段 | ≤ 3% | 配错位置比配不上更坏 |
| 结构不占队 struct_ratio | STRUCT_EVIDENCE / items | 记录 | L3 结构证据占比（应显性、不占队列） |

用法：
  python scripts/health_check.py --run out/_exp_h66a2
  python scripts/health_check.py --run <dir> --json
"""
import argparse
import glob
import json
import os
import sys
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

TH = {
    "coverage": 1.0,
    "participation": 0.95,
    "text_recall": 0.95,
    "unattended": 0.60,
    "conflict_max": 0.15,
    "suspect_bind": 0.03,
}


def _bigrams(s):
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _text_recall(raw):
    """**可测的召回**：用 PDF 文本层（精确码点）当 OCR 的真值。

    做法：每条文本层 token，看 OCR（L1/L2）在同一位置有没有读到同一内容。
    覆盖判据（任一成立即算读到）：
      1. 文本相等 / 子串 / 一字之差；
      2. 文本层 token 的中心落在某个 OCR token 框内 —— 文本层常把一段话切成
         `1` / `20` 这种碎片，而 OCR 读到了完整串（实测 L97 p2 的
         `2-φ2.4±0.08` 内含两个碎片），这类是**文本层自身切碎**，不是 OCR 漏读；
      3. 反之（OCR token 中心落在文本层 token 框内）同理。

    只在"既有文本层、又跑了 OCR"的页上算：纯文本层直读页（TEXT_RICH）不跑 OCR，
    放进来会把召回算成 0（实测 Blanc 两页就是 0/217、0/197）。
    """
    import re as _re

    def _norm(x):
        return _re.sub(r"\s+", "", x or "")

    def _has_pos(b):
        return b and [float(v) for v in b] != [0.0, 0.0, 0.0, 0.0]

    def _near(a, b):
        ax0, ay0, ax1, ay1 = [float(v) for v in a]
        bx0, by0, bx1, by1 = [float(v) for v in b]
        ix = min(ax1, bx1) - max(ax0, bx0)
        iy = min(ay1, by1) - max(ay0, by0)
        if ix <= 0 or iy <= 0:
            return False
        inter = ix * iy
        uni = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
        if uni > 0 and inter / uni >= 0.3:
            return True

        def cin(p, q):
            cx, cy = (p[0] + p[2]) / 2, (p[1] + p[3]) / 2
            return q[0] <= cx <= q[2] and q[1] <= cy <= q[3]
        return cin(a, b) or cin(b, a)

    def _text_ok(a, b):
        if not a or not b:
            return False
        if a == b or a in b or b in a:
            return True
        if len(a) == len(b) and sum(1 for x, y in zip(a, b) if x != y) == 1:
            return True
        return False

    pt = [t for t in (raw.get("pdf_text") or []) if _has_pos(t.get("bbox"))]
    ocr = [(e, t) for e in ("paddle_l1", "hunyuan_l2") for t in (raw.get(e) or [])
           if _has_pos(t.get("bbox"))]
    if not pt or not ocr:
        return {"n": 0, "hit": 0, "rate": None, "miss": [], "applicable": False}
    hit, miss = 0, []
    for t in pt:
        ok = False
        for _e, o in ocr:
            if not _near(t["bbox"], o["bbox"]):
                continue
            if _text_ok(_norm(t.get("text")), _norm(o.get("text"))):
                ok = True
                break
            # 碎片/整串互为包含（位置已经重叠）也算读到
            a, b = _norm(t.get("text")), _norm(o.get("text"))
            if a and b and (a in b or b in a):
                ok = True
                break
        if ok:
            hit += 1
        else:
            miss.append((t.get("text") or "")[:20])
    return {"n": len(pt), "hit": hit, "rate": round(hit / len(pt), 4),
            "miss": miss[:8], "applicable": True}


def check_run(run_dir):
    cd = json.load(open(os.path.join(run_dir, "contract.json"), encoding="utf-8"))
    raws = sorted(glob.glob(os.path.join(run_dir, "**", "reads_raw_p*.json"), recursive=True))
    raw = {}
    for f in raws:
        d = json.load(open(f, encoding="utf-8"))
        for eng, toks in (d.get("engines") or {}).items():
            raw.setdefault(eng, []).extend(toks)

    # 1) 收录率：原始 token 是否都能在契约 votes 里找到
    seen = {}
    for x in cd["items"]:
        for eng, v in (x.get("votes") or {}).items():
            t = v.get("text") if isinstance(v, dict) else v
            seen.setdefault(eng, []).append((t or "").strip())
        # 同引擎复读（item.repeats）：同一处同一个值的重复输出，也是"已收录"的读数，
        # 不能因为不参与投票就被算成丢失。
        for rp in (x.get("repeats") or []):
            seen.setdefault(rp.get("engine"), []).append((rp.get("text") or "").strip())
        # 按格组装的原始碎片（assembled_from）：值没丢，只是被拼成一条读数
        for af in (x.get("assembled_from") or []):
            seen.setdefault(af.get("engine"), []).append((af.get("text") or "").strip())
    tot_raw = tot_found = 0
    per_engine = {}
    for eng, toks in raw.items():
        c = Counter(seen.get(eng, []))
        found = 0
        for t in toks:
            tx = (t.get("text") or "").strip()
            if c.get(tx, 0) > 0:
                c[tx] -= 1
                found += 1
        tot_raw += len(toks)
        tot_found += found
        per_engine[eng] = {"raw": len(toks), "in_contract": found,
                           "coverage": round(found / max(1, len(toks)), 4)}

    # 2) 参与率：原始 token 里有坐标的比例（按引擎）
    part = {}
    for eng, toks in raw.items():
        has = sum(1 for t in toks if [float(v) for v in (t.get("bbox") or [0, 0, 0, 0])] != [0.0, 0.0, 0.0, 0.0])
        part[eng] = {"n": len(toks), "with_pos": has, "rate": round(has / max(1, len(toks)), 4)}

    # 各引擎数据粒度画像（用户要求：每次实验都要记录粒度事实）
    gran = {}
    for eng, toks in raw.items():
        lens = [len((t.get("text") or "").strip()) for t in toks if (t.get("text") or "").strip()]
        lens.sort()
        gran[eng] = {
            "n": len(toks),
            "avg_chars": round(sum(lens) / max(1, len(lens)), 1),
            "median_chars": lens[len(lens) // 2] if lens else 0,
            "max_chars": lens[-1] if lens else 0,
            "line_like": sum(1 for x in lens if x >= 12),   # ≥12 字符 ≈ 行级
            "word_like": sum(1 for x in lens if x <= 6),    # ≤6 字符 ≈ 词级
        }

    items = cd["items"]
    n = max(1, len(items))
    bs = Counter(x.get("status") for x in items)
    review = sum(1 for x in items if x.get("review_required"))

    # 5) 误挂嫌疑
    multi = suspect = 0
    for x in items:
        vs = [str(v.get("text") if isinstance(v, dict) else v) for v in (x.get("votes") or {}).values()]
        if len(vs) < 2:
            continue
        multi += 1
        # 完全相同不算误挂（`('1','1')` 这类序号：单字符没有二字片段，会被误判）
        if vs[0].strip() == vs[1].strip():
            continue
        # 子串关系（单字片段 vs 整行：`版`⊂`版本`、`绝`⊂`绝密`）= 粒度差异，不算误挂
        a0, b0 = vs[0].strip(), vs[1].strip()
        _sh, _lg = (a0, b0) if len(a0) <= len(b0) else (b0, a0)
        if _sh and _sh in _lg and __import__("re").search(r"[A-Za-z\u4e00-\u9fff]", _sh):
            continue      # 短者是长者片段且含字母/汉字：`版`⊂`版本`、`C`⊂`CM`、`B`⊂`BM`
                          # 纯数值不许走这条：`1` ⊂ `1.5` 若豁免，就把真错配放过去了
        # 同长度仅一字之差 = 同一处被读成不同字（冲突可见，正是我们要的），不算误挂
        if len(vs[0]) == len(vs[1]) >= 2 and sum(1 for a, b in zip(vs[0], vs[1]) if a != b) == 1:
            continue
        if not (_bigrams(vs[0]) & _bigrams(vs[1])):
            # 再放一马：共享任意数值也不算（`1` 与 `1.5` 是同一处的截断/补全）
            na = set(__import__("re").findall(r"\d+(?:\.\d+)?", vs[0]))
            nb = set(__import__("re").findall(r"\d+(?:\.\d+)?", vs[1]))
            if not (na & nb):
                suspect += 1

    m = {
        "run": run_dir,
        "items": len(items),
        "coverage": round(tot_found / max(1, tot_raw), 4),
        "coverage_by_engine": per_engine,
        "participation_by_engine": part,
        # 参与率：契约里**不是旁观者**的条目占比（UNKNOWN=有值无位=旁观）
        # 注：原始 reads_raw 是接地前的快照，L2/L3 天然零坐标，用它算会恒低，不能当判据
        "participation": round(1 - (bs.get("UNKNOWN", 0) / n), 4),
        "raw_with_pos": round(sum(v["with_pos"] for v in part.values()) / max(1, tot_raw), 4),
        "review": review,
        "unattended": round(1 - review / n, 4),
        "conflict": bs.get("CONFLICT", 0),
        "conflict_ratio": round(bs.get("CONFLICT", 0) / n, 4),
        "single": bs.get("SINGLE", 0),
        "unknown": bs.get("UNKNOWN", 0),
        "direct": bs.get("DIRECT", 0),
        "struct": bs.get("STRUCT_EVIDENCE", 0),
        "multi_source": multi,
        "suspect_bind": round(suspect / max(1, multi), 4),
        "granularity": gran,
        "text_recall": _text_recall(raw),
        "suspect_n": suspect,
    }
    verdict = []
    if m["coverage"] < TH["coverage"]:
        verdict.append("收录率 %.2f%% < 100%% → 有读数没进契约（违反铁律，最高优先）" % (m["coverage"] * 100))
    tr = m["text_recall"]
    if tr["applicable"] and tr["rate"] is not None and tr["rate"] < TH.get("text_recall", 0.95):
        verdict.append("召回 %.1f%% < %.0f%%（以文本层为真值）→ OCR 有漏读：%s"
                       % (tr["rate"] * 100, TH.get("text_recall", 0.95) * 100, tr["miss"]))
    if m["participation"] < TH["participation"]:
        verdict.append("参与率 %.1f%% < %.0f%% → %d 条有值无位（旁观，投不了票）"
                       % (m["participation"] * 100, TH["participation"] * 100, m["unknown"]))
    if m["unattended"] < TH["unattended"]:
        verdict.append("无人值守 %.1f%% < %.0f%% → 待人工 %d 条偏高"
                       % (m["unattended"] * 100, TH["unattended"] * 100, review))
    # 直读通道（L0 文本层/矢量）本来就不投票，0 冲突是**正常**，不能当缺陷
    if m["conflict"] == 0 and m["direct"] == 0:
        verdict.append("冲突 0 条 → 引擎没有独立发言（机制问题，不是好消息）")
    elif m["conflict_ratio"] > TH["conflict_max"]:
        verdict.append("冲突占比 %.1f%% 偏高 → 需看是否粒度差异被当成分歧" % (m["conflict_ratio"] * 100))
    if m["suspect_bind"] > TH["suspect_bind"]:
        verdict.append("误挂嫌疑 %.1f%%（%d/%d）> %.0f%% → 配对错位，比配不上更坏"
                       % (m["suspect_bind"] * 100, suspect, multi, TH["suspect_bind"] * 100))
    m["verdict"] = verdict
    m["healthy"] = not verdict
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    m = check_run(a.run)
    if a.json:
        print(json.dumps(m, ensure_ascii=False, indent=1))
        return 0
    print("== 健康度：%s" % m["run"])
    print("  条目 %d ｜ 待人工 %d（无人值守 %.1f%%）｜ 冲突 %d ｜ 单源 %d ｜ 无锚 %d ｜ 直读 %d ｜ 结构 %d"
          % (m["items"], m["review"], m["unattended"] * 100, m["conflict"],
             m["single"], m["unknown"], m["direct"], m["struct"]))
    print("  收录率 %.2f%%（原始 %d 条）｜ 参与率 %.1f%%（原始有坐标 %.1f%%）｜ 多源 %d ｜ 误挂 %d"
          % (m["coverage"] * 100, sum(v["raw"] for v in m["coverage_by_engine"].values()),
             m["participation"] * 100, m["raw_with_pos"] * 100, m["multi_source"], m["suspect_n"]))
    tr = m["text_recall"]
    if tr["applicable"]:
        print("  召回（以 PDF 文本层为真值）：%.1f%%（%d/%d）%s"
              % (tr["rate"] * 100, tr["hit"], tr["n"],
                 "" if not tr["miss"] else "｜漏读 %s" % tr["miss"]))
    else:
        print("  召回：本页无文本层或未跑 OCR（纯直读页不适用）")
    print("  数据粒度（字符数）：")
    for eng, g in m["granularity"].items():
        print("    %-12s n=%3d 均值%.1f 中位%d 最长%d ｜ 行级(≥12字)%d 词级(≤6字)%d"
              % (eng, g["n"], g["avg_chars"], g["median_chars"], g["max_chars"],
                 g["line_like"], g["word_like"]))
    print()
    for eng, v in m["participation_by_engine"].items():
        print("    %-12s 原始 %3d ｜ 有坐标 %3d（%.1f%%）｜ 收录 %d/%d"
              % (eng, v["n"], v["with_pos"], v["rate"] * 100,
                 m["coverage_by_engine"][eng]["in_contract"], m["coverage_by_engine"][eng]["raw"]))
    print()
    if m["healthy"]:
        print("  ✅ 六项指标全部健康")
    else:
        print("  ❌ 不健康，按优先级：")
        for i, v in enumerate(m["verdict"], 1):
            print("    %d. %s" % (i, v))
    return 0 if m["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())
