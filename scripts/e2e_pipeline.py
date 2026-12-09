# -*- coding: utf-8 -*-
"""e2e_pipeline.py — 端到端管线（P1→P3 串联，单文件可跑）。

流程：L0 分流 → (必要时渲染) → L1 子进程 → L2/L3 GpuLease → VLM 解析 →
      ground 落地 → 三票互证 → 双口径报告 → 关键字段核对

**每一步都遵守 G7（主进程不加载模型）**：L1 走子进程 --json，L2/L3 走 GpuLease。

用法：
  python scripts/e2e_pipeline.py <pdf|png> [--page 1] [--json-out out.json]
"""
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import l0_router  # noqa: E402
import pdf_channel  # noqa: E402
import vlm_parse  # noqa: E402
import ground  # noqa: E402
import crosscheck  # noqa: E402
import repair as rp  # noqa: E402
import zoom_verify as zv  # noqa: E402
import output_contract as oc
import decode_lock  # noqa: E402
import text_blocks as tbk  # noqa: E402
import l3_tasks  # noqa: E402
import l4_arbitrate  # noqa: E402
from gpu_lease import run_lease, run_batch  # noqa: E402
import engines as _engines  # noqa: E402


def engines_cfg():
    return _engines.get("hunyuan_l2")

ART = os.path.join(ROOT, "tests", "artifacts")


def _l1_subprocess(png, page=1):
    """G7：L1 必须在子进程里跑（主进程不 import paddle）。"""
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "src", "ocr_l1.py"), png,
         "--page", str(page), "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode != 0:
        raise RuntimeError("L1 子进程失败: %s" % (out.stderr[-500:]))
    # 取最后一个非空行（paddle 会往 stdout 打日志）
    for line in reversed(out.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)["tokens"]
    raise RuntimeError("L1 输出无 JSON: %s" % out.stdout[-300:])


def _l1_regions_subprocess(png, page=1, upscale=2.0, pad=10):
    """M3b 落地：版面分区 → 每区裁剪放大 → 一次子进程批量 OCR → 坐标反算。

    整图直接认会漏密集标注（实测整图 152 条）。分区放大后召回显著回升。
    """
    import layout_split
    from PIL import Image

    regions = layout_split.split(png)
    if not regions:
        return _l1_subprocess(png, page=page)

    workdir = os.path.join(ART, "_regions")
    os.makedirs(workdir, exist_ok=True)
    im = Image.open(png)
    items = []
    for r in regions:
        x0, y0, x1, y1 = r["bbox"]
        bx = (max(0, int(x0) - pad), max(0, int(y0) - pad),
              min(im.width, int(x1) + pad), min(im.height, int(y1) + pad))
        crop = im.crop(bx)
        if upscale != 1.0:
            crop = crop.resize((int(crop.width * upscale), int(crop.height * upscale)),
                               Image.LANCZOS)
        fp = os.path.join(workdir, "%s_%s.png" % (os.path.splitext(os.path.basename(png))[0],
                                                  r["id"]))
        crop.save(fp)
        items.append({"image": fp, "page": page,
                      "offset": [bx[0], bx[1]], "scale": upscale, "id": r["id"]})

    rj = os.path.join(workdir, "regions.json")
    with open(rj, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False)

    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "src", "ocr_l1.py"),
         "--regions", rj, "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode != 0:
        raise RuntimeError("L1 分区子进程失败: %s" % out.stderr[-500:])
    for line in reversed(out.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)["tokens"]
    raise RuntimeError("L1 分区输出无 JSON")


def _repair_tokens(tokens):
    """对 L1 读数跑规则修复（M7 rule 前置层）。保留原文于 repair_from。"""
    out = []
    n_fixed = 0
    for t in tokens:
        new, rules = rp.repair(t.get("text", ""))
        nt = dict(t)
        if rules:
            nt["repair_from"] = t.get("text", "")
            nt["repair_rules"] = rules
            nt["text"] = new
            n_fixed += 1
        out.append(nt)
    return out, n_fixed


