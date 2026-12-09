# -*- coding: utf-8 -*-
"""bench_layers_batch2.py — 逐层能力 + 显存三段耗时实测（批次2 需求客户图纸）。

为什么单独一个脚本
------------------
`foundation_check.py` 只回答"地基能不能用"（1 页、每层 1 次），
这个脚本回答"**这批真实需求图纸上每层表现如何、代价多大**"：

  M1b/L0  入口判定：route 枚举 + 四类 cls（CPU，零模型）
  L1      PaddleOCR 真跑（CPU）
  L2-a    HunyuanOCR 符号权威（GPU，串行租约）
  L2-b    Qwen2.5-VL 整图对照（GPU，串行租约）
  L3      TeleOCR 分区结构（GPU，一次会话多分区）
  L4      仲裁：**本仓无实现**，只记录"未实现"，不伪造结果

每层记录三段耗时（这是本次的核心数据，不是副产品）：
  elapsed_load     起服务 → /health ok（模型进显存）
  elapsed_ocr      发请求 → 拿到完整响应（显存执行任务）
  elapsed_release  terminate → 显存回落到基线（彻底释放）

跑法：
  python scripts/bench_layers_batch2.py --dir ".../需求客户图纸" --out out/layers_batch2
产物：
  out/layers_batch2/records.jsonl   一条一行，边跑边写（中途崩了也有证据）
  out/layers_batch2/summary.json    分层汇总
"""
import argparse
import glob
import json
import os
import sys
import time
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

DEFAULT_DIR = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
DEFAULT_OUT = os.path.join(ROOT, "out", "layers_batch2")

import decode_lock  # noqa: E402
import vlm_parse  # noqa: E402

ENGINES = [("L2-a", "hunyuan_l2"), ("L2-b", "qwen_l2b")]


def _files(root):
    """收集样本：按 件（一级子目录）分组，同扩展名大小写不敏感。"""
    def pick(exts):
        hit = {}
        for e in exts:
            for p in glob.glob(os.path.join(root, "**", "*" + e), recursive=True):
                hit[os.path.normcase(os.path.abspath(p))] = p
        return sorted(hit.values())

    pdfs = pick([".pdf"])
    dwgs = pick([".dwg"])
    steps = pick([".stp", ".step"])
    return pdfs, dwgs, steps


def _rel(p, root):
    return os.path.relpath(p, root).replace("\\", "/")


def rec(out_fp, **kw):
    kw.setdefault("ts", time.strftime("%H:%M:%S"))
    out_fp.write(json.dumps(kw, ensure_ascii=False) + "\n")
    out_fp.flush()
    return kw


def bench_intake(path, root, out_fp):
    """M1b/L0：同一入口（l0_router.route 内部即 l0_textlayer 判据）。

    M1b 与 L0 在代码里是**一次调用**，硬拆成两个数就是编数。
    所以记一条 "M1b/L0"，把 route + cls 都留下。
    """
    import l0_router
    t0 = time.time()
    r = l0_router.route(path)
    dt = round(time.time() - t0, 3)
    return rec(out_fp, layer="M1b/L0", file=_rel(path, root),
               route=r.get("route"), cls=(r.get("meta") or {}).get("cls"),
               why=(r.get("meta") or {}).get("why") or r.get("detail"),
               elapsed_s=dt)


def bench_l1(png, label, out_fp):
    import ocr_l1
    t0 = time.time()
    toks = ocr_l1.run(png)
    return rec(out_fp, layer="L1", file=label, tokens=len(toks),
               elapsed_s=round(time.time() - t0, 1),
               sample=[t.get("text") for t in toks[:3]])


def bench_gpu(engine_tag, engine, png, label, out_fp, prompt=None, escalate_to=None):
    import gpu_lease
    try:
        r = gpu_lease.run_lease(engine, png, prompt=prompt, escalate_to=escalate_to)
    except Exception as e:                                  # noqa: BLE001
        return rec(out_fp, layer=engine_tag, file=label, ok=False, error=repr(e))
    return rec(out_fp, layer=engine_tag, file=label, ok=True,
               chars=len(r["text"]), tokens_out=(r.get("usage") or {}).get("completion_tokens"),
               finish=r.get("finish_reason"),
               repetition_ratio=round(vlm_parse.repetition_ratio(r["text"]), 3),
               degenerate=vlm_parse.is_degenerate(r["text"]),
               elapsed_load=r.get("elapsed_load"), elapsed_ocr=r.get("elapsed_ocr"),
               elapsed_release=r.get("elapsed_release"),
               vram_baseline=r.get("vram_baseline"), vram_peak=r.get("vram_peak"),
               vram_after_release=r.get("vram_after_release"))


