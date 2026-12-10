# -*- coding: utf-8 -*-
"""geom_authority.py — 把 STP 几何量测**绑定到具体读数条目**，作为 L4 的权威候选。

为什么不能直接"把几何值塞进投票"
--------------------------------
`crosscheck._cluster` 靠 IoU 聚簇，几何值没有图纸坐标，塞进去只能落 `unlocated`，
和 I0047 这类真正冲突的项聚不到一簇——这就是 2026-12-07 前 STP 帮不上忙的原因。

所以绑定发生在**裁决层**（L4），不在投票层：
  1. 条目已由互证定出"谁投了什么"（含票型）；
  2. 这里按**数值**判断"这一项像不像某个几何特征"；
  3. 像 → 把几何值作为候选交给 L4；不像 → 明确回"无法绑定"，不许硬凑。

绑定判据（两档，全部确定性）
--------------------------
- match（R8）：|读数 − 几何值| ≤ max(0.3, 0.05%×几何值) → 同一特征的两种读法
- near （R9）：tol < |差值| ≤ max(2.0, 2%×几何值) → 像同一特征但读数不一致

超过 near 窗口 → 不绑定。**这不是失败，而是结论**：
读数与任何几何特征都不沾边（如实测的 704.2 距最近实体长度 88mm），
说明它既不是几何值的误读，也不是同一特征——大概率读的是别的特征，交人工。

强弱分档（防止把圆角半径当主尺寸）
--------------------------------
- length（实体包围盒最长边）→ strong
- diameter 且 count ≥ 2      → strong（重复出现的真实特征）
- 其余（count=1 的小直径）    → weak，只作证据，不参与 accept
"""
import re

import output_contract as oc

_STRONG_MIN_DIA = 1.0
_STRONG_MIN_COUNT = 2

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
# 直径/半径前缀（normalize_symbols 会把 ∅/⌀/Ø 统一成 φ，所以这里都以 φ 为主）
_DIA_RE = re.compile(r"[φΦ∅⌀Øø]|^\s*(?:DIA|RAD)\b", re.I)
# 处数前缀：`6-Ø7±0.1` → 6；`3/8-∅5.8` 是分数不是处数；`10-3.5` 后面跟数字不算处数
_RE_COUNT = re.compile(r"^\s*(\d+)\s*-\s*(?:[φΦ∅⌀Øø]|R\s*\d)", re.I)


