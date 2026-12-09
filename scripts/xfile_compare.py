# -*- coding: utf-8 -*-
"""xfile_compare.py — 跨件一致性对比（同族件差异，契约级 diff）。

为什么用契约而不是重跑模型：两份契约已经把"读到了什么"固化下来了，
重跑只会引入新的随机性，还白烧 GPU。对比的是**读数集合**，不是图像。

用法：
  python scripts/xfile_compare.py out/chain_all3/A/contract.json out/chain_all3/B/contract.json
产物：
  out/xfile_compare/<A>_vs_<B>.json + 终端表格
"""
import argparse
import json
import os
import sys
import collections
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

# 这些域属于"标注/排版"，同族件本来就该不同，不参与一致性判断
# coord 也忽略：`X = 3264.61` 这类是**每张图各自的特征坐标**，同族件本来就不同，
# 拿它做一致性判断只会淹没真正的差异（实测：45+31 条全是坐标）。
IGNORE_DOMAINS = {"view_mark", "label", "kv", "text_en", "date", "bracket_mark", "coord"}


def load(path):
    # 支持通配：样本文件名常带 NBSP/全角字符，命令行手打必错
    if any(c in path for c in "*?["):
        import glob
        hits = sorted(glob.glob(path))
        if not hits:
            raise SystemExit("没有匹配：%s" % path)
        path = hits[0]
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def key_of(it):
    # 归一空白与等号两侧：`X = 1` 与 `X=1` 是同一个读数（OCR 层切分不同而已）
    t = (it.get("token") or "").strip()
    t = t.replace("＝", "=").replace("－", "-").replace("±", "±").replace("～", "~")
    t = re.sub(r"\s+", "", t)          # `19.6 ±0.1` 与 `19.6±0.1` 是同一个读数
    return (it.get("domain") or "other", t)


def _parse_dim(tok):
    """尺寸串 → (前缀段数, 名义值, 公差签名)。解析不了返回 None。

    只认标准形态：`570.9±0.3` / `2-6.9±0.1` / `644±0.5` / `30.5` / `φ48`。
    宁可返回 None（不参与配对），也不猜——错配一对会让"改版差异"变成假情报。
    """
    t = (tok or "").replace(" ", "").replace("φ", "").replace("Φ", "")
    m = re.match(r"^(\d*-)?(\d+(?:\.\d+)?)(?:±(\d+(?:\.\d+)?))?([A-Za-z]{0,2})$", t)
    if not m:
        return None
    nominal = float(m.group(2))
    if nominal == 0:
        return None
    return (m.group(1) or "", nominal, m.group(3) or "")


def pair_value_changes(only_a, only_b, max_rel=0.03):
    """在「仅 A / 仅 B」里找**同一字段的前后版本**（改版差异）。

    为什么需要：`only_a 791.7±0.5` / `only_b 644±0.5` 在集合 diff 里是两个孤值，
    人得自己猜"这俩是同一根外管的长度"。语义对齐就是把它们配起来给差值与百分比。

    配对纪律（保守到"宁可不配"）：
      - 分桶键 = (域, 公差签名)。公差一样才可能是同一处标注；
      - **桶内两侧各 1 个** → 直接配对（唯一性强，实测 791.7±0.5 ↔ 644±0.5）；
      - 桶内个数相同且 >1 → 按名义值排序逐个配，相对差 ≤ `max_rel` 才留；
      - 数量不等 → **整桶不配**（11 个 ±0.1 对 2 个，随便配就是编故事）。
    """
    ba, bb = collections.defaultdict(list), collections.defaultdict(list)
    for (dom, tok), n in only_a.items():
        p = _parse_dim(tok)
        if p:
            ba[(dom, p[2])].append((tok, p[1], n))
    for (dom, tok), n in only_b.items():
        p = _parse_dim(tok)
        if p:
            bb[(dom, p[2])].append((tok, p[1], n))

    pairs = []
    for k in ba.keys() & bb.keys():
        la = sorted(ba[k], key=lambda x: x[1])
        lb = sorted(bb[k], key=lambda x: x[1])
        if len(la) != len(lb):
            continue
        for (ta, va, na), (tb, vb, nb) in zip(la, lb):
            rel = abs(vb - va) / max(va, vb)
            if len(la) > 1 and rel > max_rel:
                continue
            pairs.append({"domain": k[0], "tol": k[1] or "-", "a": ta, "b": tb,
                          "a_n": na, "b_n": nb,
                          "a_nominal": va, "b_nominal": vb,
                          "delta": round(vb - va, 3), "pct": round((vb - va) / va * 100, 2)})
    pairs.sort(key=lambda x: -abs(x["pct"]))
    return pairs


