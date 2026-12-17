# -*- coding: utf-8 -*-
"""chain.py — 业务链路最小闭环（按 L0 分派走不同通道）。

为什么单独一个脚本，而不是改 e2e_pipeline
----------------------------------------
`e2e_pipeline` 是"一律渲染 + 三引擎"的实验链路，不认 L0 的分派结论：
TEXT_RICH 的页也照样跑 OCR，等于把最准的文本源（PDF 文本层）当不存在。
本脚本把 **M1b → L0 → 读数 → 互证 → L4 → 契约** 串成一条，且**路由决定通道**：

  TEXT_RICH / TEXT_PARTIAL  → 文本层直读（零 OCR）+ L2-a 符号 + L3 结构
  RENDER_ONLY / PSEUDO      → 渲染 300dpi + L1 OCR + L2-a + L3

纪律（继承各层契约，不在链路里重新解释）
- 弃权 ≠ 反对票：`crosscheck.fuse(abstain_reasons=...)` 带原因。
- 截断/退化不进契约：`output_contract.assert_finish_reason` + `vlm_parse.is_degenerate`。
- 坐标统一到像素：PDF 文本层 bbox 是 pt，必须按 dpi/72 放大，否则和 L1/L2 不在一个坐标系。

用法：
  python scripts/chain.py "path/4 Blanc/13201-0176-A_页_1.pdf" --page 1
  python scripts/chain.py "path/9 761外管/26111A00262-0101.pdf" --page 1 --out out/chain/761
"""
import argparse
import json
import urllib.request

import cv2
import numpy as np
import os
import re
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import coord  # noqa: E402
import field_projection  # noqa: E402
import geom_authority  # noqa: E402
import l4_arbitrate  # noqa: E402
import m1b  # noqa: E402
import output_contract as oc  # noqa: E402
import range_table  # noqa: E402
import pdf_channel  # noqa: E402
import render_channel  # noqa: E402  ③④ 渲染读数通道（L1/L2-a/L3/A9 实现归它）
from render_channel import (channel_disposition, read_l1,  # noqa: E402,F401
                            read_l2a, read_l2a_zoned, read_l3)  # 兼容既有调用/单测
import stp_measure  # noqa: E402
import cell_assembly  # noqa: E402
import crosscheck  # noqa: E402
import annot_grammar  # noqa: E402
import ground  # noqa: E402
import tol_conform  # noqa: E402

DPI = 300
TEXT_ROUTES = ("L0_TEXT",)
# 允许跨页去重的域：都是"短字段/页面家具"类。尺寸、公差、符号不放进来——
# 不同页的同值尺寸是两个特征，合并会把真读数吃掉。
CROSS_PAGE_FIELDS = ("text", "text_en", "date", "scale", "kv", "label")


def _log(msg):
    print(msg, flush=True)


def scale_bbox(bbox, dpi=DPI):
    """PDF 文本层 bbox（pt）→ 像素。

    **换算不在这里做**：唯一入口是 `coord.from_points`（见 coord.py）。
    保留函数名只为兼容既有调用点，实现直接转调——否则就是第二套实现，
    改 DPI 时必然有一边漏改。
    """
    return coord.from_points(bbox, dpi)


def gate_finish(infos):
    """交付闸门：返回阻断项列表（空=可以出契约）。

    只认**参与投票且没弃权**的通道：弃权（退化/散文/空）本来就没进三票，
    它的 length 不该拦交付；但真内容被截断必须 fail-closed。
    """
    blockers = []
    for k in ("pdf_text", "paddle_l1", "hunyuan_l2"):
        i = infos.get(k) or {}
        if i.get("abstain") or not i.get("finish"):
            continue
        if i["finish"] != "stop":
            blockers.append("%s:%s" % (k, i["finish"]))
    for z in ((infos.get("teleocr_l3") or {}).get("truncated_zones") or []):
        blockers.append("l3:%s:length" % z)
    return blockers


def read_text_layer(path, page, dpi=DPI):
    """文本层直读：委托通道文件 `pdf_channel.read_text_layer`（① 直读通道归它）。

    编排层只做调用，不再持有 ① 的实现（2026-12-17 通道隔离优化）；
    保留本函数名兼容既有调用与单测。
    """
    return pdf_channel.read_text_layer(path, page, dpi)


def table_counts(tables):
    """表格区数/可用数——单页契约与链路冒烟闸门共用的唯一口径。

    `usable` 只认布尔 True：真值（1/"yes"）不是本链路产出的形态，
    混进来应被闸门当结构错误抓住，而不是静默算作可用。
    """
    tabs = tables or []
    return {"table_zones": len(tabs),
            "table_usable": sum(1 for t in tabs if t.get("usable") is True)}


def run_text_direct(path, page, out_dir, t0=None):
    """① 文本层直读通道入口（零 OCR）：委托 `pdf_channel.read_text_direct`。

    只在 route == L0_TEXT 时由 run() 调用；返回值与 run_render 同形，
    编排层拿到同一口径的 {"reads","infos","tables","layouts"}。
    诊断落盘 reads_raw 与渲染路径共用 `render_channel.dump_reads_raw`（口径一致）。
    """
    res = pdf_channel.read_text_direct(path, page, dpi=DPI, t0=t0)
    _log("[L1] 文本层直读 %d 条（零 OCR）" % len(res["reads"]["pdf_text"]))
    render_channel.dump_reads_raw(res["reads"], res["infos"], page, out_dir)
    return res


def run_render(path, page, png, W, H, out_dir, l1_tokens=None):
    """②③④ 渲染通道编排入口（① 走 run_text_direct，不进这里）。

    只做通道间编排，不持有任何读数实现：
      1) ② 矢量曲线补源：vector_curve 探针 + L3 局部重读（补源，不猜数）；
      2) ③ TEXT_PARTIAL：编排层先用 pdf_channel 文本层补精确票（参与互证）；
      3) ③④ 渲染读数交 `render_channel.read_page`（L1 → L2-a → L3 → A9）。
    返回 {"reads","infos","tables","layouts"}（与 run_text_direct 同形）。
    """
    reads, infos = {}, {}

    # ---- P2-C2：矢量页文字转曲线 → 聚类标注框 + L3 局部重读（补源，不猜数）----
    # G68 这类 CAD 打印矢量 PDF：文本层只剩 10 个字符，字全是曲线（28687 条路径）。
    # 只在非 L0_TEXT 页尝试；探针 fail-open（打不开就退回原路由，不拦）。
    # 读不出的框不进 reads、不填占位符（零编造）。
    if os.environ.get("P2_C2", "1") != "0":
        try:
            import vector_curve as _p2c2      # ② 矢量无文字层：独立通道文件
            _probe = _p2c2.probe_outlined_pages(path)
            if page in (_probe.get("outlined") or []):
                _c2eng = render_channel.P2L3Adapter(None, log=_log)
                _vtoks, _vinfo = _p2c2.recover_vector_text(path, page, _c2eng, log=_log)
                if _vtoks:
                    reads["p2_vector"] = _vtoks          # 只塞 list（P3 原稿塞了 tuple）
                    infos["p2_vector"] = {"n": len(_vtoks), "src": "vector_cluster",
                                          "boxes": _vinfo.get("boxes"),
                                          "unresolved": _vinfo.get("unresolved")}
                    _log("[P2-C2] 矢量文字补源 %d 条（框 %s / 未读出 %s）" % (
                        len(_vtoks), _vinfo.get("boxes"), _vinfo.get("unresolved")))
                else:
                    _log("[P2-C2] 矢量页命中但未读出：%s" % _vinfo.get("why"))
        except Exception as _e:
            _log("[P2-C2] 跳过：%s" % _e)

    # ---- ③ TEXT_PARTIAL 页文本层补充：精确码点作独立引擎参与互证 ----
    # 文本层不是"全有或全无"：TEXT_PARTIAL 页（本批 L97 690 字符 / M50 740 / 761 362）
    # 仍有一层**精确码点**的文字（表头、标题栏、技术要求），之前只在 L0_TEXT 才读 →
    # 这部分被整层丢掉，直接违反"引擎读数不许拒收"。现在作为独立引擎加入互证：
    # 它给的是确定值，正好用来制衡 OCR 的误读（M50 p2 实测 L1 把 `表面处理` 读成
    # `来面处理`、`基材` 读成 `基村`）。批量模式复用预跑 L1 时不重复取文本层。
    if l1_tokens is None:
        _pt = read_text_layer(path, page)
        if _pt:
            reads["pdf_text"] = _pt
            infos["pdf_text"] = {"n": len(_pt), "src": "PDF 文本层（TEXT_PARTIAL 页补充）",
                                 "sec": None}
            _log("[pdf_text] 文本层补充 %d 条（精确码点，参与互证）" % len(_pt))

    return render_channel.read_page(png, page, W, H, out_dir, l1_tokens=l1_tokens,
                                    reads=reads, infos=infos)


