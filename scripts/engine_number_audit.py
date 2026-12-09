# -*- coding: utf-8 -*-
"""engine_number_audit.py — 逐引擎数值验证：把每个引擎读出的数字，拿去和交付结果图对。

## 为什么要这一层

`text_recall` 只回答"这个 token 有没有被读到"，不回答**数字对不对**。
而下游要的是数字：`50.95` 被读成 `5095`、`8.85` 被读成 `8.35`，在召回口径里都算"读到了"。

交付结果图（`结果内部图纸/*.dwg` → DXF）的 DIMENSION 是 AutoCAD 量出的**几何真值**，
车间已验证，是这条链上唯一干净的数值基准。所以：

    引擎读数数值  vs  交付图 DIMENSION measure

## 口径（都是在真数据上定的）

- **容差**：`max(ABS_TOL, REL_TOL × 真值)`。交付图记几何值（`50.95`），图纸标名义值（`51`），
  两者本来就差 0.05；ABS_TOL 必须盖住这个差，又不能大到把 `5.0/5.5` 判成同一个。
- **精度**：一个引擎的读数里，能对上真值的比例（多读的派生尺寸/无关标注会拉低它，
  所以 precision 低不代表读错，要看 near-miss 样本）。
- **召回**：交付真值里，被该引擎读到的比例。
- **near-miss**：对不上但误差 <5% 的值——这才是"误读"（小数点错位、数字认错）；
  误差 >5% 的多半是别的标注，不计入误读。

## 输出

每引擎 × 每需求：hit / near-miss / 其他，以及 near-miss 样本（真值 → 读数）。
"""
import argparse
import glob
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
import crosscheck  # noqa: E402

DXF_CACHE = os.path.join(ROOT, "tmp", "_res_dxf")

ABS_TOL = 0.16          # 盖住"几何值 vs 名义值"的差（实测最大 0.15：50.95 vs 51）
REL_TOL = 0.004         # 大尺寸按比例放宽（570.9 → ±2.3）
NEAR_PCT = 0.05         # 5% 以内算"误读"，超过算"别的标注"

# 读数字：先剥尺寸符号与数量前缀，再取所有数（`2-φ2.4±0.08` → 2.4、0.08）
_RE_NUM = re.compile(r"\d+(?:\.\d+)?")
_RE_COUNT_PREFIX = re.compile(r"^\s*\d+\s*[-－]\s*(?=[φΦØø∅Rr√△])")
_RE_SYMBOLS = "φΦØø∅±╳×*Rr√△◇⌖⊥∥◎▱⌒∠⊚⊕°"


def extract_numbers(text):
    """从一个 token 里取"尺寸数值"（去掉数量前缀与符号位）。"""
    s = (text or "").strip()
    s = _RE_COUNT_PREFIX.sub("", s)
    out = []
    for m in _RE_NUM.finditer(s):
        v = m.group(0)
        # 前一个字符是字母/符号 → 可能是型号（M6、GB/T 2326、2026.08）
        start = m.start()
        prev = s[start - 1] if start > 0 else ""
        if prev and (prev.isalpha() or prev in _RE_SYMBOLS):
            pass                     # 保留（φ5、R5 的数值是真尺寸）
        try:
            out.append(float(v))
        except ValueError:
            continue
    return out


def truth_of(dxf_path):
    import ezdxf
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    vals = []
    for e in msp:
        if e.dxftype() != "DIMENSION":
            continue
        try:
            v = float(e.get_measurement())
        except Exception:
            continue
        if v > 0:
            vals.append(round(v, 3))
    return sorted(set(vals))


def _tol(truth):
    return max(ABS_TOL, REL_TOL * abs(truth))


def audit_engine(nums, truth):
    """**以真值为中心**：每条交付尺寸去找"最接近的那个读数"。

    反过来（每个读数找最近真值）会重复消费同一条真值——实测 6.0 对 5.8 记成"误读"，
    其实那是"图纸标名义 6、交付图记几何 5.8"的同一条特征，被当成两次匹配。
    以真值为中心时，每条真值最多记一次：命中 / 误读（近似但不等）/ 漏读。
    """
    hit_vals, near, missed = [], [], []
    nums_left = sorted(nums)
    for t in truth:
        if not nums_left:
            missed.append(t)
            continue
        best_i, best_d = None, None
        for i, v in enumerate(nums_left):
            d = abs(v - t)
            if best_d is None or d < best_d:
                best_i, best_d = i, d
        v = nums_left[best_i]
        if best_d <= _tol(t):
            hit_vals.append((v, t))
            nums_left.pop(best_i)
        elif best_d <= NEAR_PCT * max(1.0, abs(t)):
            # 误读也要**消费掉这个读数**，否则同一个数会被多条真值重复认领：
            # 实测 `50.15` 一条读数被判成同时对应 48.089/50.947/51.11/52.011/52.563
            # 五条真值，误读样本因此虚高 5 倍。
            near.append((v, t, round(best_d, 3)))
            nums_left.pop(best_i)
        else:
            missed.append(t)
    return {"hit": hit_vals, "near": near, "truth_missed": missed,
            "n_numbers": len(nums)}


