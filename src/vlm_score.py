# -*- coding: utf-8 -*-
"""vlm_score.py — 从契约反算"哪个引擎更靠谱"（数值层面，不靠印象）。

数据来源：合并契约里的每一项
  votes    {engine: 它读到的值}
  token    互证代表值（多数票）
  status   AUTO_PASS/ACCEPT/CONFLICT/SINGLE/OCR_NOISE/...
  l4.chosen  L4 裁决选中的值（含几何权威 C013 的结论）

四个指标（都只在**有交叉验证**的项上算，避免"独有读数"拉高自己）：
  1. 采纳率 agree_rate = 与最终选中值一致的次数 / 可交叉验证次数
     —— 可交叉验证 = 该项有 ≥2 家投票（单源项没有对错可言，不计入分母）
  2. 冲突率 conflict_rate = 参与冲突项次数 / 参与次数
  3. 独有率 unique_rate = 只有它读到的次数 / 参与次数（高 = 敏感但也可疑）
  4. 噪声率 noise_rate = 被判 OCR_NOISE 的项里它的占比

为什么不用"条数多"当靠谱：读得多只说明召回高，不代表读得对。
2026-12-07 实测就是教训：L1 读得最多、conf 0.9382 也很高，但把 792.2 读成 704.2，
是几何量测 + L2-a 的票把它顶掉的。
"""
import normalize


def _val(v):
    return v.get("text") if isinstance(v, dict) else v


def _k(text):
    """一致性键：**宽松键**（忽略 φ/∅ 前缀），无数字才回落到严格键。

    为什么不用 compare_key：`φ48` 与 `48` 是"符号丢失"不是读错，
    L4 自己按符号补全处理（R4）；用严格键会把这种差异算成错误，冤枉引擎。
    """
    k = normalize.loose_key(text or "")
    return k if k else normalize.compare_key(text or "")


def score_items(items):
    """返回 {engine: {n, unique, conflict, agree, noise, conf_mean, agree_rate, ...}}。"""
    per = {}
    for it in items:
        votes = it.get("votes") or {}
        if not votes:
            continue
        status = it.get("status") or ""
        chosen = (it.get("l4") or {}).get("chosen") or it.get("token") or ""
        ck = _k(chosen)
        multi = len(votes) >= 2
        for eng, v in votes.items():
            s = per.setdefault(eng, {"n": 0, "unique": 0, "conflict": 0, "agree": 0,
                                     "multi": 0, "noise": 0, "conf_sum": 0.0, "conf_n": 0,
                                     "geom_multi": 0, "geom_agree": 0, "values": set()})
            s["n"] += 1
            val = _val(v) or ""
            s["values"].add(_k(val))
            if len(votes) == 1:
                s["unique"] += 1
            if status == "CONFLICT":
                s["conflict"] += 1
            if status == "OCR_NOISE":
                s["noise"] += 1
            if multi:
                s["multi"] += 1
                if _k(val) == ck:
                    s["agree"] += 1
            # 几何权威项 = 唯一"外部真值"样本：STP 量测确认过的项
            if str((it.get("l4") or {}).get("reason_code") or "").startswith("C013") and multi:
                s["geom_multi"] += 1
                if _k(val) == ck:
                    s["geom_agree"] += 1
            if it.get("conf") is not None and eng == "paddle_l1":
                s["conf_sum"] += float(it["conf"])
                s["conf_n"] += 1

    out = {}
    for eng, s in per.items():
        out[eng] = {
            "n": s["n"],
            "values": len(s["values"]),
            "unique": s["unique"],
            "unique_rate": round(s["unique"] / s["n"], 3) if s["n"] else 0.0,
            "conflict": s["conflict"],
            "conflict_rate": round(s["conflict"] / s["n"], 3) if s["n"] else 0.0,
            "multi": s["multi"],
            "agree": s["agree"],
            "agree_rate": round(s["agree"] / s["multi"], 3) if s["multi"] else None,
            "noise": s["noise"],
            "noise_rate": round(s["noise"] / s["n"], 3) if s["n"] else 0.0,
            "geom_multi": s["geom_multi"],
            "geom_agree": s["geom_agree"],
            "geom_agree_rate": (round(s["geom_agree"] / s["geom_multi"], 3)
                                if s["geom_multi"] else None),
            "conf_mean": round(s["conf_sum"] / s["conf_n"], 4) if s.get("conf_n") else None,
        }
    return out


def rank(scored):
    """按采纳率排序（无交叉验证样本的排后面）。"""
    return sorted(scored.items(),
                  key=lambda kv: (-(kv[1]["agree_rate"] if kv[1]["agree_rate"] is not None else -1),
                                  kv[1]["conflict_rate"]))


def md_table(scored, vram=None):
    """Markdown 表：数值可靠性 + 显存占用。"""
    has_geom = any((s.get("geom_multi") or 0) > 0 for s in (scored or {}).values())
    head = "| 引擎 | 参与项 | 可交叉验证 | 采纳率 | 冲突率 | 独有率 | 噪声 |"
    sep = "|---|---|---|---|---|---|---|"
    if has_geom:
        head += " 几何项采纳 |"
        sep += "---|"
    head += " 显存峰值(MiB) | 显存增量(MiB) |"
    sep += "---|---|"
    L = [head, sep]
    labels = {"paddle_l1": "L1 PaddleOCR", "hunyuan_l2": "L2-a HunyuanOCR",
              "teleocr_l3": "L3 TeleOCR", "pdf_text": "PDF 文本层"}
    for eng, s in rank(scored):
        v = (vram or {}).get(eng) or {}
        cells = [labels.get(eng, eng), str(s["n"]), str(s["multi"]),
                 ("%.1f%%" % (s["agree_rate"] * 100)) if s["agree_rate"] is not None else "-",
                 "%.1f%%" % (s["conflict_rate"] * 100),
                 "%.1f%%" % (s["unique_rate"] * 100), str(s["noise"])]
        if has_geom:
            gr = s.get("geom_agree_rate")
            cells.append(("%.0f%% (%d/%d)" % (gr * 100, s["geom_agree"], s["geom_multi"]))
                         if gr is not None else "-")
        cells += [str(v.get("peak_mib") or "-"), str(v.get("delta_mib") or "-")]
        L.append("| " + " | ".join(cells) + " |")
    return L


def verdict(scored):
    """一句话结论（只陈述数据，不做超出样本的断言）。"""
    r = [(e, s) for e, s in rank(scored) if s["agree_rate"] is not None]
    if not r:
        return "本需求没有可交叉验证的项，无法比较（全是单源）"
    best = r[0]
    lines = []
    for e, s in r:
        lines.append("%s 采纳率 %.1f%%（%d/%d）、冲突率 %.1f%%"
                     % (e, s["agree_rate"] * 100, s["agree"], s["multi"],
                        s["conflict_rate"] * 100))
    return "；".join(lines) + "。注意：采纳率以互证/L4 选中值为基准，不是绝对真值。"
