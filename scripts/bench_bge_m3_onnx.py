# -*- coding: utf-8 -*-
"""bge-m3 ONNX CPU 实测（P0 调研，§十四 配套·路径 C）。

为什么走 ONNX：本机 i9-13900KF 无 AVX512，llama-cpp-python 所有官方 win wheel
均按 AVX512 编译（CPU 版与 Vulkan 版实测均 0xc000001d 非法指令）；
本机无 CMake/MSVC，自己编译 llama.cpp 需装数 GB VS Build Tools。
→ onnxruntime 官方 wheel 用保守指令集，是唯一可直接跑的路。

模型：Xenova/bge-m3 onnx/model_quantized.onnx（int8）
聚合：bge-m3 dense 用 CLS token + L2 归一化。
"""
import argparse
import io
import json
import os
import sys
import time

import numpy as np

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "models", "pylibs"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mtext_clean import clean_mtext

ONNX_DIR = os.path.join(BASE, "models", "bge_m3_onnx")
SAMPLES = os.path.join(BASE, "models", "_embed_samples.jsonl")


def load_texts():
    texts = []
    with io.open(SAMPLES, encoding="utf-8") as f:
        for line in f:
            o = json.loads(line)
            cl, _ = clean_mtext(o["text"])
            if cl:
                texts.append(cl)
    return texts


def cos(a, b):
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return 0.0 if na == 0 or nb == 0 else float(a @ b / (na * nb))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--batch", type=int, default=16)
    args = ap.parse_args()

    import onnxruntime as ort
    from tokenizers import Tokenizer

    model_path = os.path.join(ONNX_DIR, "model_quantized.onnx")
    if not os.path.exists(model_path):
        print("缺模型：", model_path)
        return 1

    th = args.threads or min(16, os.cpu_count() or 8)
    so = ort.SessionOptions()
    so.intra_op_num_threads = th
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    t0 = time.time()
    sess = ort.InferenceSession(model_path, sess_options=so, providers=["CPUExecutionProvider"])
    load_s = time.time() - t0
    in_names = [i.name for i in sess.get_inputs()]
    out_names = [o.name for o in sess.get_outputs()]
    out_shape = sess.get_outputs()[0].shape
    print("加载耗时 %.2fs ｜ threads=%d" % (load_s, th))
    print("输入:", in_names)
    print("输出:", out_names, "shape=", out_shape)

    tok = Tokenizer.from_file(os.path.join(ONNX_DIR, "tokenizer.json"))
    tok.enable_truncation(max_length=512)
    tok.enable_padding(length=None)

    texts = load_texts()
    print("样本数：%d" % len(texts))

    def encode(batch):
        encs = tok.encode_batch(batch)
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        feed = {}
        for n in in_names:
            if n == "input_ids":
                feed[n] = ids
            elif n == "attention_mask":
                feed[n] = mask
            elif n == "token_type_ids":
                feed[n] = np.zeros_like(ids)
        outs = sess.run(None, feed)
        h = outs[0]
        # 3D → CLS pooling（bge-m3 dense 用 CLS）；2D → 已是句向量
        v = h[:, 0, :] if h.ndim == 3 else h
        n = np.linalg.norm(v, axis=1, keepdims=True)
        n[n == 0] = 1.0
        return v / n

    # 预热
    encode(["预热"])

    # 吞吐（分批）
    t0 = time.time()
    chunks = []
    for i in range(0, len(texts), args.batch):
        chunks.append(encode(texts[i:i + args.batch]))
    embs = np.vstack(chunks)
    dur = time.time() - t0
    print("\n吞吐：%d 条 / %.3fs = %.1f 条/秒 ｜ batch=%d ｜ 维度 %d" % (
        len(texts), dur, len(texts) / dur, args.batch, embs.shape[1]))

    # 区分度
    print("\n=== 区分度验证（cosine）===")

    def find(kw):
        for i, t in enumerate(texts):
            if kw in t:
                return i
        return None

    pairs = []
    # 同文本（清洗后相同）→ 期望≈1.0
    dup = {}
    for i, t in enumerate(texts):
        if t in dup:
            pairs.append(("同文本 [%s]" % t[:14], dup[t], i))
            break
        dup[t] = i
    a, b = find("审 核"), find("批 准")
    if a is not None and b is not None:
        pairs.append(("同类标题栏 审核↔批准", a, b))
    c1, c2 = find("有限公司"), find("机加工图")
    if c1 is not None and c2 is not None:
        pairs.append(("异类 公司名↔图名", c1, c2))
    d1, d2 = find("F-KRD"), find("Third Angle")
    if d1 is not None and d2 is not None:
        pairs.append(("异类 图号↔投影法", d1, d2))
    e1, e2 = find("1:1"), find("1:2")
    if e1 is not None and e2 is not None:
        pairs.append(("近义 比例1:1↔1:2", e1, e2))

    for name, i, j in pairs:
        print("  %-28s %.4f   [%s] vs [%s]" % (
            name, cos(embs[i], embs[j]), texts[i][:12], texts[j][:12]))

    # 全量重复项最高相似度
    mx = 0.0
    seen = {}
    for i, t in enumerate(texts):
        if t in seen:
            mx = max(mx, cos(embs[seen[t]], embs[i]))
        else:
            seen[t] = i
    print("  同文本重复项最高 cosine: %.4f（应≈1.0）" % mx)

    # 分布：随机对的平均相似度（衡量区分度是否够）
    rng = np.random.default_rng(42)
    idx = rng.integers(0, len(embs), size=(400, 2))
    sims = [cos(embs[i], embs[j]) for i, j in idx if i != j]
    print("  随机对相似度：mean=%.3f  p95=%.3f  max=%.3f" % (
        float(np.mean(sims)), float(np.percentile(sims, 95)), float(np.max(sims))))

    # 资源
    try:
        import ctypes
        class PMC(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
        ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        print("\n进程工作集：%.0f MB" % (pmc.WorkingSetSize / 1048576))
    except Exception:
        pass
    print("模型文件：%.0f MB" % (os.path.getsize(model_path) / 1048576))
    return 0


if __name__ == "__main__":
    sys.exit(main())