def compare(a, b, ignore=IGNORE_DOMAINS):
    ca = collections.Counter(key_of(i) for i in a["items"] if i.get("domain") not in ignore)
    cb = collections.Counter(key_of(i) for i in b["items"] if i.get("domain") not in ignore)
    common = {k: min(ca[k], cb[k]) for k in ca.keys() & cb.keys()}
    only_a = {k: ca[k] for k in ca.keys() - cb.keys()}
    only_b = {k: cb[k] for k in cb.keys() - ca.keys()}
    count_diff = {k: (ca[k], cb[k]) for k in ca.keys() & cb.keys() if ca[k] != cb[k]}

    by_domain = {}
    for tag, d in (("common", common), ("only_a", only_a), ("only_b", only_b)):
        for (dom, _tok) in d:
            by_domain.setdefault(dom, {"common": 0, "only_a": 0, "only_b": 0})[tag] += 1
    # 语义对齐：把「仅A/仅B」里能确定是同一处的配起来 → 改版差异（给差值与百分比）
    changed = pair_value_changes(only_a, only_b)
    return {"a": os.path.basename(a["source"]["file"]), "b": os.path.basename(b["source"]["file"]),
            "a_items": len(a["items"]), "b_items": len(b["items"]),
            "common": len(common), "only_a": len(only_a), "only_b": len(only_b),
            "count_diff": len(count_diff), "value_changed": len(changed),
            "value_changed_list": changed,
            "by_domain": by_domain,
            "only_a_sample": [{"domain": k[0], "token": k[1], "n": v}
                              for k, v in sorted(only_a.items())[:20]],
            "only_b_sample": [{"domain": k[0], "token": k[1], "n": v}
                              for k, v in sorted(only_b.items())[:20]],
            "count_diff_sample": [{"domain": k[0], "token": k[1], "a": v[0], "b": v[1]}
                                  for k, v in sorted(count_diff.items())[:20]]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "xfile_compare"))
    a = ap.parse_args()
    r = compare(load(a.a), load(a.b))
    os.makedirs(a.out, exist_ok=True)
    tag = "%s_vs_%s" % (os.path.splitext(r["a"])[0][:24], os.path.splitext(r["b"])[0][:24])
    p = os.path.join(a.out, tag + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=2)

    print("A %s（%d 项）  B %s（%d 项）" % (r["a"], r["a_items"], r["b"], r["b_items"]))
    print("共有 %d 值 / 仅 A %d / 仅 B %d / 同值不同次数 %d"
          % (r["common"], r["only_a"], r["only_b"], r["count_diff"]))
    if r["value_changed_list"]:
        print("语义对齐：%d 处疑为同一字段改版（公差相同 + 桶内唯一）" % r["value_changed"])
        for c in r["value_changed_list"]:
            print("  %-10s %-16s → %-16s  Δ%+g（%+g%%）"
                  % (c["domain"], c["a"], c["b"], c["delta"], c["pct"]))
    print("按域：")
    for dom, v in sorted(r["by_domain"].items(), key=lambda x: -(x[1]["only_a"] + x[1]["only_b"])):
        print("  %-12s 共有 %-4d 仅A %-4d 仅B %-4d" % (dom, v["common"], v["only_a"], v["only_b"]))
    print("仅 A 样例：%s" % ", ".join("%s:%s" % (x["token"], x["n"]) for x in r["only_a_sample"][:8]))
    print("仅 B 样例：%s" % ", ".join("%s:%s" % (x["token"], x["n"]) for x in r["only_b_sample"][:8]))
    print("产物：%s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
