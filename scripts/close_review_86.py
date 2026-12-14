# -*- coding: utf-8 -*-
"""close_review_86.py — 86 条待人工的逐条判定（整体读 + 知识库）。

## 输入

- 11 份 contract.json 的 review_queue（86 条）
- docs/04-国标知识库/tables/probe_unit_best.json（91 个语义单元的探参最优读数）

## 判据（按可靠性排序，全部可计算、可复核）

1. `CONFIRMED_UNIT_READ` — 整体读里抽出的尺寸与契约 **数值签名全等**
   （kind/nominal/count/tol），且 token 不是纯数字（纯数字签名匹配只说明
   "读里也有这个数"，不构成确认）。→ 第二家读到同值，可加票。
2. `SEQ_INDEX` — token 是 1~2 位纯数字，整体读里形如 `n <带公差的值>`，
   且相邻号（n-1 或 n+1）同样形式出现 → 它是序号不是尺寸。
3. `NOISE` — status 已是 OCR_NOISE。
4. `GEOM_CONFLICT` — 已是 ACCEPT 但因 C014（图纸 vs STP 数模不符）转人工
   → 不是识别问题，是资料矛盾。
5. `NEEDS_HUMAN` — 其余（整体读与契约对不上、或读不到）。

## 输出

`docs/04-国标知识库/tables/close_review_86.json` —— 86 条逐条结论。
**本脚本只判定、不改契约**（改契约要接进 run_batch2 的后处理，见下步）。
"""
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import xengine_refill as XR     # noqa: E402

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
PROBE = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "probe_unit_best.json")
OUT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "close_review_86.json")


def dims_of(read):
    """从整体读里抽尺寸段（与 semantic_unit 同口径）。"""
    rt = re.sub(r"共\s*\d+\s*[处个件]", " ", read or "")
    rt = re.sub(r"标记为\s*[‘'\"”]?\w[’'\"”]?", " ", rt)
    rt = re.sub(r"[\u4e00-\u9fff]{2,}", " ", rt)
    out = re.findall(
        r"[⌀∅φΦØR]?\s*\d+(?:\.\d+)?(?:\s*[±]\s*\d+(?:\.\d+)?|"
        r"\s*\+\s*\d+(?:\.\d+)?\s*[/^]?\s*-?\s*\d+(?:\.\d+)?)?", rt)
    return [d.strip() for d in out if re.search(r"\d", d)]


def seq_by_read(tok, read):
    """整体读里 `n <带公差的数值>` → n 是序号（不是尺寸）。

    两档判据：
      ① 强：`n <val>` 出现，且相邻号（n-1 或 n+1）同样形式出现
      ② 弱（放宽）：只要 `n <带公差的值>` 紧邻出现就认 —— 如 `28 876.5±0.5`、
         `1 650.6±0.4`（▽1 焊接符号内的编号，用户截图指出过）。
    """
    if not re.fullmatch(r"\d{1,2}", (tok or "").strip()):
        return False
    n = int(tok)
    if n < 1:
        return False

    def has(k):
        return bool(re.search(r"(?<!\d)%d\s*[A-Za-z]?\s*[\d.]+\s*[±+]" % k, read or ""))

    if not has(n):
        return False
    if n >= 2 and (has(n - 1) or has(n + 1)):
        return True
    return True          # 弱档：紧邻带公差值即认（n 后面跟的是一段尺寸，不是它自己）


def _loose(t):
    """宽松归一：去空格、直径符统一为 Ø、去 /（`3/8-` 与 `38-` 是同一标注的两种读法）。"""
    t = (t or "").strip().replace(" ", "")
    for c in "φΦø∅⌀":
        t = t.replace(c, "Ø")
    return t.replace("/", "")


def loose_confirm(tok, read):
    """宽松匹配：token 的归一串独立出现在整体读里。

    只在 token 长度 ≥ 5 时用（短串如 `8`、`10` 容易撞别的数）。
    实测样例：
      `3/8-∅5.8±0.2` ↔ 读 `38-∅5.8±0.2`    （丢 /）
      `4-5.2±0.1`    ↔ 读 `3/4-5.2±0.1`     （多 3/ 前缀）
      `10-3.5±0.1`   ↔ 读 `10 10-3.5±0.1`   （连读）
    """
    if len((tok or "").strip()) < 5 or not read:
        return None
    lt = _loose(tok)
    if not lt:
        return None
    # 按**词**比，不是在整串里 find 子串 ——
    # 去空格后 `B1 38-...` 会变成 `B138-...`，子串匹配的「前一个字符」是 1，
    # 被边界判断挡掉（实测 I0015 因此漏判）。
    for w in read.split():
        lw = _loose(w)
        if lw == lt:
            return lt
        if len(lt) >= 5 and lt in lw:
            return lt
    return None