def _match_req_dir(req, cands):
    import difflib
    num = (req.split() or [""])[0]
    same = [c for c in cands if (c.split() or [""])[0] == num]
    pool = same or list(cands)
    best, score = None, -1.0
    for c in pool:
        sc = difflib.SequenceMatcher(None, req.lower(), c.lower()).ratio()
        if sc > score:
            best, score = c, sc
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="结果内部图纸目录")
    ap.add_argument("--parse", required=True, help="需求客户图纸目录")
    ap.add_argument("--dxf", default=DXF_CACHE)
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "engine_number_audit.json"))
    a = ap.parse_args()

    reqs = [d for d in os.listdir(a.parse) if os.path.isdir(os.path.join(a.parse, d))]
    report = {}
    print("%-12s %-12s %5s %5s %5s %9s" %
          ("需求", "引擎", "读数", "命中", "误读", "覆盖"))
    for req in sorted(os.listdir(a.src)):
        rdir = os.path.join(a.src, req)
        if not os.path.isdir(rdir):
            continue
        dxfs = [os.path.join(a.dxf, f) for f in os.listdir(a.dxf)
                if f.startswith(req.replace(" ", "_") + "__") and "内部加工" in f]
        if not dxfs:
            continue
        truth = sorted({v for p in dxfs for v in truth_of(p)})
        pname = _match_req_dir(req, reqs) or req
        praw = glob.glob(os.path.join(a.parse, pname, "解析", "**", "reads_raw_p*.json"),
                         recursive=True)
        if not praw or not truth:
            print("%-12s 跳过（无 reads_raw 或真值）" % req)
            continue
        per_engine = {}
        for f in praw:
            raw = json.load(io.open(f, encoding="utf-8"))
            for eng, toks in (raw.get("engines") or {}).items():
                bucket = per_engine.setdefault(eng, [])
                for t in toks or []:
                    txt = t.get("text")
                    # **只取尺寸域**：`安装孔，标记为'b'，共9处` 里的 9 是数量、
                    # `目标B1-B9` 是编号、`9、颜色：黑色` 是序号——不筛掉它们，
                    # 就会把它们当成"尺寸读数 9.0"去和交付真值 8.6 比，得出假误读
                    # （2026-12-08 实测，见 docs/02-执行/引擎数值验证 的修正记录）。
                    dom = crosscheck.domain_of(txt)
                    raw_s = (txt or "").strip()
                    # `domain_of` 对"数量前缀 + 尺寸"这种形态判不准（`2-φ2.4±0.08`
                    # 落在 other），所以补一条：**含尺寸符号或带小数**也算尺寸型，
                    # 但"共9处 / 目标B1-B9 / 9、颜色"这类（纯整数、无符号）不收。
                    has_dim_sym = any(ch in raw_s for ch in "φΦØø∅±Rr")
                    has_decimal = re.search(r"\d\.\d", raw_s) is not None
                    if dom != "dimension" and not (has_dim_sym or has_decimal):
                        continue
                    # 纯"字母+数字"且无小数点/无公差符号的短串（B9、M6）是编号/规格
                    if re.fullmatch(r"[A-Za-z]{1,3}\d{1,3}", (txt or "").strip()):
                        continue
                    bucket.extend(extract_numbers(txt))
        entry = {"truth_n": len(truth), "truth": truth, "engines": {}}
        for eng, nums in sorted(per_engine.items()):
            r = audit_engine(nums, truth)
            covered = len({round(t, 3) for _v, t in r["hit"]})
            entry["engines"][eng] = {
                "n_numbers": len(nums), "hit": len(r["hit"]), "near": len(r["near"]),
                "truth_cover": covered,
                "near_samples": [{"read": v, "truth": t, "delta": d} for v, t, d in r["near"][:8]],
                "missed": r["truth_missed"][:12],
            }
            print("%-12s %-12s %5d %5d %5d %8d/%d" %
                  (req, eng, len(nums), len(r["hit"]), len(r["near"]),
                   covered, len(truth)))
        report[req] = entry

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with io.open(a.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print("\n写入 %s" % a.out)


if __name__ == "__main__":
    sys.exit(main())