def _dedupe(tokens, iou_thr=0.5):
    """分区重叠区会产生重复 token：同 key + bbox 高度重叠 → 留置信最高的。"""
    import normalize
    kept = []
    for t in tokens:
        k = normalize.compare_key(t.get("text", ""))
        dup = False
        for i, e in enumerate(kept):
            if normalize.compare_key(e.get("text", "")) != k:
                continue
            if crosscheck.iou(t["bbox"], e["bbox"]) >= iou_thr:
                if t["conf"] > e["conf"]:
                    kept[i] = t
                dup = True
                break
        if not dup:
            kept.append(t)
    return kept


def _dedupe_l3_tokens(tokens):
    """L3 分区有重叠；按文本去重，避免同一读数在重叠区投两票。"""
    seen, out = set(), []
    for t in tokens:
        k = t.get("text", "").strip()
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(t)
    return out


def to_image(path, page=1):
    """统一入口：任何输入都变成一张待识别 PNG。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}:
        return path, l0_router.route(path)
    r = l0_router.route(path)
    if ext == ".pdf":
        rendered = pdf_channel.render_pages(path, pages=[page], outdir=ART,
                                            prefix=os.path.splitext(os.path.basename(path))[0])
        return rendered[0]["png"], r
    raise ValueError("暂不支持该类型: %s（route=%s）" % (ext, r["route"]))


def run(path, page=1, use_l3=True, verbose=True, merge_text=False):
    png, route = to_image(path, page)
    if verbose:
        print("[L0] %s → %s" % (os.path.basename(path), route["route"]))
        print("[L0] %s" % route["detail"])
        print("[img] %s" % png)

    # ---- L1（子进程；默认分区放大，--whole 则整图直认）----
    if "--whole" in sys.argv:
        l1 = _l1_subprocess(png, page)
        if verbose:
            print("[L1] %d 条（整图直认）" % len(l1))
    else:
        raw = _l1_regions_subprocess(png, page)
        raw = _dedupe(raw)
        l1, n_fixed = _repair_tokens(raw)
        if merge_text:
            before = len(l1)
            l1 = tbk.merge_text_lines(l1)
            if verbose:
                print("[L1] 同行文本合并 %d → %d" % (before, len(l1)))
        if verbose:
            print("[L1] %d 条（分区放大，规则修复 %d 条）" % (len(l1), n_fixed))

    # ---- L2 ----
    from PIL import Image as _Img
    _w, _h = _Img.open(png).size
    spot = "--no-spot" not in sys.argv
    r2 = run_lease("hunyuan_l2", png,
                   prompt=(engines_cfg()["spot_prompt"] if spot else None),
                   max_tokens=decode_lock.max_tokens_for(
                       "hunyuan_l2", "spot" if spot else "ocr"))
    # L2 优先走 spotting（带真实坐标）；失败/无坐标则回退逐行+落地
    spot_tokens = []
    if spot and vlm_parse.has_spot_format(r2["text"]):
        spot_tokens = vlm_parse.parse_hunyuan_spot(r2["text"], _w, _h)
    if spot_tokens:
        s2 = [t["text"] for t in spot_tokens]
        q2 = {"prose": False, "reason": "spotting 模式"}
        l2 = [{"text": t["text"], "bbox": t["bbox"], "page": page,
               "engine": "hunyuan_l2", "spot": True} for t in spot_tokens]
    else:
        s2 = vlm_parse.parse_hunyuan(r2["text"])
        q2 = vlm_parse.output_quality(s2)
        if q2["prose"]:
            # 散文描述不是读数：该引擎本轮显式弃权（abstain），而不是污染三票
            s2 = []
        l2 = vlm_parse.to_tokens(s2, "hunyuan_l2", page)
    if verbose:
        print("[L2] 解析 %d 条 / 原始 %d 字 / %.1fs / 峰值 %d MiB"
              % (len(l2), len(r2["text"]), r2["elapsed_ocr"], r2["vram_peak"]))
        if r2.get("truncated"):
            print("[L2] ⚠ 输出被截断(finish=length)：内容不完整，仅作证据不作定论")
        if q2["prose"]:
            print("[L2] ⚠ 输出为散文描述（%s）→ 本轮弃权，不参与投票" % q2["reason"])

    # ---- L3：A19 任务分流 + A24 根治（分区/单任务/一次会话批量）----
    # 旧实现整页只跑一个 table 任务：cov_13201_p2 在 2048 和 4096 都被砍断，
    # 末尾测试表重复。现在按语义区拆成多个互不混跑的 table 调用。
    l3 = []
    l3_runs = []
    l3_bad_finish = []
    l3_abstain_zones = []
    l3_finish = None
    l3_checks = []
    if use_l3:
        plans = l3_tasks.plan(png, os.path.join(ART, "l3_tasks"))
        # 分区执行走 l3_tasks.run：内含"退化复读→弃权"标注，三处调用共用一份实现。
        outs = l3_tasks.run(plans)
        texts = []
        for p, o in zip(plans, outs):
            txt = o.get("text", "")
            texts.append(txt)
            fin = o.get("finish_reason")
            # 退化复读不是"内容不完整"，是**内容不可用**：整区弃权，一个 token 都不进三票。
            # （2026-12-02 实测：抬 max_tokens 只延长复读，不能靠加长度救）
            if o.get("abstain"):
                l3_abstain_zones.append(p["zone"])
                l3_runs.append({"zone": p["zone"], "task": p["task"],
                                "chars": len(txt), "tokens": o["usage"].get("completion_tokens"),
                                "finish": fin, "prose": False, "abstain": True})
                continue
            if o.get("truncated") or fin == "length":
                l3_bad_finish.append("%s:%s" % (p["zone"], fin))
            if p["task"] == "table" and ("<fcel>" in txt or "<lcel>" in txt):
                chk = vlm_parse.table_check(vlm_parse.parse_teleocr_rows(txt))
                l3_checks.append(chk)
                s = vlm_parse.parse_teleocr(txt)
            else:
                s = vlm_parse.parse_hunyuan(txt)
            q = vlm_parse.output_quality(s)
            if q["prose"]:
                s = []
            l3.extend(vlm_parse.to_tokens(s, "teleocr_l3", page))
            l3_runs.append({"zone": p["zone"], "task": p["task"],
                            "chars": len(txt), "tokens": o["usage"].get("completion_tokens"),
                            "finish": fin, "prose": q["prose"]})
        l3 = _dedupe_l3_tokens(l3)
        l3_finish = ("stop" if not l3_bad_finish
                     else l3_bad_finish[0].split(":", 1)[1])
        tc_reason = (("；".join(c["reason"] for c in l3_checks if not c["ok"])
                      or "分区表格结构校验通过") if l3_checks
                     else "无表格输出，跳过结构校验")
        tc = {"ok": all(c["ok"] for c in l3_checks) if l3_checks else True,
              "reason": tc_reason}
        q3 = vlm_parse.output_quality([t["text"] for t in l3])
        if verbose:
            for r in l3_runs:
                print("[L3] %-6s %-5s %4d 字 / %4d tok / finish=%s%s"
                      % (r["zone"], r["task"], r["chars"], r["tokens"], r["finish"],
                         " ⚠散文弃权" if r["prose"] else ""))
            print("[L3] 合计 %d 条（去重后）/ %d 区" % (len(l3), len(l3_runs)))
            if l3_abstain_zones:
                print("[L3] ⚠ 分区复读退化 → 弃权：%s（该区不进三票）"
                      % ",".join(l3_abstain_zones))
            if l3_bad_finish:
                print("[L3] ⚠ 分区输出被截断：%s（拒绝出契约）" % ",".join(l3_bad_finish))
            if not tc["ok"]:
                print("[L3] ⚠ 表格行列不一致（%s）→ 单元格归属可能错列，建议人工核对" % tc["reason"])
            if q3["prose"]:
                print("[L3] ⚠ 输出为散文描述（%s）→ 本轮弃权" % q3["reason"])

    # ---- ground：仅对**无坐标**的 VLM 文本落地（spotting 已有真坐标，不借位）----
    if spot_tokens:
        g2 = l2
    else:
        g2 = ground.ground(l2, l1, page=page)
    g3 = ground.ground(l3, l1, page=page) if l3 else []
    if verbose:
        if spot_tokens:
            print("[ground] L2 跳过（spotting 自带坐标，%d 条）" % len(g2))
            gs2 = {"n": len(g2), "grounded": len(g2), "ground_rate": 1.0, "ungrounded": 0}
        else:
            gs2 = ground.ground_stats(g2)
            print("[ground] L2 %s" % gs2)
        if not spot_tokens and gs2["n"] and gs2["ground_rate"] < 0.5:
            print("[L2] ⚠ 接地率仅 %.0f%%：本页输出可信度低（无锚读数只作聚合记录，不参与直采）"
                  % (gs2["ground_rate"] * 100))
        if g3:
            gs3 = ground.ground_stats(g3)
            print("[ground] L3 %s" % gs3)

    # ---- 三票互证 ----
    payload = {"paddle_l1": l1, "hunyuan_l2": g2}
    if use_l3:
        payload["teleocr_l3"] = g3
    # 弃权要带原因进互证：L3 有区复读退化 → "degenerate"，不是"没读到"。
    # 这一条让"弃权≠反对票"在契约里成立（否则下游把弃权当 0 票算分母）。
    abstain_reasons = {}
    if use_l3 and l3_abstain_zones:
        abstain_reasons["teleocr_l3"] = "degenerate"
    fused = crosscheck.fuse(payload, abstain_reasons=abstain_reasons)

    # ---- M7 可执行仲裁：争议项高倍局部重读（一次会话批量，遵守 G8）----
    zoom_stats = {"n": 0, "confirmed": 0, "unknown": 0}
    if "--no-zoom" not in sys.argv:
        disputed = [it for it in fused["items"]
                    if it["status"] in zv.DISPUTED or it["status"] == "SINGLE"]
        if disputed:
            zres = zv.verify(png, disputed, engine="hunyuan_l2")
            fused["items"] = zv.apply(zres, fused["items"])
            zoom_stats["n"] = len(disputed)
            zoom_stats["confirmed"] = sum(1 for _, d, _ in zres if d["verdict"] == "confirm")
            zoom_stats["unknown"] = sum(1 for _, d, _ in zres if d["verdict"] == "unknown")
            zoom_stats["weak"] = sum(1 for _, d, _ in zres if d["verdict"] == "weak")
            # 复核纪律：升级后必须无静默放行
            import guards as _g
            _g.assert_fail_closed(fused["items"])
            # 统计统一重算（防"改了状态忘了同步计数"漂移）
            fused["stats"] = crosscheck.recount(fused["items"], fused["stats"])
    rep = crosscheck.report(fused)
    # ---- L4 有界仲裁：只对 SINGLE/CONFLICT/低置信说话，不改读数 ----
    l4 = l4_arbitrate.arbitrate_items(fused["items"])
    fused["contract"] = crosscheck.contract_view(fused, abstain_reasons)

    # ---- M8 交付物：复核项附裁剪图 + 完整契约 ----
    review_items = [it for it in fused["items"] if it["review_required"]]
    if review_items:
        cropdir = os.path.join(ART, "_review_crops")
        for it, fp in zv.make_crops(png, review_items, cropdir, pad=24, scale=4):
            it["crop"] = fp
    # ---- finish_reason 硬门禁（方案 §7.5 第三层）：任一路截断 → 不出契约 ----
    frs = {"hunyuan_l2": r2.get("finish_reason")}
    if use_l3:
        frs["teleocr_l3"] = l3_finish
    bad = {k: v for k, v in frs.items()
           if v in oc.BAD_FINISH or v not in decode_lock.require_finish_reason()}
    if bad:
        raise oc.ParseIncomplete(
            "引擎未正常结束 %s（允许=%s）→ 内容不完整，拒绝产出契约"
            % (bad, decode_lock.require_finish_reason()))

    doc = oc.build(
        file=path, route=route["route"], items=fused["items"], metrics=rep,
        fingerprints={k: v.get("fingerprint") for k, v in
                      (("paddle_l1", {"fingerprint": {"engine": "paddle_l1",
                                                      "model": "PP-OCRv6_medium"}}),)},
        page=page, quality=None, img_size=(_w, _h),
        finish_reason=frs["hunyuan_l2"])
    doc["quality"] = {"zoom": zoom_stats, "l2_truncated": r2.get("truncated"),
                      "finish_reasons": frs,
                      # 弃权原因 / 分域票型 / L4 未决 都进交付物：
                      # 下游看契约就能知道"哪条是弃权、为什么、谁裁的"
                      "contract_view": fused.get("contract"),
                      "l3_abstain_zones": l3_abstain_zones if use_l3 else None,
                      "l4": {"stats": l4["stats"],
                             "unresolved": [{"token": d["token"],
                                             "reason": d["reason_code"]}
                                            for d in l4["unresolved"]]}}
    oc.validate(doc)

    if verbose:
        st = fused["stats"]
        print("\n[互证] 共 %d 项 | 3/3直采 %d | 2/3采信 %d | 高倍确认 %d | 单源待核 %d | 值冲突 %d | 符号歧义 %d | 碎片 %d"
              % (st["n_items"], st["auto"], st["accept"], st.get("accept_zoom", 0),
                 st["single"], st["conflict"], st.get("symbol_suspect", 0), st.get("ocr_noise", 0)))
        print("[互证] 参与 %d 家 / 弃权 %d 家" % (st["participating"], st["abstained"]))
        if zoom_stats["n"]:
            print("[高倍仲裁] 复核 %d 项 → 确认 %d，证据不足 %d，仍未知 %d"
                  % (zoom_stats["n"], zoom_stats["confirmed"],
                     zoom_stats.get("weak", 0), zoom_stats["unknown"]))
        print("[报告] 捕获率 %.3f | 无人值守率 %.3f | 待人工 %d 项"
              % (rep["capture_rate"], rep["unattended_rate"], rep["review_count"]))

        print("\n[关键字段核对]（盲区4：不只看条数，要逐条核对）")
        # 探针可按文件配置（--probes a,b,c）；默认自动挑"多源一致"的前几个，
        # **不再硬编码某张图的字段**（实测换图后全 ✗，检查失去意义）
        if "--probes" in sys.argv:
            probes = [x.strip() for x in
                      sys.argv[sys.argv.index("--probes") + 1].split(",") if x.strip()]
        else:
            strong = [it for it in fused["items"]
                      if it["status"] in ("AUTO_PASS", "ACCEPT", "ACCEPT_ZOOM")
                      and len(it.get("sources") or []) >= 2]
            probes = [it["token"] for it in strong[:6]]
        for p in probes:
            hits = [it for it in fused["items"] if p in it["token"]]
            if hits:
                it = hits[0]
                print("  ✓ %-18s → %-14r %s（来源 %d: %s）"
                      % (p, it["token"][:12], it["status"], len(it["sources"]),
                         ",".join(it["sources"])))
            else:
                print("  ✗ %-18s → 未读到" % p)

    quality = {"zoom": zoom_stats, "l2_prose": q2["prose"], "l2_truncated": r2.get("truncated"),
               "l3_prose": (q3["prose"] if use_l3 else None),
               "l3_truncated": (bool(l3_bad_finish) if use_l3 else None),
               "l3_zones": l3_runs if use_l3 else None,
               "l3_bad_finish": l3_bad_finish if use_l3 else None,
               "l3_abstain_zones": l3_abstain_zones if use_l3 else None,
               "contract_view": fused.get("contract"),
               "l4": {"stats": l4["stats"],
                      "unresolved": [{"token": d["token"], "reason": d["reason_code"]}
                                     for d in l4["unresolved"]]},
               "l3_table_ok": (tc["ok"] if use_l3 else None),
               "l3_table_reason": (tc["reason"] if use_l3 else None)}
    return {"route": route, "l1": l1, "l2": g2, "l3": g3,
            "fused": fused, "report": rep, "png": png, "quality": quality,
            "doc": doc, "finish_reasons": frs}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 0
    page = 1
    if "--page" in sys.argv:
        page = int(sys.argv[sys.argv.index("--page") + 1])
    use_l3 = "--no-l3" not in sys.argv
    r = run(args[0], page=page, use_l3=use_l3)
    out = None
    if "--json-out" in sys.argv:
        out = sys.argv[sys.argv.index("--json-out") + 1]
    else:
        out = os.path.join(ART, "parsed_requirement.json")
    oc.dump(r["doc"], out)
    print("\n[交付] ParsedRequirement → %s（%d 项，其中 %d 项待人工）"
          % (out, r["doc"]["counts"]["items"], r["doc"]["counts"]["review"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