def finalize_page(path, page, out_dir, png, W, H, route, gate,
                  use_text_layer, reads, infos, tables, layouts, t_all):
    """③④① 共享的后处理 + 契约构建（从 run() 拆出，函数体逐字搬移）。

    顺序契约（改任一步位置必须同步 docs 方案 §顺序契约 与守卫测试）：
      ground → (cell) → (prim) → coord → fuse → sweep → B1
      → geom/semantics → L4 → OCR补码 → 域重判 → token归一 → 主从
      → symbol → symbol_refill → seq_marks → aux_classify → range_table
      → build → tol_conform → field_projection → validate/dump → summary
    括号 = 直读页跳过；任何读数通道读数完成后都汇入这里。
    返回值与拆分前 run() 完全一致（summary dict）。
    """
    # ---- 接地：VLM 读数按文本锚点落坐标 ----
    # 不接地的话 L2/L3 的 token 没有可用 bbox，互证聚不到一起 → 全判单源
    # （2026-12-02 首次跑通时就是这样：217 项全 SINGLE，L3 的 98 条一个都没进票）。
    # 锚点必须是**最密**的位置源：TEXT_PARTIAL 页现在多了稀疏的 pdf_text（M50 p2 仅 13 行），
    # 若拿它当锚，绝大多数 VLM 读数会贴不上、又被判无坐标。
    anchors = reads.get("paddle_l1") or reads.get("pdf_text") or []
    for k in ("hunyuan_l2", "teleocr_l3"):
        if reads.get(k):
            reads[k] = ground.ground(reads[k], anchors, page=page)
    gs = {k: ground.ground_stats(reads[k]) for k in ("hunyuan_l2", "teleocr_l3") if reads.get(k)}
    for k, v in gs.items():
        _log("[ground] %s 接地率 %.0f%%（%d/%d）" % (k, v["ground_rate"] * 100, v["n"], v["n"]))

    # ---- 统一坐标系（coord.py）：全体系只认 page_px@DPI ----
    # 五个引擎的原始坐标形状各不相同（pt / 原生像素 / 0~1000 归一化 / 无坐标 / 分区），
    # 这里**强制**落到唯一空间：可判定的错位（归一化当像素）自动重投影，
    # 判不定的（越界/反框）记未解决违规 → 契约校验会拒绝交付。
    # 任何情况下都不删 token、不改值（用户硬约束）。
    # ---- 按格组装（cell_assembly.py）----
    # 形位公差框/标题栏/BOM 单元格在图上"一格一份内容"，但 OCR 按字符/词切碎
    # （`A`+`BM`+`CM` vs `A`+`B`+`M`+`C`+`M`），没有"同值/一字之差"能并上，各自成单源。
    # 这里按**框线检出的格**聚：每格内每引擎拼成一条读数，仲裁仍交互证层。
    # 只在格内拼，绝不跨格（跨格会得到 `ABMCMBMCM` 这种怪物，实测过）。
    _cells = []
    if use_text_layer:
        # 直读页（TEXT_RICH）的文本层已经是精确码点，按格拼只会**合成**新串（无必要），
        # 而且 direct() 不走互证、不带 assembled_from → 收录率会跌破 100%（Blanc 实测）。
        _log("[cell] 跳过（L0 直读页，文本层已精确）")
    else:
        try:
            _cells = cell_assembly.detect_cells(png)
            reads, _cstat = cell_assembly.assemble(reads, _cells, page)
            _log("[cell] %s" % cell_assembly.fmt_stat(_cstat))
        except Exception as _e:      # 检测失败不能拖垮整页：如实记，按无格处理
            _log("[cell] 跳过（%s）" % _e)

    # ---- 图元容器通道（prim_container.py，默认关闭）----
    # 补的是两种"非矩形容器"里的字：焊接符号三角内的数字、圆章弧排文字。
    # 实测（docs/01-方案/图元容器通道_2026-12-08.md）：
    #   弧排展开稳定（M50/L97 两页都完整读出公司名，conf 0.99）；
    #   三角内小字在"容器定位准确"时可读（`1` conf 0.99），但自动定位仍会漏
    #   （`20` 那个三角与引线粘连成 7 边形，描边削掉笔画 → 识别失败），
    #   且容器误检会产出孤立单字（噪声）。
    # 因此**默认不参与**：开启了才会进互证。开关：PRIM_CONTAINER=1。
    # 不默认开启的理由不是"能力不可用"，而是"精度未收敛就上主链路 = 用噪声换指标"。
    if not use_text_layer and os.environ.get("PRIM_CONTAINER", "0") == "1":
        try:
            import prim_container
            _ptoks, _pstat = prim_container.read(png, page, W, H, occupied=reads,
                                                pdf_path=path)
            if _ptoks:
                reads["prim_container"] = _ptoks
                infos["prim_container"] = {
                    "n": len(_ptoks), "sec": _pstat.get("sec"), "src": "图元容器（CPU）"}
            _log("[prim] %s" % prim_container.fmt_stat(_pstat))
        except Exception as _e:
            _log("[prim] 跳过（%s）" % _e)

    reads, coord_audit = coord.enforce(reads, W, H, DPI)
    _log("[coord] %s" % coord.fmt(coord_audit))
    _bad_coord = coord.audit_ok(coord_audit)
    if _bad_coord:
        _log("[coord] ✗ 未解决违规 %d 条（阻断交付）：%s"
             % (len(_bad_coord), "; ".join("%s/%s×%d" % (v["engine"], v["kind"], v["count"])
                                           for v in _bad_coord)))

    # ---- 互证（弃权带原因）----
    reasons = {}
    _l2, _l3 = infos.get("hunyuan_l2") or {}, infos.get("teleocr_l3") or {}
    if _l2.get("abstain"):
        reasons["hunyuan_l2"] = _l2["abstain"]
    if _l3.get("abstain"):
        reasons["teleocr_l3"] = _l3["abstain"]
    elif _l3.get("abstain_zones"):
        reasons["teleocr_l3"] = "degenerate"
    expected = list(reads.keys())
    if use_text_layer:
        # 直读通道：确定性输出，不进三票（把权威源当"孤证"判 SINGLE 是语义错误）
        fused = crosscheck.direct(reads["pdf_text"], engine="pdf_text",
                                  space=coord.space_name(DPI))
        st = fused["stats"]
        _log("[互证] 跳过（L0 直读通道）：%d 项直接交付，置信 1.0" % st["n_items"])
    else:
        # 2026-12-07 用户定调：实事求是，无坐标读数原样成项、不允许 unverified 阴影区
        fused = crosscheck.fuse({k: v for k, v in reads.items() if v}, expected,
                                abstain_reasons=reasons, ungrounded_policy="faithful",
                                space=coord.space_name(DPI))
        st = fused["stats"]
        _log("[互证] %d 项 | 直采 %d / 采信 %d / 单源 %d / 冲突 %d | 参与 %d 家 弃权 %d 家"
             % (st["n_items"], st["auto"], st["accept"], st["single"], st["conflict"],
                st["participating"], st["abstained"]))

    # ---- P2 统一清洗：A6 裸小数 range 还原 / C3 碎渣出队 / A7 连打兜底 ----
    # 放在 L4 之前：让裁决看到已理干净的形态，而不是让 L4 替解析层背锅。
    p2_dropped_items = []
    if os.environ.get("P2_SWEEP", "1") != "0":
        try:
            _sys2 = __import__("sys")
            _sys2.path.insert(0, os.path.join(ROOT, "src"))
            import p2_sweep as _p2sw
            if fused is not None:
                _kept, p2_dropped_items = _p2sw.sweep_items(fused["items"], log=_log)
                fused["items"] = _kept
                fused["stats"]["n_items"] = len(_kept)
        except Exception as _e:
            _log("[P2-SWEEP] 跳过：%s" % _e)
    # 零丢弃：出队项必须留痕（token/原因/位置），供复盘与真值对账
    if p2_dropped_items:
        try:
            with open(os.path.join(out_dir, "p2_dropped.json"), "w",
                      encoding="utf-8") as _fd:
                json.dump([{"token": d.get("token"),
                            "reason": d.get("p2_drop_reason") or "C3/A7",
                            "bbox": d.get("bbox"), "page": d.get("page")}
                           for d in p2_dropped_items], _fd,
                          ensure_ascii=False, indent=1)
        except Exception as _e:
            _log("[P2-SWEEP] dropped 落盘失败：%s" % _e)

    # ---- B1：单源标注补第二票（双引擎聚焦重读，compare_key 完全一致才采信）----
    # 只对尺寸类（单数字/纯数字/带公差）；文字与基准字母重读无意义，跳过省 GPU。
    if os.environ.get("P2_B1", "1") != "0" and fused is not None:
        try:
            _sys2 = __import__("sys")
            _sys2.path.insert(0, os.path.join(ROOT, "src"))
            import symbol_refill as _sref
            _b1 = _sref.refill_single_source(fused["items"], png, page, out_dir)
            if _b1.get("cand"):
                _acc = _b1.get("accept", 0)
                st2 = fused.get("stats") or {}
                if _acc and "single" in st2:
                    st2["single"] = max(0, st2["single"] - _acc)
                    st2["accept"] = st2.get("accept", 0) + _acc
                _log("[B1] 单源候选 %d / 裁剪 %d → 双票确认 %d，分歧 %d，读不到 %d"
                     % (_b1.get("cand", 0), _b1.get("crops", 0), _acc,
                        _b1.get("dissent", 0), _b1.get("no_read", 0)))
        except Exception as _e:
            _log("[B1] 跳过：%s" % _e)

    # ---- L4 ----
    # 几何权威（STP）：需求目录里同放的数模是**同一需求的几何表达**，
    # 量出来的长度/直径不经 OCR，可作为独立第三方事实参与裁决（用户定调）。
    # 绑定不到具体项就不硬套——那本身也是结论（读数与任何几何特征都不沾边）。
    geom_doc, geom_by_item = None, {}
    stps = stp_measure.find_sibling(path)
    if stps:
        gres = [stp_measure.measure(p) for p in stps]
        ok_res = [r for r in gres if r.get("ok")]
        measures = [m for r in ok_res for m in r["measures"]]
        if measures:
            geom_by_item, gev = geom_authority.bind(fused["items"], measures)
            _log("[STP] %s | 实体 %d | 量测 %d 条 | 绑定 %d 项（strong %d / near %d）"
                 % (",".join(r["name"] for r in ok_res),
                    sum(r.get("n_solids") or 0 for r in ok_res), len(measures),
                    len(geom_by_item),
                    sum(1 for v in geom_by_item.values() if not v.get("near")),
                    sum(1 for v in geom_by_item.values() if v.get("near"))))
        else:
            _log("[STP] 发现数模但未能量出几何值：%s" % ", ".join(
                os.path.basename(p) for p in stps))
        geom_doc = {"files": [{"name": r.get("name"), "ok": r.get("ok"),
                               "engine": r.get("engine"), "unit": r.get("unit"),
                               "unit_confidence": r.get("unit_confidence"),
                               "n_solids": r.get("n_solids"),
                               "measures": r.get("measures"),
                               "note": r.get("note")} for r in gres],
                    "bound": (gev if measures else {"bound": [], "weak": []})}

    # 几何对账是**独立检查**，不依赖票型：ACCEPT/AUTO_PASS 的项也要比。
    # 实测缺陷：`855±0.5` 两家 OCR 一致 → ACCEPT → L4 不触发 → 几何差 1.08mm（超公差带）
    # 完全无人知道。两家一起读错时，只有几何能发现。
    _geom_flag = 0
    for _i, _g in (geom_by_item or {}).items():
        if not _g.get("out_of_band"):
            continue
        _it = fused["items"][_i]
        # 结构证据不是尺寸投票项（§M6），同一处已被投票项报过就不重复报：
        # 否则同一个 `855±0.5` 会以 ACCEPT + STRUCT_EVIDENCE 两条各占一个人工位。
        if _it.get("status") == crosscheck.STATUS_STRUCT:
            continue
        _it["l4"] = {"decision": "need_confirm",
                     "chosen": None,
                     "reason_code": "C014_GEOM_AUTHORITY_CONFLICT",
                     "note": "**几何与图纸不符**：数模量测 %g 落在读数 %s 的公差带之外（差 %.2f）"
                             % (_g["value"], _it["token"], abs(_g["delta"])),
                     "provisional": True,
                     "geom": {"value": _g["value"], "src": _g["src"]}}
        _it["review_required"] = True
        _it["note"] = ((_it.get("note") or "") + "｜几何超公差带，需人工核对图纸/数模版本").strip("｜")
        _geom_flag += 1
    if _geom_flag:
        _log("[L4] 几何对账：%d 项读数与数模不符（已转人工）" % _geom_flag)

    # ===== 语义挂载：token 一成型就问知识库「这是什么」=====
    # 用户 2026-12-14 定调：「知识库常驻内存做成原子化服务；应用在链路各层的全部解析上，
    # 即使是文字和矢量解析出的东西也需要语义理解。」
    #
    # 为什么挂在**这里**（fuse 之后、L4 之前）：
    #   · fuse 之后，token 已经是最终读数（互证完的），挂一次就够；
    #   · L4 之前，仲裁、域判定、契约输出都能读到同一份 —— 一处计算，全链共用；
    #   · 不挂在 crosscheck 内部：那层是纯互证逻辑，不该背知识库 IO。
    #
    # 失败不影响交付：知识库缺文件时只记 error，链路照常往下走。
    _sem_n = 0
    try:
        import os as _os2
        import sys as _sys2
        _src2 = _os2.path.join(_os2.path.dirname(_os2.path.dirname(_os2.path.abspath(__file__))), "src")
        if _src2 not in _sys2.path:
            _sys2.path.insert(0, _src2)
        from kb import get_kb as _get_kb
        _K = _get_kb()
        for _it in fused["items"]:
            _tk = (_it.get("token") or "").strip()
            if not _tk:
                continue
            try:
                _s = _K.explain(_tk, item=_it)
                _it["semantics"] = {"kind": _s.get("kind"), "explain": _s.get("explain"),
                                    "desc": _K.describe(_tk),
                                    "frame": _s.get("frame"), "parts": _s.get("parts"),
                                    "basis": _s.get("basis")}
                _sem_n += 1
            except Exception as _ex:
                _it["semantics"] = {"error": "%s: %s" % (type(_ex).__name__, _ex)}
        if _sem_n:
            _log("[语义] %d 条读数已挂知识库解释（形位框/表面结构/螺纹/倒角等）" % _sem_n)
    except Exception as _ex:
        _log("[语义] 知识库不可用（%s），跳过挂载 —— 契约仍生成" % _ex)

    l4 = l4_arbitrate.arbitrate_items(fused["items"], geom_by_item=geom_by_item)
    # 裁决结论必须落到条目上：只存 stats 等于把人看的依据丢了。
    # 不改 status（accept 是预裁决，KB 侧可推翻），只附 l4 结论与依据。
    for d in l4["decisions"]:
        it = fused["items"][d["index"]]
        # 已被几何对账标过的项不许被通用结果覆盖（ACCEPT 项会写回 not_required，
        # 那会把"几何不符"这个真发现擦掉——2026-12-07 实测漏过一次）
        if (it.get("l4") or {}).get("reason_code") == "C014_GEOM_AUTHORITY_CONFLICT" \
                and (it["l4"].get("geom")):
            continue
        it["l4"] = {"decision": d["decision"], "chosen": d.get("chosen"),
                    "reason_code": d.get("reason_code"), "note": d.get("note", ""),
                    "provisional": d.get("provisional", True)}
        # L4 裁决若要"消掉人工项"，必须真的落地：
        # 只记录结论不改队列 = 裁了等于没裁（2026-12-07 实测 R10 命中 11 条却零效果）。
        # 但只有确有依据的裁决才落：忽略"写法差异/粒度差异/几何一致/易混字符"，
        # 单侧公差（C009）与"证据不足"（C001/C004）仍必须人工。
        _rc = str(d.get("reason_code") or "")
        if d.get("decision") == "accept" and _rc in (
                "C002_TWO_SOURCE_NO_ARB", "C005_OCR_GAP_VALUE",
                "C013_GEOM_AUTHORITY_MATCH", "C015_GRANULARITY_DIFF",
                "C017_NUM_TRUNCATED", "C020_GRAMMAR_FILTER"):
            it["review_required"] = False
            it["resolved_by"] = "L4:" + _rc
            # ---- chosen 必须落地，否则"裁了等于没裁" ----
            # 2026-12-08 M50 实测：`105.2±0.1` 的 l4.chosen 已经是对的 `V∅5.2±0.1`、
            # 几何权威也指出 5.2（差 0.00），但 token 一个字没改、review 还被关掉——
            # 等于"判对了却按错的交付，且不让人看见"。这里把 chosen 归一后写回 token。
            _ch = d.get("chosen")
            if _ch:
                _new = annot_grammar.normalize(_ch)
                if _new and _new != it.get("token") and \
                        annot_grammar.legal(annot_grammar.parse(_new))[0]:
                    it["superseded_token"] = it.get("token")
                    it["token"] = _new
                    it["status"] = "ACCEPT"
                    # domain 必须跟着 token 重算：`+0.6`（tolerance）落地成
                    # `855+0.6`（dimension）后，若沿用旧域，这条尺寸就永远不进
                    # 尺寸域、不参与公差对账（2026-12-08 M50 实测）。
                    _d = annot_grammar.domain_of(_new)
                    if _d:
                        it["domain"] = _d
                    it["note"] = ((it.get("note") or "") +
                                  "｜L4 chosen 落地：%s → %s" % (it["superseded_token"], _new)
                                  ).strip("｜")
            it["note"] = ((it.get("note") or "") + "｜L4 已裁决：" + (d.get("note") or "")).strip("｜")

    # ---- OCR 碎片补原因码 ----
    # 2026-12-09 实测：OCR_NOISE 在 review_queue 里却**无 reason_code**（46 条），
    # 违反"待人工必须带码、可追溯"纪律。L4 的 _TRIGGERS 不含 OCR_NOISE（碎片无需仲裁），
    # 于是 l4.reason_code=None。这里给它们补 C023，让每一条待人工都能被 audit 归类。
    _nz = 0
    for it in fused["items"]:
        if (it.get("status") or "") != "OCR_NOISE":
            continue
        if ((it.get("l4") or {}).get("reason_code")):
            continue
        it["l4"] = {"decision": "not_required", "chosen": None,
                    "reason_code": "C023_OCR_NOISE_FRAGMENT",
                    "note": "OCR 碎片：形态不可信，占人工队列待快筛（零丢弃原则）",
                    "provisional": True}
        _nz += 1
    if _nz:
        _log("[L4] OCR 碎片补码 C023：%d 条" % _nz)

    _log("[L4] accept %d / need_confirm %d / 不参与 %d"
         % (l4["stats"]["accept"], l4["stats"]["need_confirm"], l4["stats"]["not_required"]))
    for d in l4["unresolved"][:5]:
        _log("     · %-14s %s" % (d["token"][:14], d["reason_code"]))

    # ---- 域重判（语法层优先）----
    # fuse 时的 domain 是**字符形态**判的，对三类形态判不准（M50 实测）：
    #   `⊕`（形位框符号格）→ other/OCR_NOISE，导致"形位框未结构化"永远判不过；
    #   `2-Ø2.4±0.1`（数量前缀+直径）→ other，整条尺寸不进尺寸域；
    #   `A`（基准符号）→ view_mark，与视图标记混一起。
    # 语法层能解析出结构的，就以语法为准。
    _re_dom = 0
    for _it in fused["items"]:
        _d2 = annot_grammar.domain_of(_it.get("token") or "")
        if _d2 and _d2 != _it.get("domain"):
            _it["domain_prev"] = _it.get("domain")
            _it["domain"] = _d2
            _re_dom += 1
    if _re_dom:
        _log("[语法] 域重判 %d 条" % _re_dom)

    # ---- token 归一（剥容器编号）----
    # OCR 会把"三角里的编号 + 尺寸"拼成一个数：`3/4-5.2±0.1`（编号3+4处）、
    # `12 6-∅7±0.1`（编号12+6-Ø7）、`9/10-3.5±0.1`（编号9+10-3.5）。
    # 语法层能完整还原，这里把还原后的规范串写回 token。
    # 安全边界：只有"确实解析出容器编号"的才动（否则会把
    # `6.韦伯硬度≥12°` 这种技术要求毁成 `6`，离线实测 5 条）。
    try:
        _nnorm = annot_grammar.normalize_tokens(fused["items"])
        if _nnorm:
            _log("[语法] token 归一 %d 条（剥容器编号）" % _nnorm)
    except Exception as _e:
        _log("[语法] token 归一跳过：%s" % _e)

    # ---- 同处多读的主从关系 ----
    # `_text_compatible` 挡的是"相邻不同标注被并簇成假冲突"，但代价是"错读无法被纠"：
    # `4520.1` 与 `5.2±0.1` 同处（IoU 0.59）却各自 SINGLE、两条都交付（M50 p1 实测）。
    # 不并簇、不改值，只标主从：裸数字让位给有结构的读数，原始读数一条不删。
    try:
        _nlink = annot_grammar.link_same_place(fused["items"])
        if _nlink:
            _log("[语法] 同处主从 %d 条" % _nlink)
    except Exception as _e:
        _log("[语法] 主从关系跳过：%s" % _e)

    # ---- 符号通道：形位公差框（几何定位 + VLM 读内容）----
    # 为什么必须独立做：M50 p1 有 7 个形位框，OCR 只读到 4 个 `⊕`，另外 3 个
    # 符号格整个丢失（`⊕Ø0.4 A B C` 只剩裸 `0.4`）。图上这些框结构规整，
    # 按"矩形格 → 聚行"定位 7/7 检出；框内容交给 VLM，实测 7/7 全对
    # （连 `B(M)`、`C(M)` 最大实体要求都读出来）。
    try:
        import symbol_channel
        _vport = None
        for _p in (8211,):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/health" % _p, timeout=2) as _r:
                    if json.loads(_r.read()).get("status") == "ok":
                        _vport = _p
            except Exception:
                pass
        _gray = cv2.imdecode(np.fromfile(png, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        _forms = symbol_channel.read_page(_gray, vlm_port=_vport,
                                          vlm_lease=(_vport is None),
                                          tmpdir=os.path.join(out_dir, "symbox"))
        if _forms:
            _add = 0
            for _f in _forms:
                if not _f.get("value") and not _f.get("datums"):
                    continue
                _it = {"token": _f["text"], "bbox": _f["bbox"], "page": page,
                       "domain": "form_tol", "status": "ACCEPT",
                       "review_required": False,
                       "sources": ["symbol_channel:vlm" if _f.get("via") == "vlm"
                                   else "symbol_channel:geom"],
                       "conf": 0.99,
                       "votes": {}, "note": "形位框（符号通道）：%s" % (_f.get("why") or ""),
                       "form": {"symbol": _f.get("symbol"), "value": _f.get("value"),
                                "datums": _f.get("datums"), "mmc": _f.get("mmc")},
                       "pos_group": "形位框"}
                fused["items"].append(_it)
                _add += 1
            _log("[符号] 形位框 %d 个（VLM=%s）" % (_add, "开" if _vport else "关，走几何"))
    except Exception as _e:
        _log("[符号] 形位框通道跳过：%s" % _e)

    # ---- 符号丢失 → 聚焦重读（2026-12-08 用户定调）----
    # 通道分工：paddle_l1 只读数字做佐证（11 条 Ø 全丢、还会把 Ø 吃进数字）；
    # hunyuan_l2 出数值票 + 符号票；qwen_l2b 只出符号票（通用 VLM 不做数值裁决）；
    # teleocr_l3 只管结构/表格。详见 src/symbol_refill.py 顶部表。
    # 触发严格：只在"交付 token 无形状符号 且 有竖排/同处符号/vote 符号"证据时重读；
    # 采信更严：两视觉票都读到同一符号且名义数值一致，才补；单票只留痕送人工。
    # 探针证据：tmp/probe_11/matrix.json（同一 bbox 聚焦裁剪后 hunyuan `∅6±0.1`、
    # qwen `φ6±0.1`）——根因是整页大 zone 太挤吞符号，不是朝向，故不旋转。
    if os.environ.get("SYMBOL_REFILL", "1") == "1":
        try:
            import symbol_refill
            _sr = symbol_refill.refill(fused["items"], png, page, out_dir)
            _log("[补符号] 疑似 %d / 重读 %d / 双票补齐 %d / 单票待人工 %d"
                 % (_sr["suspect"], _sr["read"], _sr["filled"], _sr["single"]))
            for _d in _sr["detail"]:
                if _d.get("old"):
                    _log("     · %s → %s（%s）"
                         % (_d["old"], _d["new"], _d["why"]))
        except Exception as _e:
            _log("[补符号] 跳过：%s" % _e)

    # ---- BOM 序号识别（2026-12-10 全批实测）----
    # 图上 4→3→2→1 竖排/横排的连续单数字是**零件序号**（引线标号），
    # 既不是尺寸、也不是碎片。判废会丢结构信息，正解是域重判 dimension→seq_mark：
    # 仍在 items、仍 review_required（零丢弃），但分流进 aux_queue，
    # 不占"标注待人工"。判据见 src/seq_marks.py（宁漏不误杀，最短 3 连）。
    if os.environ.get("SEQ_MARKS", "1") == "1":
        try:
            import seq_marks as _seq
            _nseq = _seq.sweep(fused["items"], page=page, log=_log)
            if _nseq:
                _log("[SEQ] BOM 序号 %d 条移出标注队列（→ aux）" % _nseq)
        except Exception as _e:
            _log("[SEQ] 跳过：%s" % _e)

    # ---- 空白区判废**不在这里做**（2026-12-11 轮次 19）----
    # 曾试过在此调用 blank_scan.sweep(fused["items"])，实测**不生效**：
    # 目标条目（如 M50 的 `23`）在 reads_raw 里根本不存在，是装配/修复阶段才产生的；
    # 此处的 items 形态与最终契约不同，扫不到。
    # 正解是**契约后处理**（scripts/run_batch2.py 写完 contract.json 后调
    # blank_scan.sweep_contract），那里拿到的是最终 items，且能同步重建队列。

    # ---- 形态判据：把「被当尺寸收录、但形态上不可能是尺寸」的条目移出标注队列 ----
    # 2026-12-10 实测 217 条标注待人工：视图区 135 / 非视图区 82。
    # 但**区域不能单独当判据** —— 非视图区那 82 条里 `Ø6±0.1` / `1022 ±0.1` / `4-6+0.1`
    # 都是真尺寸，只是靠在页边，整块归 aux 会误杀 58 条。
    # 正解是形态：整句说明→text、日期/零件号→aux、孤立公差残片→aux、纯符号/前导零→NOISE。
    # 零丢弃：仍在 items、仍 review_required，只改 domain/status（判据见 src/aux_classify.py）。
    # 判据顺序不可调换：`2026-10` 的 `-1` 曾被当负偏差（v1 误杀），± 保护必须在最前。
    if os.environ.get("AUX_CLASSIFY", "1") != "0":
        try:
            import aux_classify as _auxc
            _auxr = _auxc.classify(fused["items"], log=_log)
            if _auxr["moved"]:
                try:
                    with open(os.path.join(out_dir, "aux_classify_p%d.json" % page),
                              "w", encoding="utf-8") as _af:
                        json.dump({"page": page, "n": len(_auxr["moved"]),
                                   "counts": _auxr["counts"],
                                   "rows": _auxr["moved"]},
                                  _af, ensure_ascii=False, indent=1, default=str)
                except Exception as _e2:
                    _log("[AUX] 留痕落盘失败：%s" % _e2)
        except Exception as _e:
            _log("[AUX] 跳过：%s" % _e)

    # ---- 区间表几何配对（2026-12-10 轮次 6）----
    # 未注公差表常没被 OTSL 切出来（G68 L-1 实测：4 条 range 认出来了，
    # 9 条公差值全散成 C027 孤立残片）。按 bbox 行列配对可完整还原：
    # G68 实测配出 `RANGE | general | hole | axis` 4 档 × 3 列，与图纸逐格一致。
    # 只读 items、只写 extra，不改任何条目的 domain/status（零丢弃不变）。
    _tol_tables = []
    if os.environ.get("TOL_TABLE_GEOM", "1") != "0":
        try:
            import range_table as _rtg
            _g = _rtg.parse_from_items(fused["items"], page=page)
            if _g.get("ok"):
                _tol_tables.append(_g)
                _log("[RANGE] 几何配对还原区间表 %d 档 × %d 列"
                     % (len(_g["entries"]), max(0, len(_g["columns"]) - 1)))
            elif _g.get("entries"):
                _log("[RANGE] 几何配对不完整：%s" % _g.get("reason"))
        except Exception as _e:
            _log("[RANGE] 几何配对跳过：%s" % _e)

    # ---- 契约 ----
    # 交付闸门：只有**参与投票**且**没弃权**的通道才决定能不能出契约。
    # 弃权的通道（退化/散文/空）本来就没进三票，它的 length 不该拦交付；
    # 但真内容被截断（非退化）必须 fail-closed，不许交半份契约。
    blockers = gate_finish(infos)
    if blockers:
        raise oc.ParseIncomplete("通道未正常收尾 %s → 拒绝出契约" % ",".join(blockers))
    fin = "stop"
    # 表格结构 / 版面证据独立于读数：读数走 items/互证，它们只作呈现与下游还原。
    # 表格块即使为空也显式落盘：缺键与“真没表”是两回事，下游/闸门无法区分
    # （RP-02 五块完整性：空块也是一个块）。
    extra = {"tables": tables}
    if layouts:
        extra["layout"] = layouts
    # 几何配对的区间表（轮次 6）：OTSL 切不出表时的兜底还原，供下游查档位
    if _tol_tables:
        extra["tol_tables"] = _tol_tables
    # 几何权威：把"数模量了什么、绑到哪些项"显式落盘。
    # 没有数模也落 None 以外的空结构？不——没有就是没有，额外造空块会让
    # "本需求无数模"与"有数模但没绑上"在契约里同形，故只在发现数模时写。
    if geom_doc is not None:
        extra["geom"] = geom_doc
    doc = oc.build(file=path, route=route, items=fused["items"], metrics=crosscheck.report(fused),
                   page=page, quality={"contract_view": fused["contract"],
                                       "reads": infos, "l4": l4["stats"],
                                       "coord": coord_audit},
                   img_size=(W, H), finish_reason=fin,
                   extra=(extra or None))
    # 公差合规自检：读数 × 公差带表 → 只有"比标准还松"的才可疑（见 tol_conform 模块头）。
    # 必须放在 build 之后：`dimension` 的解析是 build 里做的，pre-build 的 items 没有。
    rts = (infos.get("teleocr_l3") or {}).get("range_tables") or []
    tcr = tol_conform.check(doc["items"], rts)
    if tcr["suspects"]:
        by_id = {i["id"]: i for i in doc["items"]}
        for sp in tcr["suspects"]:
            it = by_id.get(sp.get("id"))
            if it:
                # 已在复核队列里的也要补 note——人工得知道"为什么这条要特别看"
                if sp["note"] not in (it.get("note") or ""):
                    it["note"] = (it.get("note") or "") + "｜公差自检：" + sp["note"]
                it["review_required"] = True
        # 复核队列与计数必须跟着走（validate 会校验三者一致）
        # 2026-12-09 拆双队列：标注进 review_queue、文字/碎片进 aux_queue
        _ANNOT = {"dimension", "form_tol", "tolerance", "datum", "range"}
        _ra = [i for i in doc["items"] if i["review_required"]]
        doc["review_queue"] = [i for i in _ra if (i.get("domain") or "") in _ANNOT]
        doc["aux_queue"] = [i for i in _ra if (i.get("domain") or "") not in _ANNOT]
        doc["review_groups"] = oc.group_review(doc["review_queue"])
        doc["counts"]["review"] = len(_ra)
        doc["counts"]["review_annotation"] = len(doc["review_queue"])
        doc["counts"]["review_aux"] = len(doc["aux_queue"])
        doc["counts"]["review_groups"] = len(doc["review_groups"])
        doc["counts"]["by_status"] = oc._count_by(doc["items"], "status")
        n = max(1, len(doc["items"]))
        doc["metrics"]["review_count"] = len(_ra)
        doc["metrics"]["review_count_total"] = len(_ra)
        doc["metrics"]["review_annotation_count"] = len(doc["review_queue"])
        doc["metrics"]["unattended_rate"] = round((len(doc["items"]) - len(_ra)) / n, 4)

    # 字段投影：把"读到的 token"整理成"这张图的图号/版本/材料/比例/日期…"。
    # 只做映射不推断（见 field_projection 模块头），标题栏信息在 tables 里时也一起看。
    fld = field_projection.project(doc["items"], path, tables)
    doc.setdefault("extra", {})["fields"] = fld
    # 档位表块同样显式落盘（空 list）：否则“本图无公差”与“链路漏写”在契约里同形。
    doc["extra"]["range_tables"] = rts
    doc["counts"]["table_range"] = len(rts)
    doc["extra"]["tol_conform"] = {k: v for k, v in tcr.items() if k != "suspects"}
    doc["extra"]["tol_conform"]["suspects"] = tcr["suspects"][:50]
    doc["counts"]["fields_found"] = len(field_projection.KEY_ALIASES) - len(fld["missing"])
    doc["counts"]["fields_conflict"] = len(fld["conflicts"])
    # 表格区数/可用数与 extra.tables 成对落 counts：下游按 counts 判"有没有表"，
    # 只写 extra.tables 会让"证据块有、计数没有"的漂移静默通过（RP-02 链路冒烟）。
    # 多页合并分支早已有这两个键（见 merge_contracts），单页这里补齐。
    doc["counts"].update(table_counts(tables))

    oc.validate(doc)
    oc.dump(doc, os.path.join(out_dir, "contract.json"))

    summary = {
        "file": os.path.basename(path), "page": page, "route": route,
        "admission": gate["admission"], "cls": gate["cls"],
        "engines": {k: len(v) for k, v in reads.items()},
        "abstain_reasons": reasons,
        "fused": {"items": st["n_items"], "auto": st["auto"], "accept": st["accept"],
                  "single": st["single"], "conflict": st["conflict"]},
        "l4": l4["stats"],
        "by_domain": {k: v["n"] for k, v in fused["contract"]["by_domain"].items()},
        "contract": os.path.join(out_dir, "contract.json"),
        "tables": {"zones": len(tables), "usable": sum(1 for t in tables if t["usable"]),
                   "range_tables": len((infos.get("teleocr_l3") or {}).get("range_tables") or []),
                   "range_steps": sum(len(rt["entries"])
                                      for rt in (infos.get("teleocr_l3") or {}).get("range_tables") or [])},
        "layout": {"regions": len(layouts)},
        "fields": {k: v["value"] for k, v in fld["fields"].items()
                   if k in field_projection.KEY_ALIASES},
        "tol_conform": {k: v for k, v in tcr.items() if k != "suspects"},
        "fields_missing": fld["missing"],
        "fields_conflict": fld["conflicts"],
        "review": doc["counts"]["review"],
        "review_groups": doc["counts"].get("review_groups"),
        "wall_s": round(time.time() - t_all, 1),
    }
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    _log("[字段] 图号=%s 版本=%s 材料=%s 比例=%s 日期=%s ｜ 缺 %d 项 冲突 %s"
         % (summary["fields"].get("item_code") or "-", summary["fields"].get("revision") or "-",
            (summary["fields"].get("material") or "-")[:16],
            summary["fields"].get("scale") or "-",
            summary["fields"].get("date")
            or ((fld["fields"].get("date_others") or {}).get("value") and
                "仅发行(%s)" % fld["fields"]["date_others"]["value"]) or "-",
            len(summary["fields_missing"]), summary["fields_conflict"] or "无"))
    if summary["tables"]["range_tables"]:
        _log("[区间表] %d 张 / %d 档" % (summary["tables"]["range_tables"],
                                        summary["tables"]["range_steps"]))
    if tcr["checked"]:
        _log("[公差自检] 检 %d 条：等档 %d / 更紧 %d / **比标准松 %d** / 超档 %d"
             % (tcr["checked"], tcr["exact"], tcr["tighter"], tcr["suspect"], tcr["out_of_range"]))
        for sp in tcr["suspects"][:3]:
            _log("     · %s" % sp["note"])
    _log("[交付] %s（%d 项 / 待人工 %d 项 → 聚合后 %s 组 / %.1fs）"
         % (summary["contract"], doc["counts"]["items"], doc["counts"]["review"],
            doc["counts"].get("review_groups"), summary["wall_s"]))
    return summary


def run(path, page=1, out_dir=None, verbose=True, l1_tokens=None):
    t_all = time.time()
    out_dir = out_dir or os.path.join(ROOT, "out", "chain", os.path.splitext(os.path.basename(path))[0])
    os.makedirs(out_dir, exist_ok=True)

    # ---- M1b 入口 ----
    gate = m1b.admit(path, deep=False)
    _log("[M1b] %s | %s | %s" % (gate["admission"], gate["cls"] or "-", gate["why"][:60]))
    if gate["admission"] in (m1b.ADMIT_REJECT, m1b.ADMIT_DUPLICATE):
        return {"stage": "m1b", "admission": gate["admission"], "gate": gate}

    # ---- L0 分派 ----
    # route 唯一源 = l0_router.route()（m1b.admit 透传），本脚本不再自判路由。
    route = gate["route"] or "L0_UNKNOWN"
    use_text_layer = route in TEXT_ROUTES
    _log("[L0] %s → %s" % (route, "文本层直读（零 OCR）" if use_text_layer else "渲染 + OCR"))

    png = pdf_channel.render_pages(path, dpi=DPI, outdir=os.path.join(out_dir, "pages"),
                                   pages=[page])[0]["png"]
    from PIL import Image
    W, H = Image.open(png).size

    # ---- 读数：按 L0 路由分派到各自通道（干活的只管干活，编排只管编排）----
    if use_text_layer:
        _res = run_text_direct(path, page, out_dir, t0=t_all)
    else:
        _res = run_render(path, page, png, W, H, out_dir, l1_tokens=l1_tokens)
    reads, infos = _res["reads"], _res["infos"]
    tables, layouts = _res["tables"], _res["layouts"]

    # ---- 后处理 + 契约（顺序敏感，作为内聚单元交 finalize_page）----
    return finalize_page(path, page, out_dir, png, W, H, route, gate,
                         use_text_layer, reads, infos, tables, layouts, t_all)



def _pages_of(path, page=1, pages=None, all_pages=False):
    """该件要跑哪些页：单页 / 指定页 / 全部页。"""
    if not (all_pages or pages):
        return [page]
    import pymupdf
    n = len(pymupdf.open(path))
    if all_pages:
        return list(range(1, n + 1))
    return [p for p in pages if 1 <= p <= n]


def run_batch(paths, page=1, workers=6, out_root=None, pages=None, all_pages=False):
    """批量：L1 全页并行（CPU），L2/L3 仍串行（GPU 单卡租约）。

    为什么分两阶段：L1 是 CPU、可并行且占显存 0；L2/L3 必须串行租约。
    混在一起跑会让 GPU 空转等 CPU，是浪费。

    **多页 × 批量**（2026-12-03）：`--batch` 之前只认单页，多页件进不来。
    现在按 (件, 页) 展开作业：L1 跨件跨页一起并行，L2/L3 仍串行；
    单页件输出路径不变（`out/<name>/contract.json`），多页件逐页跑完再
    `merge_contracts` 合成**一件一份**（`out/<name>/contract.json`）。
    """
    import multiprocessing as mp

    out_root = out_root or os.path.join(ROOT, "out", "chain_batch")
    os.makedirs(out_root, exist_ok=True)
    plans, need = [], []
    for p in paths:
        gate = m1b.admit(p, deep=False)
        pgs = _pages_of(p, page=page, pages=pages, all_pages=all_pages)
        plan = {"path": p, "gate": gate, "pages": pgs, "jobs": []}
        for pg in pgs:
            png = pdf_channel.render_pages(p, dpi=DPI, outdir=os.path.join(out_root, "_pages"),
                                           pages=[pg])[0]["png"]
            job = {"page": pg, "png": png, "l1": None}
            plan["jobs"].append(job)
            if (gate["route"] or "") not in TEXT_ROUTES:
                need.append((job, png))
        plans.append(plan)

    if need:
        t0 = time.time()
        import ocr_l1
        ctx = mp.get_context("spawn")
        with ctx.Pool(processes=min(workers, len(need))) as pool:
            outs = pool.map(ocr_l1.run, [png for _, png in need])
        for (job, _), toks in zip(need, outs):
            job["l1"] = [{"text": t["text"], "bbox": t["bbox"], "page": job["page"],
                          "engine": "paddle_l1", "conf": t.get("conf")} for t in toks]
        _log("[批量] L1 并行 %d 页 / %d worker / %.1fs"
             % (len(need), min(workers, len(need)), time.time() - t0))

    results = []
    for plan in plans:
        name = os.path.splitext(os.path.basename(plan["path"]))[0]
        try:
            if len(plan["jobs"]) == 1:
                j = plan["jobs"][0]
                r = run(plan["path"], page=j["page"], out_dir=os.path.join(out_root, name),
                        l1_tokens=j["l1"])
            else:
                r = run_doc(plan["path"], plan["pages"], out_dir=os.path.join(out_root, name),
                            l1_by_page={j["page"]: j["l1"] for j in plan["jobs"]})
        except Exception as e:                       # noqa: BLE001
            r = {"file": os.path.basename(plan["path"]), "error": repr(e)}
            _log("[失败] %s: %r" % (name, e))
        results.append(r)
    with open(os.path.join(out_root, "batch_summary.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    ok = [r for r in results if "error" not in r]
    _log("[批量] 完成 %d/%d 件 / 总项 %d / 待人工 %d"
         % (len(ok), len(results),
            sum(int(r.get("items") or r.get("fused", {}).get("items", 0)) for r in ok),
            sum(int((r.get("review") if "review" in r else r.get("l4", {}).get("need_confirm", 0)))
                for r in ok)))
    return results


_RE_TEXT_SHAPE = None


def _text_shape(s):
    """只保留 字母/数字/汉字，去掉空白、标点、全角 —— 用于判断「是否同一段话」。"""
    global _RE_TEXT_SHAPE
    if _RE_TEXT_SHAPE is None:
        import re as _re
        _RE_TEXT_SHAPE = _re.compile(r"[^0-9a-z\u4e00-\u9fa5]+")
    return _RE_TEXT_SHAPE.sub("", (s or "").lower())


def _same_text_shape(a, b, min_ratio=0.75):
    """两段文本是否「同一段话的不同读法」。

    判据（只在 `compare_key` 已相同的前提下用）：
      ① 形状完全相同；或
      ② 一方是另一方的**前缀/后缀**，且长度比 ≥ `min_ratio`（容忍截断、容忍 `Item ` 这类前缀）。

    ## 为什么必须加（2026-12-12 轮次 28）

    `normalize.compare_key` 对**含数字**的文本只返回数值元组、**丢掉所有文字**：

        '腰孔D1-D7'   -> ('1','7')
        '腰孔B1-B7'   -> ('1','7')     ← 同 key，但这是两个不同的孔！
        '缩放：1:2'    -> ('1','2')
        '定位孔B、C1-C2' -> ('1','2')    ← 同 key，完全无关

    实测 90 条 `repeat_of` 里 **35 条**的 head 与 follow 原文完全不同，
    被 `review_required=False` 静默带走，永远不会被单独核。
    """
    x, y = _text_shape(a), _text_shape(b)
    if not x or not y:
        return x == y
    if x == y:
        return True
    lo, hi = (x, y) if len(x) <= len(y) else (y, x)
    if len(lo) / float(len(hi)) < min_ratio:
        return False
    return hi.startswith(lo) or hi.endswith(lo)


def mark_cross_page_repeats(items):
    """跨页同值去重：**只降人工负担，不删项**。

    实测 761 四页（2026-12-03）：19 组跨页同值 / 68 项，绝大多数是
    **页面家具**（技术文件中心、发行章、2026.10.20、Scale 1:4、F-KRD8341 F、
    Item Code:DP26111A00262-01）和**续页表头**（试验项目/试验标准/判定基准）。
    这些每页都印一遍，人工却只需确认一次。

    纪律：
      - `items` 一条不少，加 `repeat_of`（首次出现的 id）与 `repeat_scope`；
      - 只对 **长度 ≥4 且属于短字段类**（text/text_en/date/scale/kv/label）去重：
        不同页的 `1`/`2`/`4` 之类单字符是**不同特征**（图号位、数量、尺寸），
        误并会吃掉真读数，宁可不并；
      - 组内首个按原状态进复核，后续不再单独进 `review_queue`（值只判一次）。
    """
    import normalize
    first, hits, stats = {}, {}, {"items": 0, "groups": 0, "freed_review": 0}
    for it in items:
        tok = (it.get("token") or "").strip()
        if len(tok) < 4 or it.get("domain") not in CROSS_PAGE_FIELDS:
            continue
        k = (it.get("domain"), normalize.compare_key(tok))
        bucket = first.setdefault(k, [])
        # **同 key 不等于同内容**：还要文本形状一致（见 _same_text_shape）
        head = next((h for h in bucket if _same_text_shape(tok, h.get("token"))), None)
        if head is None:
            bucket.append(it)
            continue
        it["repeat_of"] = head["id"]
        it["repeat_scope"] = "cross_page"
        stats["items"] += 1
        hits[k] = hits.get(k, 1) + 1
        if it.get("review_required"):
            it["review_required"] = False
            it["note"] = (it.get("note") or "") + "｜跨页重复，随 %s 一次判定" % head["id"]
            stats["freed_review"] += 1
    stats["groups"] = len(hits)
    return stats


_TOL_SUM_KEYS = ("checked", "exact", "tighter", "suspect", "out_of_range",
                 "asym", "recorded")


def _merge_tol_conform(docs, id_maps=None):
    """逐页公差自检汇总成一件：计数求和、可疑清单重映射 id 后截断 50。

    不重跑 `tol_conform.check`：各页已按**本页**档位表判过，合并重判会改结论。
    这里只负责把第五块补齐，让多页契约也有 `extra.tol_conform`——缺了它，
    链路冒烟会把整件判成“五块不齐”，而人工看到的逐页判断其实都在。
    """
    out = {k: 0 for k in _TOL_SUM_KEYS}
    kinds, suspects, tables, reasons = {}, [], [], []
    for idx, d in enumerate(docs):
        tc = ((d.get("extra") or {}).get("tol_conform") or {})
        for k in _TOL_SUM_KEYS:
            out[k] += int(tc.get(k) or 0)
        for k, v in (tc.get("recorded_kinds") or {}).items():
            kinds[k] = kinds.get(k, 0) + int(v or 0)
        remap = (id_maps[idx] if id_maps and idx < len(id_maps) else {})
        for sp in tc.get("suspects") or []:
            sp = dict(sp)
            sp["id"] = remap.get(sp.get("id"), sp.get("id"))
            suspects.append(sp)
        for z in tc.get("table") or []:
            if z not in tables:
                tables.append(z)
        if tc.get("reason"):
            reasons.append(str(tc["reason"]))
    out["recorded_kinds"] = kinds
    out["suspects"] = suspects[:50]
    out["table"] = tables
    if not out["checked"] and not tables:
        # 空块也要能自解释：没有档位表时单页 check 会给 reason，合并件同理。
        out["reason"] = reasons[0] if reasons else "各页均无公差档位表/公差标注"
    return out


def merge_contracts(docs, out_path, file, pages):
    """把多页契约合并成**一件一份**（逐页跑 + 契约层合并，不改单页路径）。

    纪律：
    - `items` 全保留，`page` 字段区分来源页（不合并跨页同值——不同页的同一尺寸是不同特征）；
    - `review_groups` 按 (domain, token) 跨页聚合，但 occurrences 保留页码，能追到具体页；
    - `quality.pages[]` 逐页记录读数条数与弃权，页级失败不许被合并掩盖；
    - 跨页**同值短字段**（页脚/标题栏/续页表头）标 `repeat_of` 且只判一次（见
      `mark_cross_page_repeats`），既不删项也不重复问人。
    """
    items, page_quality, id_maps = [], [], []
    for pg, d in zip(pages, docs):
        base = len(items)
        remap = {}
        for i, it in enumerate(d["items"]):
            it = dict(it)
            nid = "I%04d" % (base + i + 1)
            remap[it.get("id")] = nid
            it["id"] = nid
            it["page"] = it.get("page") or pg
            items.append(it)
        id_maps.append(remap)
        page_quality.append({"page": pg,
                             "items": len(d["items"]),
                             "review": d["counts"]["review"],
                             "groups": d["counts"].get("review_groups"),
                             "quality": d.get("quality")})
    dedup = mark_cross_page_repeats(items)
    review_all = [it for it in items if it.get("review_required")]
    # 2026-12-09 拆双队列（与 output_contract.build 同口径）
    # ⚠ 这里是**第二份实现**：改 build 的分流规则必须同步改这里，
    #   否则多页件（走 merge_contracts）与单页件（走 build）口径不一致（本次踩过）。
    _ANNOT = {"dimension", "form_tol", "tolerance", "datum", "range"}
    _RE_DATUM_GLYPH_M = re.compile(r"^[A-Z]{1,2}\d?$")

    def _is_datum_glyph_m(it):
        if (it.get("domain") or "") != "datum":
            return False
        return bool(_RE_DATUM_GLYPH_M.match((it.get("token") or "").strip()))

    review = [it for it in review_all
              if (it.get("domain") or "") in _ANNOT and not _is_datum_glyph_m(it)]
    aux = [it for it in review_all if it not in review]
    tables = []
    for d in docs:
        for t in (d.get("extra") or {}).get("tables") or []:
            tables.append(dict(t))
    # 版面证据逐页带上（page 字段已在单页证据里），合并只做汇总不改判定。
    layouts = []
    for d in docs:
        for l in (d.get("extra") or {}).get("layout") or []:
            layouts.append(dict(l))
    merged = {
        "schema": "ParsedRequirement", "schema_version": docs[0]["schema_version"],
        "source": dict(docs[0]["source"], pages=list(pages)),
        "items": items,
        "review_queue": review,
        "aux_queue": aux,
        "review_groups": oc.group_review(review),
        # 合并口径：捕获率仍按"读到的不丢"（=1.0），无人值守率按合并后重算；
        # 逐页明细留在 per_page，别用单页值平均（页大小差太多会失真）。
        "metrics": {"n_items": len(items),
                    "capture_rate": 1.0 if items else 0.0,
                    "unattended_rate": round((len(items) - len(review_all)) / len(items), 4) if items else 0.0,
                    "review_count": len(review_all),
                    "review_count_total": len(review_all),
                    "review_annotation_count": len(review),
                    "per_page": [d.get("metrics") for d in docs]},
        "engines": docs[0].get("engines") or {},
        "quality": {"pages": page_quality, "cross_page": dedup},
        "counts": {"items": len(items), "review": len(review_all),
                   "review_annotation": len(review), "review_aux": len(aux),
                   "review_groups": len(oc.group_review(review)),
                   "cross_page_repeats": dedup["items"],
                   "by_status": oc._count_by(items, "status")},
    }
    merged["counts"].update(table_counts(tables))
    rts = [rt for d in docs for rt in ((d.get("extra") or {}).get("range_tables") or [])]
    merged["counts"]["table_range"] = len(rts)
    # 五块显式落盘：空表/空档位/空字段也是块。旧合并只在非空时才写，导致
    # “无表件”要么缺 extra.tables、要么在写 fields 时 KeyError（RP-02 五块完整性）。
    merged["extra"] = {"tables": tables, "range_tables": rts}
    # 区间表（几何配对，轮次 8）：原先只搬 tables/layout/fields/tol_conform/geom，
    # **漏了 tol_tables** —— 单页契约有未注公差表、多页件合并后一片空白。
    _tt = range_table.merge_tol_tables(docs, pages)
    if _tt:
        merged["extra"]["tol_tables"] = _tt
        merged["counts"]["tol_tables"] = len(_tt)
    if layouts:
        merged["extra"]["layout"] = layouts
        merged["counts"]["layout_regions"] = len(layouts)
    # 一件多页：字段以**首页**（标题栏所在页）为准，逐页结果留在 extra.fields_by_page，
    # 页间不一致不静默覆盖——那是"续页改了图号"这种真问题的信号。
    fbp = {d["source"].get("page"): (d.get("extra") or {}).get("fields")
           for d in docs if (d.get("extra") or {}).get("fields")}
    if fbp:
        merged["extra"]["fields"] = fbp.get(min(fbp))
        merged["extra"]["fields_by_page"] = sorted(fbp)
        fields = merged["extra"]["fields"]
        merged["counts"]["fields_found"] = len(fields.get("fields") or {})
        merged["counts"]["fields_conflict"] = len(fields.get("conflicts") or [])
    merged["extra"]["tol_conform"] = _merge_tol_conform(docs, id_maps)
    # 几何权威（STP）：多页共用同一份数模，文件信息按名去重；
    # 绑定结果按页分开（item_index 是页内的，混在一起会指错项）。
    gfiles, gpages = {}, {}
    for d in docs:
        g = (d.get("extra") or {}).get("geom")
        if not g:
            continue
        for f in g.get("files") or []:
            gfiles[f.get("name") or ""] = f
        gpages[d["source"].get("page")] = g.get("bound")
    if gfiles:
        merged["extra"]["geom"] = {"files": list(gfiles.values()), "bound_by_page": gpages}
    oc.validate(merged)
    oc.dump(merged, out_path)
    return merged


def run_doc(path, pages, out_dir=None, l1_by_page=None):
    """一件多页：逐页跑，再合并成一份契约。

    `l1_by_page` 允许复用批量阶段已并行跑好的 L1 结果（{页码: tokens}），
    避免批量多页模式把 L1 又串行跑一遍。
    """
    out_dir = out_dir or os.path.join(ROOT, "out", "chain", os.path.splitext(os.path.basename(path))[0])
    os.makedirs(out_dir, exist_ok=True)
    docs, ok_pages, per_page = [], [], []
    for pg in pages:
        r = run(path, page=pg, out_dir=os.path.join(out_dir, "p%d" % pg),
                l1_tokens=(l1_by_page or {}).get(pg))
        if r.get("stage") == "m1b":
            continue
        docs.append(json.load(open(r["contract"], encoding="utf-8")))
        ok_pages.append(pg)
        per_page.append(r)
    if not docs:
        return {"file": os.path.basename(path), "error": "所有页都被入口拦截或无输出"}
    merged_path = os.path.join(out_dir, "contract.json")
    merged = merge_contracts(docs, merged_path, path, ok_pages)
    summary = {"file": os.path.basename(path), "pages": ok_pages,
               "items": merged["counts"]["items"],
               "review": merged["counts"]["review"],
               "review_groups": merged["counts"]["review_groups"],
               "cross_page_repeats": merged["counts"].get("cross_page_repeats"),
               "table_zones": merged["counts"].get("table_zones"),
               "table_usable": merged["counts"].get("table_usable"),
               "layout_regions": merged["counts"].get("layout_regions"),
               "by_status": merged["counts"]["by_status"],
               "contract": merged_path,
               "per_page": [{"page": x["page"], "items": x["fused"]["items"],
                             "route": x["route"], "cls": x["cls"],
                             "abstain": x["abstain_reasons"]} for x in per_page]}
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    _log("[合并] %s：%d 页 / %d 项 / 待人工 %d 项 → %d 组 / 跨页重复 %s 项"
         % (os.path.basename(path), len(ok_pages), summary["items"],
            summary["review"], summary["review_groups"],
            summary["cross_page_repeats"]))
    return summary


def parse_page_spec(spec):
    """`1-4` / `1,3` → [1,2,3,4] / [1,3]。"""
    out = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = part.split("-")
            out += list(range(int(lo), int(hi) + 1))
        else:
            out.append(int(part))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", nargs="?")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--pages", default=None, help="页码列表，如 1-4 或 1,3")
    ap.add_argument("--all-pages", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--batch", nargs="+", default=None, help="批量：文件或目录")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if a.batch:
        paths = []
        for x in a.batch:
            if os.path.isdir(x):
                paths += sorted(__import__("glob").glob(os.path.join(x, "**", "*.pdf"),
                                                        recursive=True))
            else:
                paths.append(x)
        run_batch(paths, page=a.page, workers=a.workers, out_root=a.out,
                  pages=parse_page_spec(a.pages), all_pages=a.all_pages)
        return 0
    if a.all_pages or a.pages:
        import pymupdf
        n = len(pymupdf.open(a.pdf))
        pages = list(range(1, n + 1)) if a.all_pages else parse_page_spec(a.pages)
        r = run_doc(a.pdf, pages, out_dir=a.out)
        return 0 if "error" not in r else 1
    r = run(a.pdf, page=a.page, out_dir=a.out)
    if r.get("stage") == "m1b":
        print("入口拦截：%s（%s）" % (r["admission"], r["gate"]["why"]))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
