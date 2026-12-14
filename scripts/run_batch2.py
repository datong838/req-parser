# -*- coding: utf-8 -*-
"""run_batch2.py — 批次2 逐需求执行 + 逐层观测（耗时/显存/VLM 占用）。

为什么要单独一个批次器
----------------------
`perf_run.py` 只观测**单件单页组**（一个 PDF 的 --all-pages），且每次都覆盖它自己的文档。
批次要的是：**每个需求一份观测文档**，且 PDF/DWG/STP 三类输入各有各的口径。

输入三类，走三条路（都不改 chain 核心）：
  PDF  → perf_run（外部观测器，逐 `[L1]/[L2-a]/[L3]/[互证]/[L4]` 切段 + 0.4s 采显存）
  DWG  → L0 矢量直读（run_per_demand.run_dwg → dwg_l0.json），无 VLM，只有 CPU 耗时
  STP  → stp_measure（OCP 读 B-rep），毫秒级，产出几何量测供 L4 用

口径（与既有观测文档一致，不另立一套）
- 耗时用**日志自报**的 `self_sec`（引擎自己报的秒数），wall 只作参考
- 显存用总显存曲线 + GPU 串行租约归因（WDDM 不按 pid 报，见 12-02 教训）
- 空闲基线每次开跑前采样，delta 才有意义

用法：
  python scripts/run_batch2.py --dry-run
  python scripts/run_batch2.py --only "6 H66A二排"
  python scripts/run_batch2.py                     # 全量，串行
"""
import argparse
import datetime
import glob
import json
import os
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

DEMAND_ROOT = "D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
PARSE_DIR = "解析"
BATCH_DOC = os.path.join(ROOT, "docs", "02-执行", "批次2_逐需求观测_2026-12-07.md")


def log(msg):
    print(msg, flush=True)


def _rel(p):
    return os.path.relpath(p, DEMAND_ROOT).replace("\\", "/")


def inventory(demand_path):
    files = sorted(os.listdir(demand_path))
    return {
        "pdf": [f for f in files if f.lower().endswith(".pdf")],
        "dwg": [f for f in files if f.lower().endswith(".dwg")],
        "stp": [f for f in files if f.lower().endswith((".stp", ".step"))],
    }