def bench_l3(png, label, out_fp, outdir):
    """L3：分区规划 + 一次会话批量跑；load/release 是一次性的，单列。"""
    import gpu_lease
    import l3_tasks
    try:
        plans = l3_tasks.plan(png, outdir)
        outs = l3_tasks.run(plans)      # 含长度升级重试（A26）
    except Exception as e:                                  # noqa: BLE001
        return rec(out_fp, layer="L3", file=label, ok=False, error=repr(e))
    o0 = outs[0] if outs else {}
    return rec(out_fp, layer="L3", file=label, ok=True,
               zones=len(outs),
               chars=sum(len(o["text"]) for o in outs),
               tokens_out=sum((o.get("usage") or {}).get("completion_tokens") or 0 for o in outs),
               finish=",".join(o.get("finish_reason") or "-" for o in outs),
               abstain_zones=sum(1 for o in outs if o.get("abstain")),
               min_repetition=round(min([o.get("repetition_ratio", 1.0) for o in outs] or [1.0]), 3),
               zone_elapsed=[o.get("elapsed_ocr") for o in outs],
               elapsed_load=o0.get("elapsed_load"), elapsed_ocr=o0.get("elapsed_ocr"),
               elapsed_release=o0.get("elapsed_release"),
               vram_baseline=o0.get("vram_baseline"), vram_peak=o0.get("vram_peak"),
               vram_after_release=o0.get("vram_after_release"))


def bench_dwg(path, root, out_fp, outdir):
    """DWG：accoreconsole 转 DXF 的耗时 + 转出来的实体数（L0 通道现实成本）。"""
    import dxf_channel
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import dwg2dxf
    out_dxf = os.path.abspath(os.path.join(outdir, os.path.splitext(os.path.basename(path))[0] + ".dxf"))
    t0 = time.time()
    try:
        ok = dwg2dxf.convert_one(dwg2dxf.ACC, path, out_dxf)
    except Exception as e:                                  # noqa: BLE001
        return rec(out_fp, layer="DWG→DXF", file=_rel(path, root), ok=False, error=repr(e))
    convert_s = round(time.time() - t0, 1)
    n = n_ent = None
    if ok and os.path.exists(out_dxf):
        d = dxf_channel.read(out_dxf)          # 返回 dict，不是 list（len(dict) 曾把 7 个键当 7 个 token）
        n, n_ent = len(d.get("tokens") or []), d.get("n_entities")
    return rec(out_fp, layer="DWG→DXF", file=_rel(path, root), ok=bool(ok),
               convert_s=convert_s, dxf_tokens=n, dxf_entities=n_ent)


