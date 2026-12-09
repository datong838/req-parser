# -*- coding: utf-8 -*-
"""确定性 CI：同一输入连跑 N 次，哈希必须完全一致（方案 §7.5 第五层）。

治什么
------
一次治三类：
- E① 采样参数未锁 → 三次输出不同
- E④ 贪心退化循环 → 三次长度/内容不同
- C⑨ 遍历序决定输出序 → 同样内容、不同顺序

怎么判
------
对每次结果算两个哈希：
  text_hash   输出原文（模型侧确定性）
  cfg_hash    解码配置（配置侧确定性，来自 decode_lock.cfg_hash）
任一不一致 → 退出码 1，并打印第一次出现分歧的位置（前 80 字符差异）。

用法
----
    python scripts/check_determinism.py --dry            # 只校验配置锁（不占 GPU）
    python scripts/check_determinism.py --image a.png --engine hunyuan_l2 --runs 3
"""

import argparse
import hashlib
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def first_diff(a, b):
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return i
    return n


# 确定性比较时**显式排除**的字段路径（方案 §5.1「契约确定性」那条 CI）。
# 必须是白名单式列举，不许用"所有含 ts 的键"这种模糊规则——模糊规则会在
# 某天把 timestamp 以外的字段一起放过，而报告上看不出来。
TIME_KEYS = ("ts",)


def strip_time(obj, path=""):
    """递归去掉时间字段 → (清洗后对象, 被去掉的路径列表)。

    返回去掉的路径，是为了让报告能写清"比较时排除了什么"。
    只排除不报告，等于把"我不比的字段"藏起来。
    """
    dropped = []
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in TIME_KEYS and isinstance(v, str):
                dropped.append("%s/%s" % (path, k))
                continue
            ov, dd = strip_time(v, "%s/%s" % (path, k))
            out[k] = ov
            dropped.extend(dd)
        return out, dropped
    if isinstance(obj, list):
        out = []
        for i, v in enumerate(obj):
            ov, dd = strip_time(v, "%s[%d]" % (path, i))
            out.append(ov)
            dropped.extend(dd)
        return out, dropped
    return obj, dropped