def run_pdf(demand, pdf_path, out_dir, doc_path):
    """单件 PDF → perf_run 全链路 + 逐层观测。返回 (ok, perf_dict, 秒)。"""
    t0 = time.time()
    cmd = [sys.executable, os.path.join(ROOT, "scripts", "perf_run.py"),
           "--pdf", pdf_path, "--name", "%s_%s" % (demand, os.path.splitext(os.path.basename(pdf_path))[0]),
           "--out", out_dir, "--all-pages", "--doc", doc_path]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    sec = round(time.time() - t0, 1)
    perf = None
    pf = os.path.join(out_dir, "perf.json")
    if os.path.exists(pf):
        try:
            perf = json.load(open(pf, encoding="utf-8"))
        except Exception:
            perf = None
    ok = (p.returncode == 0)
    if perf is not None and os.path.exists(os.path.join(out_dir, "contract.json")):
        # perf_run 的 items 取自 summary.fused（多页合并时该键不存在）→ 用契约计数兜底
        try:
            cd0 = json.load(open(os.path.join(out_dir, "contract.json"), encoding="utf-8"))
            c0 = cd0.get("counts") or {}
            if perf.get("items") is None:
                perf["items"] = c0.get("items")
            if perf.get("review") is None:
                perf["review"] = c0.get("review")
        except Exception:
            pass
    if ok:
        # ---- 契约后处理 0：连读串拆分 A±t x B±t → 两条尺寸（2026-12-12 轮次 33）----
        # 实测 7 条 dimension 条目 token 是「两处尺寸被读成一串」，全部 rev=False 已放行，
        # 而 parse_dimension 对整串只给 nominal=None/mode=none → 交付的是不可用值，
        # 真尺寸一条都没进 items（recall 缺口）。判据见 src/dim_split.py（两侧各自都要带公差）。
        # 必须放在这里：拿到的是最终契约（装配/修复之后），且能同步重建队列 + 重算 counts。
        try:
            import sys as _sys0
            _sys0.path.insert(0, os.path.join(ROOT, "src"))
            import dim_split as _ds
            _cj0 = os.path.join(out_dir, "contract.json")
            if os.path.exists(_cj0):
                with open(_cj0, encoding="utf-8") as _f0:
                    _doc0 = json.load(_f0)
                _nsplit = _ds.apply(_doc0, log=log)
                if _nsplit:
                    with open(_cj0, "w", encoding="utf-8") as _f0:
                        json.dump(_doc0, _f0, ensure_ascii=False, indent=1)
                    log("    ✓ 连读串拆分 %d 条 → items %d（标注 %d / aux %d）"
                        % (_nsplit, len(_doc0["items"]), len(_doc0["review_queue"]),
                           len(_doc0["aux_queue"])))
                    if perf is not None:
                        perf["items"] = len(_doc0["items"])
                        perf["review"] = sum(1 for x in _doc0["items"]
                                             if x.get("review_required"))
        except Exception as e:
            log("    (连读串拆分跳过：%s)" % e)
        # ---- 契约后处理：空白区判废（2026-12-11 轮次 19）----
        # 为什么放这里而不是 chain 里：实测 chain 里调用**不生效** ——
        # 目标条目（如 M50 的 `23`）在 reads_raw 里不存在，是装配/修复阶段才产生的，
        # 那个时点的 items 与最终契约不同。这里拿到的是最终契约，且能同步重建队列。
        try:
            import sys as _sys
            _sys.path.insert(0, os.path.join(ROOT, "src"))
            import blank_scan as _bs
            _cj = os.path.join(out_dir, "contract.json")
            if os.path.exists(_cj):
                _ns, _n = _bs.sweep_contract_full(_cj, pdf_path, page_no=1, log=log)
                _nr, _na = len(json.load(open(_cj, encoding="utf-8"))["review_queue"]), 0
                if _n:
                    log("    ✓ 空白区判废 %d 条（标注 %d / aux %d）" % (_n, _nr, _na))
                    if perf is not None:
                        perf["items"] = len(json.load(open(_cj, encoding="utf-8"))["items"])
                        perf["review"] = sum(
                            1 for x in json.load(open(_cj, encoding="utf-8"))["items"]
                            if x.get("review_required"))
        except Exception as e:
            log("    (空白区判废跳过：%s)" % e)
        # ---- 契约后处理 2：单源跨引擎重读确认（2026-12-11 轮次 21）----
        # 重读引擎固定 qwen_l2b（探针实测：hunyuan 在本任务上 17/17 失败 ——
        # 模板泄漏「图片中的文本内容是：」、`\phi`/`\triangle` LaTeX 转义、直接幻觉）。
        # 签名（含 kind/count）全等才加票升格，判据见 src/xengine_refill.py。
        # 成本实测：37 条候选 2 分钟（qwen 起服务快），相对 86 分钟的批次可忽略。
        try:
            import sys as _sys2
            _sys2.path.insert(0, os.path.join(ROOT, "src"))
            import xengine_refill as _xr
            OFFSET_REASONS = ("C009_OFFSET_AMBIGUOUS", "C004_CONTRADICT")
            _cj2 = os.path.join(out_dir, "contract.json")
            if os.path.exists(_cj2):
                with open(_cj2, encoding="utf-8") as _f2:
                    _doc2 = json.load(_f2)
                _xo, _xt = _xr.run_confirm(_doc2["items"], pdf_path, page_no=1, log=log)
                # C009 单侧/对称公差之争：第三票多数决（轮次 22）
                _no, _not = _xr.run_offset_majority(_doc2["items"], pdf_path, page_no=1, log=log,
                                              reasons=OFFSET_REASONS)
                # 两家「真等价」（V 前缀 / 容器序号）直接合并，零 GPU
                _ne = _xr.run_equiv_merge(_doc2["items"], log=log)
                # **尝试过就写回**：只在有裁决时写会让"试了但没成"的 reread_tried/offset_tried
                # 全部丢失（审计盲区，轮次 22 修）
                if _xt or _not or _ne:
                    import blank_scan as _bs2
                    _bs2.rebuild_queues(_doc2)
                    with open(_cj2, "w", encoding="utf-8") as _f2:
                        json.dump(_doc2, _f2, ensure_ascii=False, indent=1)
                    if _xo or _no:
                        log("    ✓ 跨引擎确认 %d / 多数决 %d / 等价合并 %d / 尝试 %d+%d（标注 %d）"
                            % (_xo, _no, _ne, _xt, _not, len(_doc2["review_queue"])))
        except Exception as e:
            log("    (跨引擎确认跳过：%s)" % e)
        # ---- 契约后处理收尾：补拆 + counts 与 items/队列对齐（2026-12-12 轮次 33）----
        # 两件事：
        #   ① 再拆一遍连读串 —— 实跑发现有的条目是后处理**后期**才成形的
        #      （H66A二排 bbox[2471,842] 的 `6.8±0.1*4.8±0.1` 走首位那遍时还不存在），
        #      首尾各跑一遍，幂等、成本可忽略。详见 src/dim_split.finalize 的注释。
        #   ② 重算 counts —— 上面的判废/重读/拆分都会改 items 或 review，而
        #      blank_scan 与 xengine_refill 只重建队列、不重算 counts
        #      （`output_contract.validate` 就是断言这个的）。
        try:
            import dim_split as _ds2
            _cj3 = os.path.join(out_dir, "contract.json")
            if os.path.exists(_cj3):
                with open(_cj3, encoding="utf-8") as _f3:
                    _doc3 = json.load(_f3)
                _nfix = _ds2.finalize(_doc3, log=log)
                if _nfix:
                    log("    ✓ 连读串补拆 %d 条（后处理后期才成形的条目）" % _nfix)
                    if perf is not None:
                        perf["items"] = len(_doc3["items"])
                # ---- 契约后处理收尾 2：域修正（轮次 36）----
                # 形态上不可能是尺寸却进了 dimension 域的条目（料号/公差表分段列/
                # 试验时长/序号列表），按「邻近或字面」证据移出去。判据见 src/domain_fix.py。
                # **只改 domain**，不碰 review_required/status/交付值。
                try:
                    import domain_fix as _df
                    _nmv = _df.apply(_doc3, log=log)
                    if _nmv:
                        log("    ✓ 域修正 %d 条（标注 %d / aux %d）"
                            % (_nmv, len(_doc3["review_queue"]), len(_doc3["aux_queue"])))
                        if perf is not None:
                            perf["review"] = sum(1 for x in _doc3["items"]
                                                 if x.get("review_required"))
                except Exception as _ef:
                    log("    (域修正跳过：%s)" % _ef)
                # ---- 契约后处理收尾 3：数量前缀拼回（轮次 37）----
                # Blanc 文本层把 `8-30` 拆成 `8-` + `30` 两个对象 → 契约里成两条尺寸，
                # 一条无意义、一条丢了"8 处"。按「同基线 + 右侧最近」拼回，见 src/dim_join.py。
                try:
                    import dim_join as _dj
                    _njn = _dj.apply(_doc3, log=log)
                    if _njn:
                        log("    ✓ 数量前缀拼回 %d 条 → items %d"
                            % (_njn, len(_doc3["items"])))
                        if perf is not None:
                            perf["items"] = len(_doc3["items"])
                except Exception as _ej:
                    log("    (数量前缀拼回跳过：%s)" % _ej)
                # ---- 契约后处理收尾 4：括号参考尺寸取值（轮次 38）----
                # `46.8）` 这类「只有一侧括号」的残片：另一引擎在同一位置读到成对括号
                # 才认它是参考尺寸并取值。判据见 src/dim_paren.py（无成对票一律不动）。
                try:
                    import dim_paren as _dp
                    _npar = _dp.apply(_doc3, log=log)
                    if _npar:
                        log("    ✓ 括号参考尺寸取值 %d 条" % _npar)
                except Exception as _ep:
                    log("    (括号参考尺寸取值跳过：%s)" % _ep)
                with open(_cj3, "w", encoding="utf-8") as _f3:
                    json.dump(_doc3, _f3, ensure_ascii=False, indent=1)
        except Exception as e:
            log("    (收尾补拆/counts 重算跳过：%s)" % e)
        try:
            import vlm_score
            cj = os.path.join(out_dir, "contract.json")
            if os.path.exists(cj):
                cd = json.load(open(cj, encoding="utf-8"))
                perf["_score"] = vlm_score.score_items(cd.get("items") or [])
        except Exception as e:
            log("    (评分跳过：%s)" % e)
    if not ok:
        log("    ✗ %s 失败 rc=%s：%s" % (os.path.basename(pdf_path), p.returncode,
                                       (p.stderr or "")[-200:].replace("\n", " ")))
    return ok, perf, sec


