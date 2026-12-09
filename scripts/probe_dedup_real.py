# -*- coding: utf-8 -*-
"""入口去重真实效果实测（P0 调研，§十四 bge-m3 选型的**下游验证**）。

§十四 只测了"模型能不能跑、区分度够不够"（用构造样本）。本节测真正要回答的问题：
**在 21 件真实图纸上，bge-m3 打簇会不会把"长得像但必须都留"的件误判成重复？**

为什么这是最高风险场景：
  21 件里有 **5 对"同零件正确/错误配对"**（T01~T05），错误版只在正确版上改了几处
  尺寸/标注。它们的文本相似度会非常高。如果阈值 0.85 把它们判成重复，
  **丢掉的正是"错误图纸"——也就是本该被审出来的那个件**。
  另有 3 个 DP13201 系列外管（H67A/H66A二排/H66A三排），图号相邻、名称极像。

本批**没有任何一对真重复**，所以：
  - 正样本方向（该去重的有没有去重）**无法在本批验证**；
  - 负样本方向（不该去重的有没有被误判）**可以严格验证**，且这是代价高的一侧。

用法：
    python scripts/probe_dedup_real.py --dir "../../projects/工程实例"
    python scripts/probe_dedup_real.py --dir ... --json out/probe_dedup.json --mat
"""
import argparse
import glob
import hashlib
import io
import json
import os
import re
import sys

import numpy as np

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "models", "pylibs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ONNX_DIR = os.path.join(BASE, "models", "bge_m3_onnx")

import pymupdf  # noqa: E402

# 已知的"同族但必须都留"配对（只用于报告分组，不参与判定）
PAIR_RULES = [
    (r"^T(\d\d)_.*正确图纸", "TB%d"),   # T01 正确
    (r"^T(\d\d)_.*错误图纸", "TB%d"),   # T01 错误  → 同组 = 负样本对
]


def _text_blocks(page):
    """按行取文本，保留行结构（行结构本身有区分度：哪一行是哪个字段）。"""
    lines = []
    for blk in page.get_text("dict")["blocks"]:
        for ln in blk.get("lines", []):
            s = "".join(sp["text"] for sp in ln.get("spans", []))
            s = s.strip()
            if s:
                lines.append((ln["bbox"], s))
    return lines


def _in_titleblock(bbox, page):
    """标题栏惯例区：右下。x>0.68W 且 y>0.60H。"""
    W, H = page.rect.width, page.rect.height
    x0, y0 = bbox[0], bbox[1]
    return x0 > W * 0.68 and y0 > H * 0.60


NUM_RE = re.compile(r"\d+(?:\.\d+)?")
DIM_RE = re.compile(r"[φΦ⌀Øø]\s*\d+(?:\.\d+)?|±\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:±|-)\s*\d+(?:\.\d+)?")


def extract(path):
    """返回一件文件的多种文本视图 + 指纹。"""
    d = pymupdf.open(path)
    full_lines, title_lines = [], []
    n_chars = 0
    per_page = []
    for pg in d:
        lines = _text_blocks(pg)
        per_page.append(len(lines))
        for bb, s in lines:
            full_lines.append(s)
            n_chars += len(s.replace(" ", ""))
            if _in_titleblock(bb, pg):
                title_lines.append(s)
    d.close()

    full = "\n".join(full_lines)
    title = "\n".join(title_lines)
    nums = " ".join(NUM_RE.findall(full))
    dims = " ".join(DIM_RE.findall(full))
    # 内容指纹：原始字节 + 文本（归一化后）
    with open(path, "rb") as f:
        raw = hashlib.sha256(f.read()).hexdigest()
    norm = re.sub(r"\s+", "", full)
    return {
        "path": path,
        "name": os.path.basename(path),
        "views": {"full": full, "title": title, "nums": nums, "dims": dims},
        "n_chars": n_chars,
        "n_lines": len(full_lines),
        "n_title_lines": len(title_lines),
        "sha_raw": raw,
        "sha_text": hashlib.sha256(norm.encode("utf-8")).hexdigest(),
        "pages": len(per_page),
    }