def bench_step(path, root, out_fp):
    """STEP：cadquery 读实体数（几何通道，不是图纸识别）。"""
    t0 = time.time()
    try:
        import cadquery as cq
        s = cq.importers.importStep(path)
        n = len(s.solids().vals())
    except Exception as e:                                  # noqa: BLE001
        return rec(out_fp, layer="STEP", file=_rel(path, root), ok=False, error=repr(e))
    return rec(out_fp, layer="STEP", file=_rel(path, root), ok=True,
               solids=n, elapsed_s=round(time.time() - t0, 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--layers", default="M1b/L0,L1,L2-a,L2-b,L3,DWG→DXF,STEP")
    ap.add_argument("--max-pages", type=int, default=0, help="每份 PDF 最多跑几页，0=全部")
    ap.add_argument("--only", default="", help="只跑文件名包含该子串的样本")
    a = ap.parse_args()

    want = set(x.strip() for x in a.layers.split(",") if x.strip())
    os.makedirs(a.out, exist_ok=True)
    jfp = open(os.path.join(a.out, "records.jsonl"), "w", encoding="utf-8")

    pdfs, dwgs, steps = _files(a.dir)
    if a.only:
        key = a.only.lower()
        pdfs = [p for p in pdfs if key in p.lower()]
        dwgs = [p for p in dwgs if key in p.lower()]
        steps = [p for p in steps if key in p.lower()]
    print("样本：PDF %d / DWG %d / STEP %d" % (len(pdfs), len(dwgs), len(steps)), flush=True)

    import pdf_channel

    # ---- 入口判定（全部文件，纯 CPU，很便宜）----
    if "M1b/L0" in want:
        for p in pdfs + dwgs + steps:
            try:
                r = bench_intake(p, a.dir, jfp)
                print("[M1b/L0] %-52s %-14s %s %.2fs"
                      % (r["file"][:52], r["route"], r.get("cls") or "-", r["elapsed_s"]), flush=True)
            except Exception:                               # noqa: BLE001
                rec(jfp, layer="M1b/L0", file=_rel(p, a.dir), ok=False,
                    error=traceback.format_exc(limit=2))

    # ---- 几何 / 矢量通道 ----
    if "DWG→DXF" in want:
        for p in dwgs:
            try:
                r = bench_dwg(p, a.dir, jfp, a.out)
                print("[DWG] %-52s %s %ss dxf_tokens=%s"
                      % (r["file"][:52], r.get("ok"), r.get("convert_s"), r.get("dxf_tokens")), flush=True)
            except Exception:                               # noqa: BLE001
                rec(jfp, layer="DWG→DXF", file=_rel(p, a.dir), ok=False,
                    error=traceback.format_exc(limit=2))

    if "STEP" in want:
        for p in steps:
            try:
                r = bench_step(p, a.dir, jfp)
                print("[STEP] %-52s %s solids=%s %ss"
                      % (r["file"][:52], r.get("ok"), r.get("solids"), r.get("elapsed_s")), flush=True)
            except Exception:                               # noqa: BLE001
                rec(jfp, layer="STEP", file=_rel(p, a.dir), ok=False,
                    error=traceback.format_exc(limit=2))

    # ---- PDF 逐页：L1 / L2-a / L2-b / L3 ----
    for pdf in pdfs:
        stem = os.path.splitext(os.path.basename(pdf))[0]
        page_dir = os.path.join(a.out, "pages", stem)
        try:
            pages = pdf_channel.render_pages(pdf, dpi=300, outdir=page_dir)
        except Exception:                                   # noqa: BLE001
            rec(jfp, layer="渲染", file=_rel(pdf, a.dir), ok=False,
                error=traceback.format_exc(limit=2))
            continue
        if a.max_pages:
            pages = pages[:a.max_pages]
        for pg in pages:
            label = "%s#p%d" % (_rel(pdf, a.dir), pg["page"])
            if "L1" in want:
                try:
                    r = bench_l1(pg["png"], label, jfp)
                    print("[L1]   %-52s %d tokens %.1fs"
                          % (label[:52], r["tokens"], r["elapsed_s"]), flush=True)
                except Exception:                           # noqa: BLE001
                    rec(jfp, layer="L1", file=label, ok=False, error=traceback.format_exc(limit=2))
            for tag, eng in ENGINES:
                if tag not in want:
                    continue
                r = bench_gpu(tag, eng, pg["png"], label, jfp,
                              escalate_to=decode_lock.escalate_to(eng))
                print("[%s] %-52s %s load=%ss run=%ss rel=%ss peak=%s"
                      % (tag, label[:52], r.get("finish"), r.get("elapsed_load"),
                         r.get("elapsed_ocr"), r.get("elapsed_release"), r.get("vram_peak")), flush=True)
            if "L3" in want:
                r = bench_l3(pg["png"], label, jfp, os.path.join(a.out, "zones", stem + "_p%d" % pg["page"]))
                print("[L3]   %-52s zones=%s finish=%s load=%ss run=%ss rel=%ss peak=%s"
                      % (label[:52], r.get("zones"), r.get("finish"), r.get("elapsed_load"),
                         r.get("elapsed_ocr"), r.get("elapsed_release"), r.get("vram_peak")), flush=True)

    jfp.close()
    print("DONE → %s" % os.path.join(a.out, "records.jsonl"), flush=True)


if __name__ == "__main__":
    main()