def summarize_perf(perf):
    """从 perf.json 提逐页逐层耗时/显存。"""
    if not perf:
        return {}
    rows = []
    cur = None
    for s in perf.get("stages") or []:
        if s["stage"] == "契约交付":
            # [交付] 行自报的是**整件总耗时**，不是该段工作时长；
            # 拿它取窗会把全流程显存都算到"交付"头上（实测 5275 MiB 全落到这行）。
            continue
        if s["stage"] in ("L0 通道分流", "M1b 入口拦截"):
            # L0 段包含首次模型加载，单列出来说明，不混进 L1
            if s["stage"] == "L0 通道分流":
                cur = {"page": None, "stage": "L0 分流(含首次加载)",
                       "self_sec": s.get("self_sec"), "wall_s": s.get("wall_s"),
                       "vram_peak_mib": s.get("vram_peak_mib"),
                       "vram_delta_mib": s.get("vram_delta_mib")}
                rows.append(cur)
            continue
        if rows and rows[-1].get("stage") == s["stage"] and s["stage"] == "接地":
            rows[-1]["self_sec"] = round((rows[-1].get("self_sec") or 0)
                                         + (s.get("self_sec") or 0), 1) or None
            continue
        rows.append({"stage": s["stage"], "engine": s.get("engine"),
                     "self_sec": s.get("self_sec"), "wall_s": s.get("wall_s"),
                     "vram_peak_mib": s.get("vram_peak_mib"),
                     "vram_delta_mib": s.get("vram_delta_mib"),
                     "gpu_util_max_pct": s.get("gpu_util_max_pct")})
    vlm = {}
    for name in ("L2-a 读数", "L3 结构化"):
        hit = [r for r in rows if r["stage"] == name]
        if hit:
            ran = any((r.get("self_sec") is not None) for r in hit)
            vlm[name] = {
                "sec": round(sum((r.get("self_sec") or 0) for r in hit), 1),
                "peak_mib": max((r.get("vram_peak_mib") or 0) for r in hit) or None,
                "n": len(hit),
                "ran": ran,
            }
    # 显存按引擎归因：GPU 串行租约，一次只有一个 VLM 在跑，所以段峰值可直接归属
    vram_by_engine = {}
    for name, eng in (("L1 读数", "paddle_l1"), ("L2-a 读数", "hunyuan_l2"),
                      ("L3 结构化", "teleocr_l3")):
        hit = [r for r in rows if r["stage"] == name and r.get("vram_peak_mib")]
        if hit:
            vram_by_engine[eng] = {
                "peak_mib": max(r["vram_peak_mib"] for r in hit),
                "delta_mib": max((r.get("vram_delta_mib") or 0) for r in hit),
            }
    return {"rows": rows, "vlm": vlm, "vram_by_engine": vram_by_engine,
            "score": perf.get("_score"),
            "wall_s": perf.get("wall_s"), "idle_mib": perf.get("idle_vram_mib"),
            "items": perf.get("items"), "review": perf.get("review"),
            "route": perf.get("route"), "cls": perf.get("cls")}


def run_dwg(demand, dwg_path, out_dir):
    import run_per_demand as rpd
    t0 = time.time()
    rec = rpd.run_dwg(demand, dwg_path, out_dir)
    rec["sec"] = round(time.time() - t0, 2)
    return rec