def canon(obj):
    """规范序列化：键排序 + 紧凑分隔符。字节比较必须走它，不能比 Python 对象。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def check_contract(dxf=None, runs=3):
    """契约确定性：同一 DXF 连跑 N 次，除时间戳外字节必须一致。

    → (ok, info)
    """
    import feature_extract as fe

    dxf = dxf or os.path.join(
        ROOT, "external-refs", "ocr", "testdata",
        "_codex_dwg_audit_20261014", "ascii_dxf", "CAD图纸集_T01-T05.dxf")
    if not os.path.exists(dxf):
        return False, {"reason": "样例 DXF 不存在：%s" % dxf}

    hashes, texts, dropped = [], [], []
    for _ in range(runs):
        doc = fe.build_contract(dxf, only_confirmed=True,
                                check_coverage=False)["doc"]
        clean, dd = strip_time(doc)
        s = canon(clean)
        hashes.append(sha(s))
        texts.append(s)
        dropped = dd

    ok = len(set(hashes)) == 1
    info = {"dxf": os.path.relpath(dxf, ROOT), "runs": runs,
            "hashes": hashes, "ok": ok,
            "excluded_time_paths": sorted(set(dropped)),
            "bytes": len(texts[0]) if texts else 0}
    if not ok:
        base = texts[0]
        for i, t in enumerate(texts[1:], 2):
            if t != base:
                pos = first_diff(base, t)
                info["first_divergence"] = {
                    "run": i, "pos": pos,
                    "a": base[max(0, pos - 60):pos + 60],
                    "b": t[max(0, pos - 60):pos + 60]}
                break
    return ok, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只校验配置锁，不跑模型")
    ap.add_argument("--image", default=None)
    ap.add_argument("--engine", default="hunyuan_l2")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--contract", action="store_true",
                    help="契约确定性：同一 DXF 连跑 N 次，除 ts 外字节一致（方案 §5.1）")
    ap.add_argument("--dxf", default=None)
    args = ap.parse_args()

    import decode_lock

    # 1) 配置侧：锁必须在、哈希必须算得出来
    try:
        h = decode_lock.cfg_hash()
        decode_lock.require_finish_reason()
        print("配置锁：✅ lock=true ｜ cfg_hash=%s ｜ ctx=%d"
              % (h, decode_lock.ctx()))
    except decode_lock.DecodeLockError as ex:
        print("配置锁：❌ %s" % ex)
        return 1

    dev = decode_lock.deviation(args.engine)
    if dev:
        print("⚠ 引擎 %s 存在**未解决偏离**（%s）：%s"
              % (args.engine, dev.get("status"), dev.get("reason", "")[:60]))
        print("  → 该引擎的确定性结论仅供参考，回归 0/1.0 前不得用于交付")

    if args.contract:
        ok, info = check_contract(args.dxf, args.runs)
        print("\n契约确定性：%s ×%d" % (info.get("dxf"), args.runs))
        if "reason" in info:
            print("  ❌ %s" % info["reason"])
            return 2
        print("  hash: %s" % " ".join(info["hashes"]))
        print("  排除字段（时间戳，只排除不隐藏）：%s"
              % (", ".join(info["excluded_time_paths"]) or "无"))
        if ok:
            print("  ✅ 除时间戳外 %d 次字节完全一致（%d 字节）" % (args.runs, info["bytes"]))
        else:
            d = info.get("first_divergence") or {}
            print("  ❌ 第 %s 次在位置 %s 分歧" % (d.get("run"), d.get("pos")))
            print("     1: …%s…" % (d.get("a") or ""))
            print("     %s: …%s…" % (d.get("run"), d.get("b") or ""))
            print("  → 治 C⑨：输出顺序/遍历序在变；查 sort 键与 dict 迭代")
        jf = os.path.join(ROOT, "out", "determinism_contract.json")
        os.makedirs(os.path.dirname(jf), exist_ok=True)
        with open(jf, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=2)
        print("  报告：%s" % jf)
        return 0 if ok else 1

    if args.dry:
        print("--dry：跳过推理。")
        return 0

    if not args.image or not os.path.exists(args.image):
        print("需要 --image（或加 --dry 只验配置）")
        return 2

    import gpu_lease
    print("\n连跑 %d 次：%s / %s" % (args.runs, args.engine,
                                 os.path.basename(args.image)))
    texts, metas = [], []
    for i in range(args.runs):
        r = gpu_lease.run_lease(args.engine, args.image)
        texts.append(r["text"])
        metas.append({"finish_reason": r.get("finish_reason"),
                      "len": len(r["text"]), "elapsed": r.get("elapsed_ocr")})
        print("  [%d/%d] len=%d finish=%s %.1fs"
              % (i + 1, args.runs, len(r["text"]), r.get("finish_reason"),
                 r.get("elapsed_ocr") or 0))

    hashes = [sha(t) for t in texts]
    ok = len(set(hashes)) == 1
    print("\ntext_hash: %s" % " ".join(hashes))
    if ok:
        print("✅ 确定性通过：%d 次输出完全一致" % args.runs)
    else:
        base = texts[0]
        for i, t in enumerate(texts[1:], 2):
            if t != base:
                pos = first_diff(base, t)
                print("❌ 第 %d 次与第 1 次在位置 %d 分歧" % (i, pos))
                print("   1: …%s…" % base[max(0, pos - 20):pos + 40].replace("\n", "⏎"))
                print("   %d: …%s…" % (i, t[max(0, pos - 20):pos + 40].replace("\n", "⏎")))
                break
        print("→ 说明有参数在漂（温度/惩罚/上下文/遍历序），查 config/decode.json")

    jf = os.path.join(ROOT, "out", "determinism.json")
    os.makedirs(os.path.dirname(jf), exist_ok=True)
    with open(jf, "w", encoding="utf-8") as f:
        json.dump({"engine": args.engine, "image": args.image, "runs": args.runs,
                   "cfg_hash": h, "text_hashes": hashes, "ok": ok,
                   "meta": metas}, f, ensure_ascii=False, indent=2)
    print("报告：%s" % jf)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