def group_of(name):
    for pat, fmt in PAIR_RULES:
        m = re.match(pat, name)
        if m:
            return fmt % int(m.group(1))
    if "DP13201-0176" in name or "13201-0176" in name:
        return "SERIES_13201-0176"
    m = re.search(r"DP13201-0\d{3}", name)
    if m:
        return "SERIES_DP13201"
    return None


def load_model():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    so = ort.SessionOptions()
    so.intra_op_num_threads = min(16, os.cpu_count() or 8)
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(
        os.path.join(ONNX_DIR, "model_quantized.onnx"),
        sess_options=so, providers=["CPUExecutionProvider"])
    in_names = [i.name for i in sess.get_inputs()]
    tok = Tokenizer.from_file(os.path.join(ONNX_DIR, "tokenizer.json"))
    tok.enable_truncation(max_length=512)
    tok.enable_padding(length=None)
    return sess, tok, in_names


def make_encoder(sess, tok, in_names):
    def enc(batch):
        if not batch:
            return np.zeros((0, 1024), dtype=np.float32)
        e = tok.encode_batch(batch)
        ids = np.array([x.ids for x in e], dtype=np.int64)
        mask = np.array([x.attention_mask for x in e], dtype=np.int64)
        feed = {}
        for n in in_names:
            if n == "input_ids":
                feed[n] = ids
            elif n == "attention_mask":
                feed[n] = mask
            elif n == "token_type_ids":
                feed[n] = np.zeros_like(ids)
        h = sess.run(None, feed)[0]
        v = h[:, 0, :] if h.ndim == 3 else h
        n = np.linalg.norm(v, axis=1, keepdims=True)
        n[n == 0] = 1.0
        return v / n
    return enc