def run_stp(demand, stp_path, out_dir):
    import stp_measure
    t0 = time.time()
    m = stp_measure.measure(stp_path)
    sec = round(time.time() - t0, 2)
    payload = dict(m, sec=sec, demand=demand)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "stp_measure.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return payload


def md_demand(demand, inv, results):
    """一个需求的观测文档（Markdown）。"""
    L = ["# 需求 [%s] 逐层观测" % demand, "",
         "> 生成：%s ｜ 口径：耗时用日志自报 self_sec，显存用总显存曲线+串行租约归因"
         % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "",
         "## 1. 输入清单", "",
         "| 类型 | 文件 |", "|---|---|"]
    for k, label in (("pdf", "PDF"), ("dwg", "DWG"), ("stp", "STP")):
        for f in inv[k]:
            L.append("| %s | `%s` |" % (label, f))
    if not any(inv.values()):
        L.append("| - | 无输入 |")

    L += ["", "## 2. PDF 全链路（五通道·七层）", ""]
    pdfs = [r for r in results if r["kind"] == "pdf"]
    if not pdfs:
        L.append("（本需求无 PDF）")
    for r in pdfs:
        s = r.get("summary") or {}
        L += ["### `%s`%s" % (r["file"], "" if r["ok"] else " —— **失败**"), "",
              "- route=`%s` cls=`%s` ｜ 条目 %s ｜ 待人工 %s ｜ wall %.1fs"
              % (s.get("route") or "-", s.get("cls") or "-", s.get("items"), s.get("review"),
                 s.get("wall_s") or 0),
              "- 空闲基线 %s MiB ｜ GPU 总显存 %s MiB"
              % (s.get("idle_mib"), (r.get("gpu_total") or "-")), ""]
        rows = s.get("rows") or []
        if rows:
            L += ["| 环节 | 引擎 | 自报耗时(s) | 窗宽(s) | 显存峰值(MiB) | 显存增量(MiB) | GPU峰值% |",
                  "|---|---|---|---|---|---|---|"]
            for x in rows:
                _eng = x.get("engine") or "-"
                if x.get("stage") == "L1 读数" and x.get("self_sec") is None:
                    _eng = "文本层直读（零 OCR，无耗时上报）"
                L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                    x.get("stage"), _eng, x.get("self_sec") or "-",
                    x.get("wall_s") or "-", x.get("vram_peak_mib") or "-",
                    x.get("vram_delta_mib") or "-", x.get("gpu_util_max_pct") or "-"))
            L.append("")
        v = s.get("vlm") or {}
        if v:
            L.append("**VLM 占用**：")
            for k in ("L2-a 读数", "L3 结构化"):
                if k in v:
                    if not v[k].get("ran", True):
                        L.append("- `%s`：**未运行**（L0 直读，分层短路，零显存零耗时）" % k)
                    else:
                        L.append("- `%s`：合计 %.1fs（%d 段），峰值显存 %s MiB"
                                 % (k, v[k]["sec"], v[k]["n"], v[k]["peak_mib"]))
            L.append("")

    # 2.5 数值可靠性 + 显存对照
    scored_pages = [(r["file"], (r.get("summary") or {}).get("score") or {},
                     (r.get("summary") or {}).get("vram_by_engine") or {}) for r in pdfs]
    merged = {}
    vram_merged = {}
    for _f, sc, vr in scored_pages:
        for eng, st in (sc or {}).items():
            m = merged.setdefault(eng, {"n": 0, "multi": 0, "agree": 0, "conflict": 0,
                                        "unique": 0, "noise": 0, "values": 0})
            for k in ("n", "multi", "agree", "conflict", "unique", "noise"):
                m[k] += st.get(k) or 0
        for eng, st in (vr or {}).items():
            cur = vram_merged.setdefault(eng, {"peak_mib": 0, "delta_mib": 0})
            cur["peak_mib"] = max(cur["peak_mib"], st.get("peak_mib") or 0)
            cur["delta_mib"] = max(cur["delta_mib"], st.get("delta_mib") or 0)
    if merged:
        import vlm_score
        for eng, st in merged.items():
            st["agree_rate"] = round(st["agree"] / st["multi"], 3) if st["multi"] else None
            st["conflict_rate"] = round(st["conflict"] / st["n"], 3) if st["n"] else 0.0
            st["unique_rate"] = round(st["unique"] / st["n"], 3) if st["n"] else 0.0
        L += ["## 2.5 VLM 数值可靠性 × 显存（本需求汇总）", ""]
        L += vlm_score.md_table(merged, vram_merged)
        L += ["", "**结论**：" + vlm_score.verdict(merged), "",
              "口径：采纳率只在**可交叉验证**的项上算（≥2 家投票），单源项不计入分母；",
              "显存为段峰值（GPU 串行租约，一次只有一个 VLM 占卡，可直接归因）。", ""]

    L += ["## 3. DWG（L0 矢量直读，无 VLM）", ""]
    dwgs = [r for r in results if r["kind"] == "dwg"]
    if not dwgs:
        L.append("（本需求无 DWG）")
    else:
        L += ["| 文件 | 状态 | 实体 | token | 尺寸类 | 图层 | 耗时(s) |", "|---|---|---|---|---|---|---|"]
        for r in dwgs:
            d = r.get("rec") or {}
            L.append("| `%s` | %s | %s | %s | %s | %s | %s |" % (
                r["file"], d.get("status"), d.get("n_entities"), d.get("n_tokens"),
                d.get("n_dim_like"), d.get("n_layers"),
                d.get("sec") if d.get("sec") is not None else "-"))
        L.append("")

    L += ["## 4. STP 几何量测（供 L4 兜底）", ""]
    stps = [r for r in results if r["kind"] == "stp"]
    if not stps:
        L.append("（本需求无 STP）")
    else:
        L += ["| 文件 | 解析引擎 | 单位 | 实体 | 量测条数 | 耗时(s) |", "|---|---|---|---|---|---|"]
        for r in stps:
            m = r.get("rec") or {}
            L.append("| `%s` | %s | %s(%s) | %s | %s | %s |" % (
                r["file"], m.get("engine"), m.get("unit"), m.get("unit_confidence"),
                m.get("n_solids"), len(m.get("measures") or []), m.get("sec")))
        for r in stps:
            m = r.get("rec") or {}
            lens = [x for x in (m.get("measures") or []) if x.get("kind") == "length"]
            if lens:
                L.append("")
                L.append("- `%s` 实体长度：%s mm" % (r["file"],
                                                   " / ".join("%g" % x["value"] for x in lens)))
        L.append("")
    L.append("---")
    L.append("产物：本目录下 `<文件主干>/`（contract.json / perf.json / gpu_samples.json / pN/）")
    return "\n".join(L) + "\n"