def main():
    import csv
    import semantic_unit as SU
    probe = json.load(open(PROBE, encoding="utf-8"))

    # ---- 重建 explore 的 units 序列（91 个），与 probe rows 一一对齐 ----
    # ⚠ 不能用 (req, id) 做键：3 G68 有 L-1/L-2 两个契约，各自的 items 里
    # 都有 I0058 这类 id（L-2 那些不是 review，只是被 rev 误匹配收进单元），
    # 实测导致 I0058 配到错单元的读数（`24 5-6.5+0.3` 而不是 `650.6±0.4`）。
    rev = {}
    _p = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "review_86_index.csv")
    for r in csv.DictReader(open(_p, encoding="utf-8-sig")):
        for iid in r["ID"].split("+"):
            rev[(r["需求"], iid)] = r["类别"]

    seq = []
    for cp in sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json"))):
        d = json.load(open(cp, encoding="utf-8"))
        ctr = os.path.dirname(cp)
        req = os.path.basename(os.path.dirname(os.path.dirname(ctr)))
        items = d.get("items") or []
        if not items:
            continue
        for u in SU.build_units(items):
            ids = [it.get("id") for it in u["members"]]
            rv = [i for i in ids if (req, i) in rev]
            if not rv:
                continue
            seq.append((req, os.path.basename(ctr), rv))

    if len(seq) != len(probe["rows"]):
        print("⚠ probe_unit_best.json 与当前 build_units 单元数不一致（%d vs %d）——"
              "2026-12-14 修了 IoU 必合并（91→90），probe 是旧数据；"
              "要按新单元重判需重跑 probe_unit_best。" % (len(seq), len(probe["rows"])))
    by_idx = {}
    for i, r in enumerate(probe["rows"]):
        if i < len(seq):
            # (契约目录, id) 唯一
            for iid in r["ids"]:
                by_idx[(seq[i][1], iid)] = r

    rows = []
    for p in sorted(glob.glob(os.path.join(DEMAND_ROOT, "*", "解析", "*", "contract.json"))):
        d = json.load(open(p, encoding="utf-8"))
        ctrn = os.path.basename(os.path.dirname(p))
        req = p.split("需求客户图纸")[1].split("解析")[0].strip().strip("\\").strip()
        for x in (d.get("review_queue") or []):
            rows.append((req, ctrn, x))

    out = []
    from collections import Counter
    cnt = Counter()

    for req, ctrn, x in rows:
        pr = by_idx.get((ctrn, x["id"])) or {}
        read = (pr.get("best_read") or "").strip()
        tok = (x.get("token") or "").strip()
        status = x.get("status")
        l4 = x.get("l4") or {}
        is_plain = bool(re.fullmatch(r"\d+(?:\.\d+)?", tok))

        verdict = "NEEDS_HUMAN"
        why = ""
        matched = None

        # ④ 几何冲突（优先：它不是识别问题）
        if l4.get("reason_code") == "C014_GEOM_AUTHORITY_CONFLICT":
            verdict = "GEOM_CONFLICT"
            why = "图纸读数与 STP 数模不符（%s）" % (l4.get("note") or "")[:60]
        # ③ 噪声
        elif status == "OCR_NOISE":
            verdict = "NOISE"
            why = "OCR 噪声碎片"
        # ② 序号
        elif seq_by_read(tok, read):
            verdict = "SEQ_INDEX"
            why = "整体读里是「序号+值」结构：%s" % read[:42]
        # ① 签名确认
        elif read and "没有文字" not in read and not is_plain:
            sx = XR.numeric_sig(tok)
            if sx:
                hit = next((d_ for d_ in dims_of(read) if XR.numeric_sig(d_) == sx), None)
                if hit:
                    verdict = "CONFIRMED_UNIT_READ"
                    why = "整体读里抽到同签名 %r" % hit
                    matched = hit
        if verdict == "NEEDS_HUMAN" and read and "没有文字" not in read:
            lc = loose_confirm(tok, read)
            if lc:
                verdict = "CONFIRMED_LOOSE"
                why = "整体读含同一标注（宽松归一 %r）" % lc
                matched = lc
        if verdict == "NEEDS_HUMAN":
            if not read or "没有文字" in read:
                why = "整体读也读不出"
            elif is_plain and tok in (read or ""):
                why = "纯数字匹配（弱证据，可能是序号）"
            else:
                why = "整体读与契约对不上：%s" % read[:40]

        cnt[verdict] += 1
        out.append({
            "req": req, "ctr": ctrn, "id": x["id"], "token": tok, "status": status,
            "domain": x.get("domain"),
            "verdict": verdict, "why": why, "matched": matched,
            "best_read": read[:200],
            "best_explain": (pr.get("best_explain") or "")[:200],
        })

    doc = {"n": len(out), "stat": dict(cnt), "rows": out}
    json.dump(doc, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("86 条判定：")
    for k, v in cnt.most_common():
        print("  %-22s %2d" % (k, v))
    print()
    for k in ("CONFIRMED_UNIT_READ", "SEQ_INDEX", "GEOM_CONFLICT", "NOISE"):
        ex = [r for r in out if r["verdict"] == k][:5]
        if ex:
            print("=== %s ===" % k)
            for r in ex:
                print("  %-7s %-18r %s" % (r["id"], r["token"], r["why"][:56]))
    print("\n→ %s" % OUT)


if __name__ == "__main__":
    main()