def count_of(text):
    """处数：`6-Ø7±0.1` → 6。只认「处数-直径/半径」形态，范围与分数一律 None。

    为什么需要（2026-12-10 P5 鉴别）：数模里 Ø7 可能只有 1 处，图上写 `6-Ø7`
    表示 6 处；若拿 1 处实例去"佐证"6 处的标注，就是把两件不同的事对上，
    属于假阳性。要求 实例数 >= 处数 才算命中。
    """
    m = _RE_COUNT.match(text or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def _kind_of_text(text):
    """读数的语义类型：带 φ/Ø 前缀 → diameter；其余 → other（可参与 length 绑定）。

    为什么要这一条（2026-12-07 实测）：模型里 1.0/2.4/3.0 这种**圆角直径**俯拾即是，
    而图纸上裸写的 `1`、`3`、`0.4`（数量/序号/小尺寸）会与之数值相等 →
    不区分语义就会产出几十条"几何佐证"，把真证据埋掉。
    语义对齐后：`φ4.2` 只可能对上直径，`792.2` 只可能对上实体长度。
    """
    return "diameter" if _DIA_RE.search(text or "") else "other"


def _num(text):
    """从读数里取首个数值（`∅4.2±0.1` → 4.2、`φ48` → 48）。取不到返回 None。"""
    d = oc.parse_dimension(text or "")
    nom = d.get("nominal")
    if nom is None:
        return None
    m = _NUM_RE.search(str(nom))
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _kind_agree(measure_kind, text):
    """几何类型与读数语义必须对齐：直径 ← φ/Ø 前缀；长度 ← 不带直径前缀。"""
    tk = _kind_of_text(text)
    if measure_kind == "diameter":
        return tk == "diameter"
    return tk == "other"


def strength(m):
    if m.get("kind") == "length":
        return "strong"
    if m.get("kind") == "diameter":
        cnt = (m.get("detail") or {}).get("count", 0)
        if cnt >= _STRONG_MIN_COUNT and float(m.get("value") or 0) >= _STRONG_MIN_DIA:
            return "strong"
    return "weak"


def bind(items, measures, tol_abs=0.05, tol_rel=0.0005,
         near_abs=2.0, near_rel=0.02):
    """条目 × 几何量测 绑定。

    返回 (geom_by_item, evidence)
      geom_by_item: {item_index: {"kind","value","src","matched","delta","tol","near"}}
      evidence:     [{"item_index","token","kind","value","delta","strength"}]

    分组规则（2026-12-07 实测教训）：模型精度比图纸标注精度高。
    三层管实测 792.15 / 792.26 是**同一个名义 792.2**（差 0.11mm），
    若按"每个实体一个候选"判，读数 792.2 会同时像两层 → 误判归属不唯一。
    所以先把互相在容差内的量测并成一个名义组，再拿组去和读数比；
    只有落在**不同组**里才算真·归属不唯一。
    """
    strong = [m for m in (measures or []) if strength(m) == "strong"]
    weak = [m for m in (measures or []) if strength(m) != "strong"]

    # ---- 量测分组：容差内互相视为同一名义值 ----
    groups = []
    for m in sorted(strong, key=lambda x: float(x["value"])):
        v = float(m["value"])
        tol = max(tol_abs, tol_rel * abs(v))
        if groups and abs(v - groups[-1]["values"][-1]) <= tol:
            g = groups[-1]
            g["values"].append(v)
            g["members"].append(m)
            g["tol"] = max(g["tol"], tol)
        else:
            groups.append({"values": [v], "members": [m], "tol": tol})
    for g in groups:
        g["value"] = round(sum(g["values"]) / len(g["values"]), 3)
        g["kind"] = g["members"][0].get("kind")
        g["src"] = g["members"][0].get("src")
        # 该名义值的实例总数（同一特征的多处圆柱之和），供处数校验用
        g["count"] = sum(int((m.get("detail") or {}).get("count") or 0)
                         for m in g["members"])


    geom_by_item, evidence = {}, []

    for i, it in enumerate(items):
        if it.get("domain") != "dimension":
            continue
        cands = []
        own = _num(it.get("token", ""))
        if own is not None:
            cands.append((it.get("token", ""), own))
        for _eng, v in (it.get("votes") or {}).items():
            t = v.get("text") if isinstance(v, dict) else v
            n = _num(t or "")
            if n is not None:
                cands.append((t, n))
        if not cands:
            continue

        hits, best = [], None
        for g in groups:
            gv = float(g["value"])
            tol = max(float(g["tol"]), tol_abs)
            for text, val in cands:
                delta = abs(val - gv)
                if delta > tol:
                    continue
                if not _kind_agree(g["kind"], text):
                    continue            # 语义不对齐的不算（裸数字不当直径证据）
                cn = count_of(text)
                if cn is not None and int(g.get("count") or 0) < cn:
                    continue            # 处数对不上：`6-Ø7` 需要数模里至少 6 处 Ø7
                h = {"kind": g["kind"], "value": gv, "src": g["src"],
                     "matched": text, "delta": round(delta, 3),
                     "tol": round(tol, 3), "near": False}
                hits.append(h)
                if best is None or delta < best["delta"]:
                    best = h
        vals = sorted({h["value"] for h in hits})
        if len(vals) > 1:
            geom_by_item[i] = {"kind": best["kind"], "value": vals[0],
                               "src": best["src"], "matched": best["matched"],
                               "delta": best["delta"], "tol": best["tol"],
                               "near": False, "ambiguous": True, "candidates": vals}
            evidence.append({"item_index": i, "token": it.get("token", ""),
                             "kind": best["kind"], "value": vals[0],
                             "delta": best["delta"], "strength": "ambiguous",
                             "matched": best["matched"], "candidates": vals})
            continue
        if best:
            geom_by_item[i] = best
            evidence.append({"item_index": i, "token": it.get("token", ""),
                             "kind": best["kind"], "value": best["value"],
                             "delta": best["delta"], "strength": "strong",
                             "matched": best["matched"]})
            continue

        # near / 超公差带：只拿本项自身 token 比（票里的别的值不是"本项读数"）
        #
        # 2026-12-07 实测缺陷：`855±0.5` 与数模 856.08 相差 1.08mm（**超出公差带**），
        # 但因为超过 0.05% 容差就不绑定 → 判 ACCEPT 零提示。
        # 差值越大越不比对，等于把最该报的差异静默掉了。
        # 这里补：几何值与**图纸公差带**对账——落在带外且在可判窗口内 → 报冲突。
        near = None
        _band = None
        if own is not None:
            _d = oc.parse_dimension(it.get("token", ""))
            try:
                _lo, _hi = None, None
                if _d.get("mode") == "sym" and _d.get("upper"):
                    _t = float(str(_d["upper"]).lstrip("+-"))
                    _lo, _hi = own - _t, own + _t
                elif _d.get("mode") == "asym":
                    _lo = own + (float(str(_d["lower"]).lstrip("+-")) if _d.get("lower") else 0.0)
                    _hi = own + (float(str(_d["upper"]).lstrip("+-")) if _d.get("upper") else 0.0)
            except (TypeError, ValueError):
                _lo, _hi = None, None
            _band = (_lo, _hi) if (_lo is not None and _hi is not None) else None
        if _band and own is not None:
            for g in groups:
                gv = float(g["value"])
                if _kind_agree(g["kind"], it.get("token", "")) is False:
                    continue
                if _band[0] - max(near_abs, near_rel * abs(gv)) <= gv <= _band[1] + max(near_abs, near_rel * abs(gv)) \
                        and not (_band[0] <= gv <= _band[1]):
                    near = {"kind": g["kind"], "value": gv, "src": g["src"],
                            "matched": it.get("token", ""),
                            "delta": round(gv - own, 3),
                            "tol": round(max(float(g["tol"]), tol_abs), 3),
                            "near": True, "out_of_band": True}
                    break
        if own is not None and near is None:
            for g in groups:
                gv = float(g["value"])
                if not _kind_agree(g["kind"], it.get("token", "")):
                    continue
                delta = abs(own - gv)
                win = max(near_abs, near_rel * abs(gv))
                if delta <= win and delta > max(float(g["tol"]), tol_abs):
                    if near is None or delta < near["delta"]:
                        near = {"kind": g["kind"], "value": gv, "src": g["src"],
                                "matched": it.get("token", ""), "delta": round(delta, 3),
                                "tol": round(max(float(g["tol"]), tol_abs), 3),
                                "near": True}
        if near:
            geom_by_item[i] = near
            evidence.append({"item_index": i, "token": it.get("token", ""),
                             "kind": near["kind"], "value": near["value"],
                             "delta": near["delta"], "strength": "near",
                             "matched": near["matched"]})

    # 弱证据只记录，不参与裁决（人工可看，L4 不看）
    weak_hits = []
    for i, it in enumerate(items):
        if i in geom_by_item or it.get("domain") != "dimension":
            continue
        own = _num(it.get("token", ""))
        if own is None:
            continue
        for m in weak:
            if not _kind_agree(m["kind"], it.get("token", "")):
                continue
            if abs(own - float(m["value"])) <= 1e-9:
                weak_hits.append({"item_index": i, "token": it.get("token", ""),
                                  "kind": m["kind"], "value": m["value"],
                                  "strength": "weak", "note": "弱特征（单次小直径），仅作证据"})
                break
    return geom_by_item, {"bound": evidence, "weak": weak_hits,
                          "n_strong": len(strong), "n_weak": len(weak)}