def _load_json(p, default=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return default


def _write_dwg_only_summary(demand, parse_dir, inv):
    """无 PDF 需求：从 dwg_l0.json 生成简版汇总表（字段全部读 JSON，不手写结论）。

    8 557 只有 DWG+STP，原 _write_summary_md 因无 PDF run 直接 return，
    导致该需求没有给人眼的汇总表（2026-12-08 发现）。DWG 直读是确定性权威源，
    同样该有表可看。
    """
    import datetime as _dt
    rows = []
    for f in (inv.get("dwg") or []):
        stem = os.path.splitext(f)[0]
        p = os.path.join(parse_dir, stem, "dwg_l0.json")
        if not os.path.exists(p):
            continue
        try:
            rec = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        rows.append((f, rec))
    if not rows:
        return
    L = ["# %s · 解析汇总（DWG 直读）" % demand, "",
         "> 自动生成 %s ｜ 本需求无 PDF， DWG 走 L0 矢量直读（确定性，不经 VLM）"
         % _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
         "> 字段全部从 `dwg_l0.json` 提取，不手写结论。", "",
         "| 文件 | 状态 | 实体 | token | 尺寸类 | 图层 | 耗时(s) | fallback |",
         "|---|---|---:|---:|---:|---:|---:|---|"]
    for f, rec in rows:
        L.append("| `%s` | %s | %s | %s | %s | %s | %s | %s |" % (
            f, rec.get("status", "—"), rec.get("n_entities", "—"),
            rec.get("n_tokens", "—"), rec.get("n_dim_like", "—"),
            rec.get("n_layers", "—"), rec.get("sec", "—"),
            str(rec.get("fallback", "—"))[:60]))
        L.append("")
        toks = rec.get("sample_tokens") or []
        if toks:
            L += ["**样本 token**（前 %d 条）：" % len(toks), ""]
            for t in toks:
                L.append("- `%s`" % t)
            L.append("")
    out = os.path.join(parse_dir, "汇总_%s.md" % demand)
    open(out, "w", encoding="utf-8").write("\n".join(L) + "\n")
    log("    ✓ DWG 汇总表 %s" % out)


def _contract_counts(parse_dir, inv):
    """从已落盘 contract.json 统计 items/review（覆盖 PDF 与 DWG 两条来源）。

    旧实现只加 `pdf_rows` 的 `summary` 字段，两个后果（2026-12-14 实测）：
      · 8 557 只有 DWG → 报 items=0，实际契约里 536 条
      · review 取 `summary.review` 是链路中间态 → 5 H67A 报 67，契约里是 8
    索引是给人看的观测表，口径必须与契约一致，所以统一从 contract.json 读。
    """
    items = review = 0
    for f in list(inv.get("pdf") or []) + list(inv.get("dwg") or []):
        stem = os.path.splitext(f)[0]
        cp = os.path.join(parse_dir, stem, "contract.json")
        if not os.path.exists(cp):
            continue
        try:
            cd = json.load(open(cp, encoding="utf-8"))
        except Exception:
            continue
        items += len(cd.get("items") or [])
        review += len(cd.get("review_queue") or [])
    return items, review


def _write_summary_md(demand, parse_dir, inv):
    """从已落盘 contract.json 生成 `解析/汇总_<需求>.md`（不重跑链路、不重新读图）。

    用户 2026-12-08："你的解析里要出一个 markdown 来汇总解析结果，出个表格，
    可能是 json 里提取，否则我怎么帮你看整体数据。"
    golden 存在时附带逐条对账段，口径与 golden_check 完全一致。
    """
    gp = os.path.join(ROOT, "golden", "%s.json" % demand)
    golden = gp if os.path.exists(gp) else None
    # 一次传入**所有** PDF 的 run：report_md.py 合并成一张总表。
    # 旧实现逐个 PDF 覆盖写同一文件，多 PDF 需求（如 3 G68）只剩最后一份（2026-12-08 修）。
    run_dirs = []
    # 2026-12-14：DWG 也能产出 contract.json 了（dwg_contract.py），所以汇总表
    # 的来源从「只有 PDF」扩到「PDF + DWG」。否则 8 557 明明有 536 条契约，
    # 却只显示 dwg_l0 视角的「尺寸类 342」，两套口径并存会误导。
    for f in list(inv.get("pdf") or []) + list(inv.get("dwg") or []):
        stem = os.path.splitext(f)[0]
        run_dir = os.path.join(parse_dir, stem)
        if os.path.exists(os.path.join(run_dir, "contract.json")):
            run_dirs.append(run_dir)
    if not run_dirs:
        # 既无 PDF 也无 DWG 契约（如 DWG 文字已转曲线）：仍给人眼一张表，
        # 字段从 dwg_l0.json 提取，不手写结论（用户 2026-12-08 要求）。
        _write_dwg_only_summary(demand, parse_dir, inv)
        return
    cmd = [sys.executable, os.path.join(ROOT, "scripts", "report_md.py"),
           "--run"] + run_dirs + ["--req", demand,
           "--out", os.path.join(parse_dir, "汇总_%s.md" % demand)]
    if golden:
        cmd += ["--golden", golden]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode == 0:
        log("    ✓ 汇总表 %s" % (p.stdout or "").strip())
    else:
        log("    (汇总表跳过：%s)" % (p.stderr or "")[-200:])


def _write_review_list(runs):
    """生成「待人工核查清单」（2026-12-12 轮次 31 引入，轮次 33 抽成函数）。

    **必须是函数、必须收"全部 run 目录"** —— 踩过两次：
      · 轮次 31：传了 `pdf_rows`（循环变量）→ 只剩最后一个需求
      · 轮次 33：`--only` 单需求重跑时，清单被覆盖成 4 条（91 → 4）
    所以：调用方负责攒全量 runs；`--regen` 也走这里重建，避免"重跑一件就毁掉全量清单"。
    纯 JSON → MD，零 GPU 零风险。
    """
    try:
        import review_list as _rl
        runs = [r for r in (runs or []) if r]
        if not runs:
            return None
        items = _rl._load_runs(runs)
        if not items:
            return None
        rlp = os.path.join(os.path.dirname(BATCH_DOC), "待人工核查清单.md")
        st = _rl.generate(
            items, rlp,
            # 只到"日"：带分钟后每次重建都会产生一行时间戳 diff，`--fix-only`/`--regen`
            # 频繁重放时把 git 工作树搅浑，反而看不清真实变化。
            title="批次2 · %s 自动生成" % time.strftime("%Y-%m-%d"),
            with_images=True)
        log("待人工核查清单 %d 条（含 %d 张裁剪图）→ %s"
            % (st["total"], st["images"],
               os.path.relpath(rlp, ROOT).replace("\\", "/")))
        return st
    except Exception as e:                      # noqa: BLE001
        log("（待人工清单生成跳过：%s）" % e)
        return None


def fix_only(demands):
    """只重跑**不需要 PDF** 的契约后处理，然后重建全部文档。

    为什么要有（轮次 36）：域修正/连读串拆分都是**契约的纯函数**，
    改规则后要验证不必再花 85 分钟跑链路。而 `--regen` 只重建文档、
    不重放后处理，两者不能互相替代。

    边界（必须说清）：
      · 跑的是 `dim_split.finalize` + `domain_fix.apply`，两者都幂等
      · **不跑** `blank_scan`（要渲染 PDF 判空白）与 `xengine_refill`（要 VLM）
      · 只适用于"这次改的就是这两个纯函数"的场景；链路输出的 items 没变时等价于全批
    """
    import sys as _s
    _s.path.insert(0, os.path.join(ROOT, "src"))
    import dim_split as ds
    import domain_fix as df
    import dim_join as dj
    import dim_paren as dp

    tot = {"split": 0, "move": 0, "join": 0, "paren": 0}
    for d in demands:
        p = os.path.join(DEMAND_ROOT, d, PARSE_DIR)
        if not os.path.isdir(p):
            continue
        for cj in sorted(glob.glob(os.path.join(p, "*", "contract.json"))):
            with open(cj, encoding="utf-8") as f:
                doc = json.load(f)
            n1 = ds.finalize(doc)
            n2 = df.apply(doc)
            n3 = dj.apply(doc)
            n4 = dp.apply(doc)
            tot["split"] += n1
            tot["move"] += n2
            tot["join"] += n3
            tot["paren"] += n4
            if n1 or n2 or n3 or n4:
                with open(cj, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=1)
                log("[后处理] %-14s 补拆 %d / 域修正 %d / 拼回 %d / 参考值 %d  items=%d 标注=%d aux=%d"
                    % (os.path.basename(os.path.dirname(cj)), n1, n2, n3, n4,
                       len(doc["items"]), len(doc["review_queue"]),
                       len(doc["aux_queue"])))
    log("\n后处理重放完成：补拆 %d / 域修正 %d / 拼回 %d / 参考值 %d → 重建文档"
        % (tot["split"], tot["move"], tot["join"], tot["paren"]))
    return regen_docs(demands)


def regen_docs(demands):
    """从**已落盘产物**重建每个需求的观测文档（不重跑链路）。

    用途：链路跑完后再补/改文档口径（例如新增 VLM 数值评分），
    避免为了改一段表头重跑几十分钟 GPU。
    """
    import vlm_score
    index, t0, runs = [], time.time(), []
    for d in demands:
        p = os.path.join(DEMAND_ROOT, d)
        parse_dir = os.path.join(p, PARSE_DIR)
        if not os.path.isdir(parse_dir):
            continue
        inv = inventory(p)
        results = []
        for f in inv["pdf"]:
            stem = os.path.splitext(f)[0]
            out = os.path.join(parse_dir, stem)
            perf = _load_json(os.path.join(out, "perf.json"))
            cd = _load_json(os.path.join(out, "contract.json")) or {}
            p1 = _load_json(os.path.join(out, "p1", "contract.json")) or {}
            if perf is not None and not perf.get("route"):
                src0 = (p1.get("source") or {})
                perf["route"] = src0.get("route")
                perf["cls"] = src0.get("cls") or ((p1.get("quality") or {}).get("l0") or {}).get("cls")
            if perf is None and not cd:
                continue
            c0 = cd.get("counts") or {}
            if perf is not None:
                # 条目数/待人工以**契约**为准，不用 perf.json（轮次 33 实跑发现：
                # perf.json 是链路跑完就写的快照，后处理（连读串拆分等）改了 items
                # 之后它不会跟着变 → 索引显示 291、汇总表显示 293，两个数打架）。
                if c0.get("items") is not None:
                    perf["items"] = c0.get("items")
                if c0.get("review") is not None:
                    perf["review"] = c0.get("review")
                perf["_score"] = vlm_score.score_items(cd.get("items") or [])
            summary = summarize_perf(perf) if perf else {
                "items": c0.get("items"), "review": c0.get("review")}
            results.append({"kind": "pdf", "file": f, "ok": True, "out_dir": out,
                            "sec": (perf or {}).get("wall_s") or 0, "summary": summary})
        for f in inv["dwg"]:
            stem = os.path.splitext(f)[0]
            rec = _load_json(os.path.join(parse_dir, stem, "dwg_l0.json")) or {}
            rec.pop("tokens", None)
            results.append({"kind": "dwg", "file": f, "rec": rec})
        for f in inv["stp"]:
            rec = _load_json(os.path.join(parse_dir, "stp", "stp_measure.json")) or {}
            results.append({"kind": "stp", "file": f, "rec": rec})
        md = md_demand(d, inv, results)
        with open(os.path.join(parse_dir, "逐层观测_%s.md" % d), "w", encoding="utf-8") as fh:
            fh.write(md)
        # 汇总表：全部字段从 contract.json 提取，给人眼核"整体数据"用（用户 2026-12-08 要求）
        _write_summary_md(d, parse_dir, inv)
        pdf_rows = [r for r in results if r["kind"] == "pdf"]
        runs.extend(r["out_dir"] for r in pdf_rows if r.get("out_dir"))
        index.append({
            "demand": d,
            "pdf": len(inv["pdf"]), "dwg": len(inv["dwg"]), "stp": len(inv["stp"]),
            "pdf_ok": len(pdf_rows),
            "items": _contract_counts(parse_dir, inv)[0],
            "review": _contract_counts(parse_dir, inv)[1],
            "sec": round(sum(r["sec"] or 0 for r in pdf_rows), 1),
            "vlm_l2a": round(sum(((r["summary"] or {}).get("vlm") or {}).get("L2-a 读数", {}).get("sec", 0)
                                 for r in pdf_rows), 1),
            "vlm_l3": round(sum(((r["summary"] or {}).get("vlm") or {}).get("L3 结构化", {}).get("sec", 0)
                                for r in pdf_rows), 1),
            "doc": _rel(os.path.join(parse_dir, "逐层观测_%s.md" % d)),
        })
        log("[重建] %-12s items=%s review=%s" % (d, index[-1]["items"], index[-1]["review"]))
    _write_index(index, round(time.time() - t0, 1))
    # regen 也要重建待人工清单（否则 `--only` 重跑一件就把 91 条清单毁成 4 条）
    _write_review_list(runs)
    return 0


def _write_index(index, total):
    md = ["# 批次2 逐需求观测索引（2026-12-07）", "",
          # 只到"日"（同待人工清单）：带分钟会让每次 --regen/--fix-only 都产生一行 diff
          "> 生成：%s ｜ 串行执行（不用 batch 并行）"
          % datetime.datetime.now().strftime("%Y-%m-%d"), "",
          "| 需求 | PDF | DWG | STP | PDF成功 | 条目 | 待人工 | PDF耗时(s) | L2-a(s) | L3(s) | 观测文档 |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in index:
        md.append("| %s | %d | %d | %d | %d | %d | %d | %.1f | %.1f | %.1f | `%s` |" % (
            r["demand"], r["pdf"], r["dwg"], r["stp"], r["pdf_ok"],
            r["items"], r["review"], r["sec"], r["vlm_l2a"], r["vlm_l3"], r["doc"]))
    md += ["", "口径：耗时=日志自报 self_sec 累计；显存见各需求文档的逐层表（总显存曲线+串行归因）。",
           "DWG 走 L0 矢量直读（无 VLM）；STP 走 OCP B-rep 量测（毫秒级）。",
           "VLM 可靠性：采纳率只在**可交叉验证**项上算（≥2 家投票），单源项不进分母；",
           "几何项采纳 = STP 量测确认过（C013）的项里该引擎是否读对——这是唯一外部真值样本。"]
    os.makedirs(os.path.dirname(BATCH_DOC), exist_ok=True)
    with open(BATCH_DOC, "w", encoding="utf-8") as fh:
        fh.write("\n".join(md) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="只跑某个需求（目录名）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-existing", action="store_true", help="已有 perf.json 的 PDF 跳过")
    ap.add_argument("--regen", action="store_true", help="只从已落盘产物重建文档，不跑链路")
    ap.add_argument("--fix-only", action="store_true",
                    help="只重跑**不需要 PDF**的契约后处理（连读串拆分/域修正）+ 重建队列与文档，"
                         "不跑链路。改后处理规则时用它替代 85 分钟全批。")
    args = ap.parse_args()

    demands = sorted(d for d in os.listdir(DEMAND_ROOT)
                     if os.path.isdir(os.path.join(DEMAND_ROOT, d)) and d != "解析")
    if args.only:
        demands = [d for d in demands if args.only in d]
    if not demands:
        log("没有匹配的需求")
        return 1

    plan = []
    for d in demands:
        p = os.path.join(DEMAND_ROOT, d)
        inv = inventory(p)
        plan.append((d, p, inv))
        log("[计划] %-12s PDF %d / DWG %d / STP %d"
            % (d, len(inv["pdf"]), len(inv["dwg"]), len(inv["stp"])))
    if args.dry_run:
        return 0
    if args.fix_only:
        return fix_only(demands)
    if args.regen:
        return regen_docs(demands)

    index = []
    t_start = time.time()
    _all_pdf_out = []        # 累积所有需求的 run 目录（收尾生成待人工清单用）
    for d, p, inv in plan:
        parse_dir = os.path.join(p, PARSE_DIR)
        os.makedirs(parse_dir, exist_ok=True)
        log("\n==== 需求 [%s] ====" % d)
        results = []
        for f in inv["pdf"]:
            stem = os.path.splitext(f)[0]
            out = os.path.join(parse_dir, stem)
            os.makedirs(out, exist_ok=True)
            if args.skip_existing and os.path.exists(os.path.join(out, "perf.json")):
                log("  - %s 已有结果，跳过" % f)
                perf = json.load(open(os.path.join(out, "perf.json"), encoding="utf-8"))
                results.append({"kind": "pdf", "file": f, "ok": True, "sec": 0,
                                "out_dir": out,
                                "summary": summarize_perf(perf), "skipped": True})
                continue
            log("  - PDF %s ..." % f)
            ok, perf, sec = run_pdf(d, os.path.join(p, f), out,
                                    os.path.join(parse_dir, "逐层观测_%s.md" % stem))
            results.append({"kind": "pdf", "file": f, "ok": ok, "sec": sec,
                            "out_dir": out,
                            "summary": summarize_perf(perf)})
            log("    %s %.1fs items=%s review=%s"
                % ("✓" if ok else "✗", sec, (perf or {}).get("items"), (perf or {}).get("review")))
        for f in inv["dwg"]:
            log("  - DWG %s ..." % f)
            rec = run_dwg(d, os.path.join(p, f), os.path.join(parse_dir, os.path.splitext(f)[0]))
            results.append({"kind": "dwg", "file": f, "rec": rec})
            log("    ✓ %s tokens=%s %.2fs" % (rec.get("status"), rec.get("n_tokens"), rec.get("sec") or 0))
        for f in inv["stp"]:
            log("  - STP %s ..." % f)
            rec = run_stp(d, os.path.join(p, f), os.path.join(parse_dir, "stp"))
            results.append({"kind": "stp", "file": f, "rec": rec})
            log("    ✓ %s 实体=%s 量测=%d %.2fs"
                % (rec.get("engine"), rec.get("n_solids"), len(rec.get("measures") or []), rec.get("sec") or 0))

        md = md_demand(d, inv, results)
        with open(os.path.join(parse_dir, "逐层观测_%s.md" % d), "w", encoding="utf-8") as fh:
            fh.write(md)
        # 汇总表：全部字段从 contract.json 提取，给人眼核"整体数据"用（用户 2026-12-08 要求）
        _write_summary_md(d, parse_dir, inv)
        # 每件 PDF 的 perf.json 也并进需求目录，便于一次性查看
        pdf_rows = [r for r in results if r["kind"] == "pdf"]
        _all_pdf_out.extend(r["out_dir"] for r in pdf_rows if r.get("out_dir"))
        index.append({
            "demand": d,
            "pdf": len(inv["pdf"]), "dwg": len(inv["dwg"]), "stp": len(inv["stp"]),
            "pdf_ok": sum(1 for r in pdf_rows if r["ok"]),
            "items": _contract_counts(parse_dir, inv)[0],
            "review": _contract_counts(parse_dir, inv)[1],
            "sec": round(sum(r["sec"] for r in pdf_rows), 1),
            "vlm_l2a": round(sum(((r["summary"] or {}).get("vlm") or {}).get("L2-a 读数", {}).get("sec", 0)
                                 for r in pdf_rows), 1),
            "vlm_l3": round(sum(((r["summary"] or {}).get("vlm") or {}).get("L3 结构化", {}).get("sec", 0)
                                for r in pdf_rows), 1),
            "doc": _rel(os.path.join(parse_dir, "逐层观测_%s.md" % d)),
        })

    total = round(time.time() - t_start, 1)
    _write_index(index, total)

    # 生成「待人工核查清单」（2026-12-12 轮次 31）
    # D-21 记过：链路无人工环节 → review_queue 悬空。全量报告 2598 条混着已放行，
    # 人不知道从哪下手。这里只列待人工的，按难度排序 + 每条给建议动作。
    # **必须传累积列表** `_all_pdf_out`（`pdf_rows` 是循环变量，只有最后一个需求）。
    _write_review_list(_all_pdf_out)

    log("\n批次完成，总耗时 %.1f 分钟" % (total / 60))
    log("索引：%s" % BATCH_DOC)
    return 0


if __name__ == "__main__":
    sys.exit(main())
