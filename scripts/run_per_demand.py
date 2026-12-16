# -*- coding: utf-8 -*-
"""run_per_demand.py — 按「需求」逐个执行五通道·七层链路，产物落各需求目录的解析子目录。

治理口径（2026-12-07 用户指令）
--------------------------------
- 治理单元 = 每个需求（客户目录），不是全量一个 out 根。
- 每个需求目录下新增 `解析/` 子目录，只增不改原始图纸。
- 用最新逻辑：PDF 走 chain.py（M1b→L0→读数→互证→L4→契约，按 route 分派）；
  DWG 走 L0 矢量直读（dwg2dxf→dxf_channel.read）；STEP/NL 通道未建，只登记不伪造。

目录结构
--------
  <需求目录>/解析/
    需求汇总.json
    <图号 stem>/contract.json + summary.json + pages/ + l3/     # PDF（多页 merge 成一件一份）
    <dwg stem>/dwg_l0.json                                       # DWG L0 直读

用法
----
  python scripts/run_per_demand.py --dry-run
  python scripts/run_per_demand.py --only "5 H67A"
  python scripts/run_per_demand.py                    # 全部 9 个需求
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEMAND_ROOT = "D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
CHAIN = os.path.join(ROOT, "scripts", "chain.py")
DXF_ROOT = os.path.join(ROOT, "tests", "validate", "dxf")
OUTDIR_NAME = "解析"

# 需求目录名 -> 校验集组号（dwg2dxf.py 已按此约定转换，convert_report 可核）
GROUP_OF = {
    "10 L97": "10", "2 M50": "02", "3 G68": "03", "4 Blanc": "04",
    "5 H67A": "05", "6 H66A二排": "06", "7 H66A三排": "07",
    "8 557": "08", "9 761外管": "09",
}


def py():
    return sys.executable


def log(msg):
    print("[%s] %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def page_count(pdf):
    try:
        import pymupdf
        with pymupdf.open(pdf) as d:
            return len(d)
    except Exception:
        return None


def dwg_dxf_path(demand, stem):
    """定位 DWG 对应的 DXF。返回 (dxf_path, 来源说明)。

    查找顺序（2026-12-14 调整，用户要求「链路逻辑维护好」）：
      ① 需求目录内的 `解析/<stem>/*.dxf` —— 本需求自己的转换产物，最可靠
      ② `解析/<stem>/` 下的同名 dxf
      ③ `tests/validate/dxf/g<N>/demand/01.dxf` —— 历史转换产物（8 557 走这条）

    改这里的原因：旧实现**只**看 ③，即按需求组号去测试校验集里取一张固定的
    `01.dxf`。这意味着交付链路依赖 `tests/` 目录，且换了图也对不上。
    ① 优先可以避免这层耦合；③ 保留只为兼容已转好的历史产物，并如实标注来源。
    """
    p1 = os.path.join(DEMAND_ROOT, demand, OUTDIR_NAME, stem, stem + ".dxf")
    if os.path.exists(p1):
        return p1, "需求目录内转换产物：(%s)" % stem + ".dxf"
    d0 = os.path.join(DEMAND_ROOT, demand, OUTDIR_NAME, stem)
    if os.path.isdir(d0):
        for f in sorted(os.listdir(d0)):
            if f.lower().endswith(".dxf"):
                return os.path.join(d0, f), "需求目录内转换产物：%s" % f
    g = GROUP_OF.get(demand)
    if g:
        p = os.path.join(DXF_ROOT, "g%s" % g, "demand", "01.dxf")
        if os.path.exists(p):
            return p, "tests/validate/dxf/g%s/demand/01.dxf（dwg2dxf 已转换，历史产物）" % g
    return None, "无现成 DXF，需 dwg2dxf 现场转换"


def run_pdf(pdf, out_dir):
    n = page_count(pdf)
    cmd = [py(), CHAIN, pdf, "--out", out_dir]
    if n and n > 1:
        cmd.append("--all-pages")
    else:
        cmd += ["--page", "1"]
    log("    PDF %d页 -> %s" % (n or 0, os.path.basename(pdf)))
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = [l for l in (r.stdout or "").splitlines() if l.strip()][-3:]
    ok = r.returncode == 0 and os.path.exists(os.path.join(out_dir, "contract.json"))
    return {
        "file": os.path.basename(pdf), "type": "pdf", "pages": n,
        "outdir": os.path.relpath(out_dir, DEMAND_ROOT).replace("\\", "/"),
        "status": "done" if ok else "failed", "returncode": r.returncode,
        "tail": tail, "stderr_tail": (r.stderr or "").splitlines()[-2:],
    }


def run_dwg(demand, dwg, out_dir):
    stem = os.path.splitext(os.path.basename(dwg))[0]
    dxf, src = dwg_dxf_path(demand, stem)
    sys.path.insert(0, os.path.join(ROOT, "src"))
    if not dxf:
        return {"file": os.path.basename(dwg), "type": "dwg", "status": "needs_convert",
                "note": src, "outdir": os.path.relpath(out_dir, DEMAND_ROOT).replace("\\", "/")}
    import dxf_channel as DC
    import l0_router
    # 2026-12-16：路由只认唯一源 l0_router.route()（不在这里用 len(toks)==0 自判曲线）。
    # A013：实体够多但 0 文字 → L0_RENDER；其余走 L0_VECTOR 直读。
    r0 = l0_router.route(dxf)
    route = r0.get("route") or "L0_VECTOR"
    r = DC.read(dxf)
    toks = r.get("tokens", [])
    dims = DC.split_dims(toks)
    outlined = route == "L0_RENDER"
    if not outlined and not toks:
        # 路由判 VECTOR 但通道读不出 token（异常/空图）：保留旧行为，不产空契约；不改路由本身。
        outlined = True
    rec = {
        "file": os.path.basename(dwg), "type": "dwg", "status": "l0_direct_ok" if not outlined else "text_outlined",
        "source_dxf": src, "n_entities": r.get("n_entities"), "n_tokens": len(toks),
        # split_dims 返回 (尺寸类, 文字类) 元组 —— len(元组) 恒等于 2，
        # 写成 len(dims) 就是永远报 2（8 557 实测 342 条含数字却报 2）。
        "n_dim_like": len(dims[0]), "n_layers": len(r.get("layers") or {}),
        "errors": r.get("errors"), "stats": r.get("stats"),
        # 文案必须说真话：run_dwg 只做 dxf_channel.read()，并没有实现渲染 OCR。
        # A28 的"转渲染 OCR"是 **PDF 侧** L0_RENDER_ONLY 的职责；同一需求里
        # 同图号的 PDF 会走完整链路覆盖这张 DWG。旧文案"A28 渲染 OCR"误导成
        # "这里会自动补读"，实测目录只有 dwg_l0.json、无任何 OCR 产物。
        # 2026-12-14 再修一次措辞：旧文案说"文字已转曲线"是**推断**。实测
        # 5 H67A / 7 H66A三排 的 stats 里 TEXT/MTEXT/DIMENSION/TOLERANCE 全为 0
        # （只有 LINE/POLYLINE/CIRCLE/ARC），无法区分「本来是文字后被转曲线」
        # 与「本来就是几何图（展开图/投影）」。事实只说事实。
        "fallback": "无" if not outlined else (
            "L0 矢量无文本（实测 TEXT/MTEXT/DIMENSION 均为 0，只有几何实体；"
            "无法区分「文字被转成曲线」与「本来就是几何图」）；"
            "本通道不渲染 OCR，需同图号 PDF 走完整链路"),
        # 2026-12-14：把"读到了多少"和"为什么没进契约"分开说。
        # 8 557 实测 118 个 DIMENSION、100% 有位置锚、71% 带公差，
        # 但 bbox 是 DWG **模型空间坐标**（5142.6 量级），coord.py 只有 dpi/pt/归一化
        # 三种空间、没有模型空间转换 → 接不进契约。不说清楚就会被当成"这份没料"。
        "dim_entities": (r.get("stats") or {}).get("DIMENSION", 0),
        "contract_blocked_by": (
            None if (r.get("stats") or {}).get("DIMENSION", 0) == 0 else
            "DWG 模型空间坐标未映射到图纸坐标系（coord.py 无该空间），"
            "尺寸实体停在 dwg_l0.json，未进契约；需同图号 PDF 覆盖或补坐标转换"),
        "outdir": os.path.relpath(out_dir, DEMAND_ROOT).replace("\\", "/"),
        "sample_tokens": [t.get("text") for t in toks[:15]],
    }
    os.makedirs(out_dir, exist_ok=True)
    # ---- DWG 有文字 → 直接产出契约（2026-12-14 新增，用户定的规则）----
    # 用户原话：「如果客户给的是可精确解析的资料岂不更好」。
    # DWG 的 DIMENSION/TEXT 是 CAD 文件里的原生字符串（`%%c28%%p0.2` → `φ28±0.2`），
    # 不是 OCR 猜的，所以只要有 token 就该出契约，不该以「没有 PDF」为由停在 l0。
    contract_path = os.path.join(out_dir, "contract.json")
    if not outlined:
        try:
            sys.path.insert(0, os.path.join(ROOT, "src"))
            import dwg_contract as DWC
            doc_c, rep_c = DWC.build(
                dxf, contract_path, demand,
                extra_meta={"channel": "dwg", "dxf": src,
                            "dxf_from": "dwg2dxf 转换产物"})
            rec["status"] = "l0_contract_ok"
            rec["contract"] = "contract.json"
            rec["contract_items"] = len(doc_c.get("items") or [])
            rec["contract_review"] = len(doc_c.get("review_queue") or [])
            rec["contract_blocked_by"] = None
            rec["frame"] = rep_c.get("frame")
            log("    DWG 契约: %d items / %d 待人工" % (
                rec["contract_items"], rec["contract_review"]))
        except Exception as ex:
            # 失败要说清是什么失败，不许静默产出「看起来正常但没有契约」的结果
            rec["contract_error"] = "%s: %s" % (type(ex).__name__, ex)
            rec["contract_blocked_by"] = (
                "DWG 契约生成失败（%s）；dwg_l0.json 里 %s 个 token 仍在，"
                "需修 dwg_contract.build 或改用同图号 PDF" % (
                    type(ex).__name__, len(toks)))
            log("    DWG 契约失败: %s" % rec["contract_error"])
    payload = dict(rec)
    payload["generated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    payload["tokens"] = toks
    with open(os.path.join(out_dir, "dwg_l0.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return rec


def process_demand(demand_path, dry=False):
    demand = os.path.basename(demand_path.rstrip("/\\"))
    parse_dir = os.path.join(demand_path, OUTDIR_NAME)
    log("需求 [%s] -> %s" % (demand, parse_dir if dry else os.path.relpath(parse_dir, DEMAND_ROOT)))
    files = sorted(os.listdir(demand_path))
    pdfs = [f for f in files if f.lower().endswith(".pdf")]
    dwgs = [f for f in files if f.lower().endswith(".dwg")]
    stps = [f for f in files if f.lower().endswith((".stp", ".step"))]
    if dry:
        for f in pdfs:
            print("    [DRY] PDF -> %s/%s/" % (OUTDIR_NAME, os.path.splitext(f)[0]))
        for f in dwgs:
            print("    [DRY] DWG -> %s/%s/dwg_l0.json" % (OUTDIR_NAME, os.path.splitext(f)[0]))
        for f in stps:
            print("    [DRY] STP -> 登记未建通道（不解析）")
        return {"demand": demand, "pdf": len(pdfs), "dwg": len(dwgs), "stp": len(stps), "dry": True}

    os.makedirs(parse_dir, exist_ok=True)
    records = []
    for f in pdfs:
        stem = os.path.splitext(f)[0]
        rec = run_pdf(os.path.join(demand_path, f), os.path.join(parse_dir, stem))
        records.append(rec)
    for f in dwgs:
        stem = os.path.splitext(f)[0]
        rec = run_dwg(demand, os.path.join(demand_path, f), os.path.join(parse_dir, stem))
        records.append(rec)
    for f in stps:
        records.append({"file": f, "type": "step", "status": "channel_not_built",
                        "note": "STEP 通道未建（五通道之一，感知层当前无 STEP 解析能力）；只登记，不伪造结果"})
    summary = {
        "demand": demand,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "chain": "chain.py（五通道·七层主链路：M1b→L0→读数→互证→L4→契约，按 route 分派）@ 2026-12-07 最新逻辑",
        "outdir": OUTDIR_NAME,
        "counts": {
            "pdf": sum(1 for r in records if r["type"] == "pdf"),
            "pdf_done": sum(1 for r in records if r["type"] == "pdf" and r["status"] == "done"),
            "dwg_l0_ok": sum(1 for r in records if r["type"] == "dwg" and r["status"] == "l0_direct_ok"),
            "dwg_outlined": sum(1 for r in records if r["type"] == "dwg" and r["status"] == "text_outlined"),
            "step_not_built": sum(1 for r in records if r["type"] == "step"),
        },
        "records": records,
    }
    with open(os.path.join(parse_dir, "需求汇总.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
    log("  完成：PDF %d/%d, DWG 直读 %d 转曲线 %d, STEP 未建 %d" % (
        summary["counts"]["pdf_done"], summary["counts"]["pdf"],
        summary["counts"]["dwg_l0_ok"], summary["counts"]["dwg_outlined"],
        summary["counts"]["step_not_built"]))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=DEMAND_ROOT)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", default=None, help="只跑指定需求目录名，如 '5 H67A'")
    a = ap.parse_args()
    dirs = sorted([d for d in os.listdir(a.root) if os.path.isdir(os.path.join(a.root, d))])
    if a.only:
        dirs = [d for d in dirs if d == a.only]
        if not dirs:
            print("未找到需求：%s" % a.only)
            return 1
    results = []
    for d in dirs:
        results.append(process_demand(os.path.join(a.root, d), dry=a.dry_run))
    if not a.dry_run:
        with open(os.path.join(a.root, "_全需求汇总.json"), "w", encoding="utf-8") as f:
            json.dump({"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                       "demands": results}, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