def embed_doc(enc, tok, text, mode, chunk_tokens=480, max_chunks=4):
    """三种输入策略，实测对比：
      trunc : 直接截断到 512 token（最省，但长文档丢尾部）
      chunk : 按行切块、各块 embedding 取均值再归一（长文档不丢）
      head  : 只取前 512 token（同 trunc，语义上=标题/开头优先）→ 与 trunc 合并
    """
    if not text.strip():
        return None
    if mode == "trunc":
        return enc([text])[0]
    # 按行切块
    lines = text.split("\n")
    chunks, cur, cur_n = [], [], 0
    for ln in lines:
        n = len(tok.encode(ln).ids)
        if cur and cur_n + n > chunk_tokens:
            chunks.append("\n".join(cur))
            cur, cur_n = [ln], n
        else:
            cur.append(ln)
            cur_n += n
        if len(chunks) >= max_chunks:
            break
    if cur:
        chunks.append("\n".join(cur))
    if not chunks:
        return None
    v = enc(chunks[:max_chunks])
    m = v.mean(axis=0)
    nv = np.linalg.norm(m)
    return m / nv if nv else m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--json", default="")
    ap.add_argument("--mat", action="store_true", help="打印完整相似度矩阵")
    ap.add_argument("--mode", default="chunk", choices=["trunc", "chunk"])
    ap.add_argument("--view", default="full", choices=["full", "title", "nums", "dims"])
    ap.add_argument("--strip-tpl", action="store_true",
                    help="剥离跨件共同行（模板行）后再 embedding。共用标题栏/技术要求/公差表"
                         "会把异类相似度顶上去，这一层是去重工程的标准做法")
    args = ap.parse_args()

    seen = {}
    for f in glob.glob(os.path.join(args.dir, "**", "*"), recursive=True):
        if os.path.isdir(f) or "__MACOSX" in f or not f.lower().endswith(".pdf"):
            continue
        seen.setdefault(os.path.realpath(f), f)
    files = sorted(seen.values())
    print("样本：%d 件（按 realpath 去重）\n" % len(files))

    docs = [extract(f) for f in files]
    print("=== 1. 精确指纹（零成本，先做这一层） ===")
    dup_raw = {}
    dup_txt = {}
    for d in docs:
        dup_raw.setdefault(d["sha_raw"], []).append(d["name"])
        if d["n_chars"]:
            dup_txt.setdefault(d["sha_text"], []).append(d["name"])
    r = [v for v in dup_raw.values() if len(v) > 1]
    t = [v for v in dup_txt.values() if len(v) > 1]
    print("  字节级完全重复：%d 组" % len(r))
    for g in r:
        print("    ", g)
    print("  文本级完全重复：%d 组（仅对有文本层的件有效）" % len(t))
    for g in t:
        print("    ", g)
    if not r and not t:
        print("  → 本批**没有真重复件**。正样本方向无法标定，只能标定'不误杀'一侧。")

    print("\n=== 2. 文本规模（决定 embedding 策略） ===")
    print("  %-44s %6s %5s %6s %5s" % ("file", "chars", "行", "标题栏行", "视图长"))
    for d in docs:
        print("  %-44s %6d %5d %6d %5d" % (
            d["name"][:44], d["n_chars"], d["n_lines"], d["n_title_lines"],
            len(d["views"]["full"])))

    sess, tok, in_names = load_model()
    enc = make_encoder(sess, tok, in_names)
    enc(["预热"])

    # 只对有文本的件做 embedding（chars=0 的件走 RENDER_ONLY，去重靠 sha_raw/图像指纹）
    live = [d for d in docs if d["n_chars"] > 0]
    print("\n=== 3. 可做文本 embedding 的件：%d / %d ===" % (len(live), len(docs)))
    print("    （chars=0 的件没有文本可嵌入，其去重只能靠字节 sha / 图像感知哈希）")

    view = args.view

    # —— 模板剥离：跨件共同出现的行视为模板，剔掉 ——
    tpl_lines = set()
    tpl_stats = None
    if args.strip_tpl and view in ("full", "title"):
        from collections import Counter
        cnt = Counter()
        for d in live:
            lines = set()
            for ln in d["views"][view].split("\n"):
                k = re.sub(r"\s+", "", ln)
                if len(k) >= 2:
                    lines.add(k)
            for k in lines:
                cnt[k] += 1
        # 阈值：出现在 >=3 件且 >=15% 件数里 → 模板
        need = max(3, int(0.15 * len(live)))
        tpl_lines = {k for k, c in cnt.items() if c >= need}
        kept_chars = 0
        for d in live:
            old = d["views"][view]
            new = "\n".join(ln for ln in old.split("\n")
                            if re.sub(r"\s+", "", ln) not in tpl_lines)
            d["views"][view] = new
            kept_chars += len(new.replace("\n", "").replace(" ", ""))
        tpl_stats = (need, len(tpl_lines), kept_chars)
        print("\n=== 3b. 模板剥离（df >= %d 件视为模板行）===" % need)
        print("    剔除模板行 %d 条；剩余有效字符 %d" % (len(tpl_lines), kept_chars))
        print("    样例模板行（前 6 条）：")
        for k in sorted(tpl_lines)[:6]:
            print("      -", k[:60])

    embs = []
    for d in live:
        e = embed_doc(enc, tok, d["views"][view], args.mode)
        embs.append(e if e is not None else np.zeros(1024, dtype=np.float32))
    E = np.vstack(embs)
    print("    视图=%s  策略=%s  矩阵 %s" % (view, args.mode, E.shape))

    S = E @ E.T
    n = len(live)

    print("\n=== 4. 负样本对：同零件「正确 / 错误」配对（**必须不能判重复**） ===")
    neg_rows = []
    for i in range(n):
        for j in range(i + 1, n):
            gi, gj = group_of(live[i]["name"]), group_of(live[j]["name"])
            if gi and gi == gj:
                typ = "正确↔错误" if ("正确" in live[i]["name"] or "错误" in live[i]["name"]) else "同族"
                neg_rows.append((float(S[i, j]), typ, live[i]["name"], live[j]["name"]))
    neg_rows.sort(reverse=True)
    for s, typ, a, b in neg_rows:
        flag = "  ⚠️ 会误判去重" if s > 0.85 else ""
        print("  %.4f  [%s] %s  ↔  %s%s" % (s, typ, a[:26], b[:26], flag))
    if neg_rows:
        mx_neg = neg_rows[0][0]
        print("\n  **最高负样本相似度 = %.4f**" % mx_neg)
        print("  → 粗簇阈值必须 > %.4f，否则会把这些件打成簇" % mx_neg)
    else:
        mx_neg = 0.0
        print("  本批无同族对")

    print("\n=== 5. 全矩阵最高相似度对（不看分组，找一样的最像的） ===")
    pairs = []
    for i in range(n):
        for j in range(i + 1, n):
            pairs.append((float(S[i, j]), live[i]["name"], live[j]["name"]))
    pairs.sort(reverse=True)
    for s, a, b in pairs[:12]:
        gi, gj = group_of(a), group_of(b)
        mark = " [同族]" if (gi and gi == gj) else ""
        print("  %.4f  %-30s %s%s" % (s, a[:30], b[:30], mark))

    sims = np.array([p[0] for p in pairs])
    print("\n  分布：mean=%.3f  p50=%.3f  p95=%.3f  max=%.3f  min=%.3f" % (
        sims.mean(), np.percentile(sims, 50), np.percentile(sims, 95), sims.max(), sims.min()))

    print("\n=== 6. 阈值扫描：不同阈值下会被打成「疑似重复」的件数 ===")
    print("  %-8s %-10s %-10s %s" % ("阈值", "簇数", "涉及件数", "含负样本对?"))
    for th in (0.80, 0.85, 0.88, 0.90, 0.92, 0.94, 0.96, 0.98):
        # 并查集
        parent = list(range(n))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for i in range(n):
            for j in range(i + 1, n):
                if S[i, j] > th:
                    a, b = find(i), find(j)
                    if a != b:
                        parent[a] = b
        cl = {}
        for i in range(n):
            cl.setdefault(find(i), []).append(i)
        multi = [v for v in cl.values() if len(v) > 1]
        involved = sum(len(v) for v in multi)
        bad = sum(1 for v in multi for i in v for j in v
                  if i < j and group_of(live[i]["name"]) and group_of(live[i]["name"]) == group_of(live[j]["name"]))
        print("  %-8.2f %-10d %-10d %s" % (th, len(cl), involved, ("是 (%d 对)" % bad) if bad else "否"))

    if args.mat:
        print("\n=== 7. 相似度矩阵 ===")
        short = [d["name"][:12] for d in live]
        print("        " + " ".join("%-12s" % s[:12] for s in short))
        for i in range(n):
            print("%-12s" % short[i][:12] + " ".join("%-12.3f" % S[i, j] for j in range(n)))

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        out = {
            "dir": os.path.abspath(args.dir),
            "mode": args.mode,
            "view": args.view,
            "strip_tpl": bool(args.strip_tpl),
            "tpl_lines": sorted(tpl_lines)[:200] if args.strip_tpl else [],
            "n": n,
            "files": [d["name"] for d in live],
            "groups": [group_of(d["name"]) for d in live],
            "n_chars": [d["n_chars"] for d in live],
            "exact_dup_raw": r,
            "exact_dup_text": t,
            "sim": S.tolist(),
            "max_neg": mx_neg,
            "top_pairs": [{"sim": s, "a": a, "b": b} for s, a, b in pairs[:20]],
        }
        tmp = args.json + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, args.json)
        print("\n已写出 %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
