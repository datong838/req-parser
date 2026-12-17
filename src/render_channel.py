# -*- coding: utf-8 -*-
"""render_channel.py — ③④ 渲染读数通道（整页渲染 → L1/L2-a/L3 读数），隔离自 chain.py。

覆盖两类（同一条渲染读数通道，差别只在编排层喂进来的精确票）：
  ③ 有文本层但图是扫描图（TEXT_PARTIAL）：编排层先用 ① pdf_channel 文本层补精确票；
  ④ 全扫描图文（RENDER_ONLY）：读数全部在本通道内完成。
（② 矢量无文字层的 C2 补源属 `vector_curve`，由 `chain.run_render` 编排调用，本文件不碰。）

纪律（2026-12-17 通道隔离优化，延续 ① pdf_channel / ② vector_curve 的拆法）：
  - 本文件不 import 路由（l0_router / m1b），不 import 其它通道
    （pdf_channel / vector_curve / dxf_channel）——输入是渲染好的 png；
  - 只依赖引擎原语（ocr_l1 / vlm_parse / engines / gpu_lease / decode_lock / l3_tasks）
    与共享规则（otsl / range_table / p2_hardspots 的 A9）；
  - 读不出就留弃权原因、不猜数；finish / 截断原因如实带回，交编排层交付闸门判定。

搬迁记录（2026-12-17，函数体与原 chain.py 逐字一致，仅去私有下划线改名 P2L3Adapter）：
  _log / read_l1 / channel_disposition / read_l2a / read_l2a_zoned / read_l3 / P2L3Adapter
  新增 read_page()：③④ 读数阶段（L1 → L2-a → L3 → reads_raw → A9）
"""
import json
import os
import time

import decode_lock
import engines as _engines
import gpu_lease
import l3_tasks
import otsl
import range_table
import vlm_parse

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _log(msg):
    print(msg, flush=True)


def dump_reads_raw(reads, infos, page, out_dir):
    """诊断落盘：接地前的各引擎原始读数（不改裁决，仅供误读复盘）。

    ① 文本直读与 ③④ 渲染两条路径共用同一落盘口径（只收三类 VLM/L1 infos）。
    """
    try:
        _raw = {
            "page": page,
            "engines": {k: v for k, v in reads.items() if v},
            "infos": {k: v for k, v in infos.items()
                      if k in ("paddle_l1", "hunyuan_l2", "teleocr_l3")},
        }
        with open(os.path.join(out_dir, "reads_raw_p%d.json" % page), "w", encoding="utf-8") as _f:
            json.dump(_raw, _f, ensure_ascii=False, indent=1, default=str)
    except Exception as _e:
        _log("[diag] reads_raw 落盘失败：%s" % _e)

def read_l1(png, page):
    import ocr_l1
    toks = ocr_l1.run(png)
    return [{"text": t["text"], "bbox": t["bbox"], "page": page,
             "engine": "paddle_l1", "conf": t.get("conf")} for t in toks]

def channel_disposition(finish, degenerate=False, prose=False):
    """单个读数通道的处置：返回弃权原因（None=可用）。

    顺序有讲究：复读退化优先于截断——退化即使 finish=stop 也不能用；
    截断是"内容不全"，只能整通道弃权，不能挑着用半份。
    """
    if degenerate:
        return "degenerate"
    if prose:
        return "prose"
    if finish != "stop":
        return "truncated"
    return None

def read_l2a(png, page, w, h, prefer="ocr"):
    """L2-a 读数：**ocr prompt 优先，spot 兜底**。

    依据（2026-12-02 A30 实测，同一页同一 4096 上限）：
      spot prompt → 5543~5813 字符、18.7s、finish=length / 复读退化
      ocr  prompt → 783~952 字符、4.4s、finish=stop
    容量是硬的：300dpi 图约 5221 token，ctx 10240 只剩 4096 输出，抬不上去。

    坐标从哪来：ocr prompt 不带 spotting 坐标，但链路里本来就要
    `ground.ground()` 用 L1/pdf_text 锚点补坐标；spot 的"原生坐标"不是必需项。
    因此**默认先跑 ocr**（4.5s 就收），只有 ocr 也不可用时才回退 spot。

    2026-12-07 复测记录（想改 spot 优先的先看这条）：
    为了拿"原生坐标"让 L2-a 独立投票，试过把默认改成 spot——实测**直接挂死**
    （单页 >700s 未收，正是 A30 记的 finish=length / 复读退化）。容量是硬的：
    300dpi 整页图约 5221 token，ctx 10240 只剩 4096 输出，spot prompt 必然写不完。
    结论：整页 spot 不可用；要原生坐标只能**裁块后**跑 spot（区域小、输出短），
    不能靠改默认值。此处保持 ocr 优先，不许再改回去。
    """
    cfg = _engines.get("hunyuan_l2")
    order = (("spot", cfg["spot_prompt"], decode_lock.max_tokens_for("hunyuan_l2", "spot")),
             ("ocr", cfg["prompt"], decode_lock.max_tokens_for("hunyuan_l2", "ocr")))
    if prefer == "ocr":
        order = tuple(reversed(order))

    info, total = {}, 0.0
    for tag, prompt, mt in order:
        r = gpu_lease.run_lease("hunyuan_l2", png, prompt=prompt, max_tokens=mt)
        total += r["elapsed_ocr"]
        why = channel_disposition(r["finish_reason"],
                                  degenerate=vlm_parse.is_degenerate(r["text"]))
        info = {"engine": "hunyuan_l2", "prompt": tag, "finish": r["finish_reason"],
                "chars": len(r["text"]), "sec": round(total, 1), "peak": r["vram_peak"]}
        if why is None:
            if tag != order[0][0]:
                info["fallback_from"] = order[0][0]
            if vlm_parse.has_spot_format(r["text"]):
                toks = vlm_parse.parse_hunyuan_spot(r["text"], w, h)
                return [{"text": t["text"], "bbox": t["bbox"], "page": page,
                         "engine": "hunyuan_l2", "spot": True} for t in toks], info
            s = vlm_parse.parse_hunyuan(r["text"])
            if vlm_parse.output_quality(s)["prose"]:
                info["abstain"] = "prose"
                return [], info
            return vlm_parse.to_tokens(s, "hunyuan_l2", page), info
        info["last_fail"] = why

    # 两条 prompt 都不可用：整通道弃权（原因如实带回）
    info["abstain"] = info.pop("last_fail", "truncated")
    return [], info

def read_l2a_zoned(png, page, w, h, max_zones=8, l1_tokens=None):
    """L2-a 裁块 spot：整页 spot 写不完（A30 实测），裁成语义区就能写完并拿到**原生坐标**。

    动机（2026-12-07 健康度实测）：
      整页 ocr 模式无坐标 → 只能靠贴锚 → 参与率 91.6%、86 条单源；
      整页 spot 模式直接挂死（>700s，输出 5000+ 字符 finish=length）。
      裁块后单块面积约为整页 1/5，输出量随之下降，spot 才能 finish=stop。

    返回 (tokens, info)；任何一块退化/截断就整块丢弃并如实记原因（不猜）。
    """
    from PIL import Image
    zones = l3_tasks.semantic_zones(w, h)
    # 只取面积最大的前 max_zones 块（图形区/标题栏优先），避免调用数暴涨
    # 不设块数上限（实测教训）：按面积取前 4 块会把 `notes` 区整个丢掉，
    # 那块区域 L2 一条读数都没有 → 直接变成 L1 单源。语义区之间本就重叠，全发不会重复太多。
    zones = sorted(zones, key=lambda z: -((z["bbox"][2] - z["bbox"][0]) *
                                          (z["bbox"][3] - z["bbox"][1])))[:max_zones]

    # 大块再切小：图形区(main)面积大、标注密，一块跑 spot 必被 max_tokens 截断
    #（H67A 实测 main:truncated → 整页回落到无坐标的 ocr，参与率掉到 91%）。
    #
    # 2026-12-07 实测再收紧 1400 → 700 → 450：
    # 之前按"块边长"决定放大倍率，结果**宽而密的表格区**（M50 p2 表2 耐腐蚀性要求，
    # 1170×413px）只放大 1.2×，字高仍只有 12px，L2 一条都读不出 →
    # L1 的错读（`来面处理`/`基村`/`电德`/`金尾`）成了无人制衡的单源。
    # 同一区域裁成 310×130 放大 2.0× 后，L2 直接读对（`表面处理`/`基材`/`电镀`/`金属`）。
    # 所以块要切得够小，放大倍率才上得去。
    # 再测：829×685 的块只放大 1.81× 时，模型直接跳过整张表格（只吐 2 行）；
    # 同一区域裁成 414×342 放大 3.0× → 26 条、表格词全对（表面处理/基材/电镀/金属/盐雾）。
    # 结论：**倍率是关键，不是内容量**。450px 块 → 1500/450≈3.0×，正好落在能读全的区间。
    PAD = 90   # 边界边距：跨边界的尺寸标注必须两边都能看全，否则会被切掉（真召回损失）

    def _density(box):
        """该区域的 **L1 文字密度**（每 500×500px 的平均条数）。

        用 L1 当"哪里字多"的参照系：它覆盖最全、位置最准（原生坐标）。
        """
        if not l1_tokens:
            return 0.0
        x0, y0, x1, y1 = box
        n = 0
        for t in l1_tokens:
            b = t.get("bbox") or [0, 0, 0, 0]
            if [float(v) for v in b] == [0.0, 0.0, 0.0, 0.0]:
                continue
            cx, cy = (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0
            if x0 <= cx < x1 and y0 <= cy < y1:
                n += 1
        units = max(1.0, (x1 - x0) * (y1 - y0) / 250000.0)
        return n / units

    def _max_side(box):
        """按密度定块大小：密的地方切小（倍率才上得去），稀的地方切大（省调用）。"""
        d = _density(box)
        if d >= 4.0:
            return 450        # 密：450px 块 → 3.0×，实测这类区域必须 ≥3× 才读全
        if d >= 1.5:
            return 700        # 中：700px 块 → 2.1×
        return 1200           # 稀：一块搞定（1.2×，稀疏区无需高倍率）

    def _split(box, max_side=None, cap=10):
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        # 按目标边长**真正均分**：old 版只"对半切"，3508 宽的块切完仍 1754px，
        # 放大倍率上不去（=1.0），小字依然读不出。这里 nx=ceil(w/max_side)。
        ms = max_side or _max_side(box)
        nx = min(cap, max(1, -(-int(w) // int(ms))))
        ny = min(cap, max(1, -(-int(h) // int(ms))))
        if nx == 1 and ny == 1:
            return [(box, box)]
        out = []
        for i in range(nx):
            for j in range(ny):
                core = [x0 + w * i // nx, y0 + h * j // ny,
                        x0 + w * (i + 1) // nx, y0 + h * (j + 1) // ny]
                crop = [max(0, core[0] - PAD), max(0, core[1] - PAD),
                        min(w + x0, core[2] + PAD), min(h + y0, core[3] + PAD)]
                out.append((core, crop))
        return out

    sub = []
    for z in zones:
        for k, (core, crop) in enumerate(_split(z["bbox"])):
            sub.append({"name": "%s#%d" % (z["name"], k), "bbox": crop, "core": core})
    zones = sub
    cfg = _engines.get("hunyuan_l2")
    toks, info = [], {"engine": "hunyuan_l2", "prompt": "spot_zoned", "zones": len(zones),
                      "zone_fail": [], "zone_text": 0, "resplit": 0,
                      "finish": set(), "sec": 0.0}
    im = Image.open(png)

    def _emit_spot(txt, x0, y0, cw, ch, scale, core, name):
        """spot 格式 → 带原生坐标的 token（坐标反算回原图，按核心区归属去重）。"""
        cx0, cy0, cx1, cy1 = core
        n = 0
        for t in vlm_parse.parse_hunyuan_spot(txt, int(cw * scale), int(ch * scale)):
            _cx = (t["bbox"][0] + t["bbox"][2]) / 2 / scale + x0
            _cy = (t["bbox"][1] + t["bbox"][3]) / 2 / scale + y0
            if not (cx0 <= _cx <= cx1 and cy0 <= _cy <= cy1):
                continue
            toks.append({"text": t["text"],
                         "bbox": [round(t["bbox"][0] / scale + x0, 2),
                                  round(t["bbox"][1] / scale + y0, 2),
                                  round(t["bbox"][2] / scale + x0, 2),
                                  round(t["bbox"][3] / scale + y0, 2)],
                         "page": page, "engine": "hunyuan_l2", "spot": True,
                         "zone": name})
            n += 1
        return n

    # 模型对"这一块确实没字"的说明——这是**块级表态**，不是某个需求项的读数，
    # 记在 info 里（zone_empty），不能变成 10 条 UNKNOWN 条目去占人工队列。
    _NO_TEXT = ("图片中没有文字", "没有文字", "无文字", "图中没有文字", "未发现文字")

    def _emit_text(txt, name):
        """没有 spot 格式（模型给了纯文本）→ **照样收下**，只是没有坐标。

        绝不因为"格式不合"就丢掉整块读数（引擎读数是客观事实）。
        无坐标读数会由 `ground()` 按文本贴到 L1 锚点上，照常参与互证。
        实测背景：小分块 + 高倍率下约 1/3 的块返回纯文本而非 spot 格式
        （M50 p2 首跑 10/29 块如此），旧逻辑直接弃块 → 反而比不放大更差。
        """
        n = 0
        for line in (vlm_parse.parse_hunyuan(txt) or []):
            t = (line or "").strip()
            if not t:
                continue
            if any(k in t for k in _NO_TEXT) and len(t) <= 20:
                info["zone_empty"] = (info.get("zone_empty") or 0) + 1
                continue
            toks.append({"text": t, "bbox": [0.0, 0.0, 0.0, 0.0], "page": page,
                         "engine": "hunyuan_l2", "spot": False, "zone": name,
                         "coord_source": "unlocated"})
            n += 1
        return n

    def _run(crop_box, core, name, depth=0):
        x0, y0, x1, y1 = crop_box
        crop_path = os.path.join(os.path.dirname(png), "..", "l2zones",
                                 "%s_%d_%d.png" % (name.replace("#", "_"), x0, y0))
        os.makedirs(os.path.dirname(crop_path), exist_ok=True)
        tile = im.crop((x0, y0, x1, y1))
        cw, ch = tile.size
        # 放大倍率按"输出目标边长 1500px"算，上限 3.0（实测 2.0× 起表格就能读清，
        # 3.0× 更稳；再大只加输入 token 不加召回）。块够小才放得大 —— 见 _split 注释。
        scale = 1.0
        if max(cw, ch) < 1450:
            scale = round(min(3.0, 1500.0 / max(1, max(cw, ch))), 2)
        if scale > 1.01:
            tile = tile.resize((int(cw * scale), int(ch * scale)), Image.LANCZOS)
        tile.save(crop_path)
        r = gpu_lease.run_lease("hunyuan_l2", crop_path, prompt=cfg["spot_prompt"],
                                max_tokens=decode_lock.max_tokens_for("hunyuan_l2", "spot"))
        info["sec"] += r["elapsed_ocr"]
        info["finish"].add(r["finish_reason"])

        # 截断：内容没写完 → 再切 4 块重试（只递归一层），
        # 不要整页回落到无坐标的 ocr（那会把已拿到的坐标全丢掉）。
        if r["finish_reason"] in ("length", "content_filter") and depth < 1:
            info["resplit"] += 1
            mx, my = (x0 + x1) // 2, (y0 + y1) // 2
            for qx0, qy0, qx1, qy1 in ((x0, y0, mx, my), (mx, y0, x1, my),
                                       (x0, my, mx, y1), (mx, my, x1, y1)):
                _run([qx0, qy0, qx1, qy1], core, "%s.%d" % (name, info["resplit"]), depth + 1)
            return

        why = channel_disposition(r["finish_reason"],
                                  degenerate=vlm_parse.is_degenerate(r["text"]))
        if why:
            info["zone_fail"].append("%s:%s" % (name, why))
            _emit_text(r["text"] or "", name)      # 引擎说了话就收下（哪怕判了退化）
            return
        if vlm_parse.has_spot_format(r["text"]):
            _emit_spot(r["text"], x0, y0, cw, ch, scale, core, name)
            return
        info["zone_text"] += 1
        _emit_text(r["text"], name)

    for z in zones:
        _run(z["bbox"], z.get("core") or z["bbox"], z["name"])

    info["finish"] = ",".join(sorted(x for x in info["finish"] if x))
    info["sec"] = round(info["sec"], 1)
    return toks, info

def read_l3(png, page, art_dir):
    """L3 读数 + **表格结构**。

    2026-12-03 实测（761 p4）：OTSL 输出被 `to_tokens` 扁平化后，行/列关系全丢了——
    `bottom` 区读回来的 4 行里带 `序号/特性符号/试验项目/试验标准/判定基准/责任方/备注`
    表头与 `17`/`16` 两行条款，但契约里只剩一串散 token，等于把"表"降级成"字"。
    现在结构一并带回（`tables`），但**读数仍只从 token 走**：结构不参与投票，
    只在契约里给下游/人工看"这张表长什么样、对不对齐"。
    版面输出（模型走错分支）另走 `layouts`：同样只进 `extra.layout` 作证据，
    一个 token 都不许进三票（`parse_hunyuan` 会把 `<box:…>` 当读数，实测污染）。
    """
    plans = l3_tasks.plan(png, art_dir)
    outs = l3_tasks.run(plans)
    toks, info = [], {"zones": len(outs), "abstain_zones": [], "finish": set()}
    tables, layouts = [], []
    for p, o in zip(plans, outs):
        info["finish"].add(o.get("finish_reason"))
        if o.get("abstain"):
            info["abstain_zones"].append(p["zone"])
            continue
        if o.get("truncated"):
            info.setdefault("truncated_zones", []).append(p["zone"])
            continue                      # 截断内容不进契约（fail-closed）
        txt = o["text"]
        # 版面输出（`<box:…><label:…><up>`）是**模型走错任务分支的证据，不是读数**。
        # 必须在任何读数解析之前拦下：`parse_hunyuan()` 会把整串 markup 当一行文本，
        # 且 `output_quality()` 对它不判散文 → 假读数会进三票（2026-12-03 实测）。
        # 证据本身留下（A21）：换算成页面像素坐标进 `extra.layout`，不参与投票。
        if vlm_parse.is_layout_output(txt):
            cb = p.get("crop_bbox") or p.get("bbox") or [0, 0, 0, 0]
            for r in vlm_parse.parse_layout(txt):
                layouts.append({"zone": p["zone"], "page": page, "label": r["label"],
                                "bbox": vlm_parse.map_layout_bbox(r["bbox_norm"], cb)})
            info.setdefault("layout_zones", []).append(p["zone"])
            continue
        if p["task"] == "table" and ("<fcel>" in txt or "<lcel>" in txt):
            # 结构走 otsl（展开并格、补齐等宽、给 records）；
            # 不能用 parse_teleocr_rows——它丢掉空单元/并格，行必然参差，
            # 会把工程图里**正常的合并单元格**误报成"错位"（2026-12-03 实测）。
            st = vlm_parse.structured(txt)
            grid = st["grid"]
            n_rows, n_cols = st["n_rows"], st["n_cols"]
            tot = n_rows * n_cols
            filled = sum(1 for row in grid for c in row if (c or "").strip())
            density = round(filled / tot, 2) if tot else 0.0
            # 首行必须**每格都有字**才敢当表头：标题栏那种"标签+并格"布局首行是空的，
            # 拿它当表头会产出 {'col1': '文件编号'} 这种假记录（实测）。
            hdr = vlm_parse.pick_header(grid)
            # 表头之后至少要有 1 行"含 ≥2 个不同非空格"的数据行——否则拿并格行当数据
            # 会产出 {Item Code: F-KRD8341 F} 这种把图号值当键名的假记录（实测 p4 title）。
            # 数据行 = 除表头行以外、含 ≥2 个不同非空格的行。
            # 不能只看"表头之后"——工程图表头常印在底部（p4），数据全在它上方。
            data_rows = [row for i, row in enumerate(grid)
                         if i != hdr
                         and len({(c or "").strip() for c in row if (c or "").strip()}) >= 2]
            usable = (bool(st["ok"]) and hdr is not None and n_cols >= 2
                      and density >= 0.4 and len(data_rows) >= 1)
            if usable:
                # 表头可能在中/底部：把表头行提到最前再交给 to_records，
                # 其余行按原顺序跟在后面（p4 的技术要求表表头就印在底部）。
                ordered = [grid[hdr]] + grid[:hdr] + grid[hdr + 1:]
                recs, rec_why = otsl.to_records(ordered)
            else:
                recs, rec_why = [], "结构不可当表读"
            # 有结构不代表有内容：标题栏那类"表单"能过表头判定，但记录里的值基本是空的
            # （实测 Blanc title 区 18 条记录全空）。填充不足一半 → 不当表读。
            if usable:
                filled = [r for r in recs
                          if sum(1 for v in r.values() if (v or "").strip()) >= 2]
                if not recs or len(filled) * 2 < len(recs):
                    usable = False
                    recs, rec_why = [], "记录值填充不足，结构可看但不可当表读"
            tables.append({"zone": p["zone"], "page": page,
                           "rows": grid, "n_rows": n_rows, "n_cols": n_cols,
                           "density": density, "spans": st["spans"],
                           "header_row": hdr, "data_rows": len(data_rows),
                           "usable": usable,
                           "records": recs, "records_reason": rec_why,
                           "reason": st.get("reason") or ""})
            s = vlm_parse.parse_teleocr(txt)
        else:
            s = vlm_parse.parse_hunyuan(txt)
        if vlm_parse.output_quality(s)["prose"]:
            continue
        zt = vlm_parse.to_tokens(s, "teleocr_l3", page)
        # 单一坐标系契约（coord.py）：L3 没有逐条坐标，但它**在哪个分区**是确定的
        # （crop_bbox 已是页面像素）。分区进 region 作粗定位与如实披露，
        # **不进 bbox**——否则同区 token 两两 IoU=1，_cluster 会把整区并成一簇。
        reg = {"zone": p["zone"], "bbox": list(p.get("crop_bbox") or [0, 0, 0, 0])}
        for t in zt:
            t["region"] = dict(reg)
            # 方案 §M6 定稿："TeleOCR 输出的段落/表格（技术要求、标题栏字段）
            # 不参与尺寸投票，单独进 text_requirement 与 bom_hint"。
            # 它在结构上也没有逐条坐标，若强塞进投票只能靠"文本相等贴锚"，
            # 等于人为制造一致（批次2 实测 0 冲突的成因之一）。
            t["vote_scope"] = "structure"
        toks.extend(zt)
    # 切块把一张表切成 #1/#2：表头只可能落在其中一块（工程图常印在底部）。
    # 表头借给同表的其它块——否则 19/18 那半张"有数据没有列名"，records 出不来。
    by_base = {}
    for tb in tables:
        by_base.setdefault(tb["zone"].split("#")[0], []).append(tb)
    for _, parts in by_base.items():
        src = next((p for p in parts if p["header_row"] is not None), None)
        if not src:
            continue
        names = [(c or "").strip() for c in src["rows"][src["header_row"]]]
        for tb in parts:
            if tb["header_row"] is not None or not tb["rows"]:
                continue
            recs = []
            for row in tb["rows"]:
                if len({(c or "").strip() for c in row if (c or "").strip()}) < 2:
                    continue
                rec = {}
                for i, name in enumerate(names):
                    key = name or "col%d" % (i + 1)
                    rec[key] = (row[i] if i < len(row) else "") or ""
                recs.append(rec)
            if recs and tb["density"] >= 0.4:
                tb["records"] = recs
                tb["records_reason"] = "表头借用同表 %s" % src["zone"]
                tb["header_borrowed_from"] = src["zone"]
                tb["usable"] = True

    # 区间表（公差带）：同 base 的切块行拼起来再认——一张表被切在 #1/#2，
    # 单块往往只有 1 行（不够 min_rows），拼起来才是完整的 6 档。
    groups = {}
    for tb in tables:
        groups.setdefault(tb["zone"].split("#")[0], []).append(tb)
    rts = []
    for base, parts in groups.items():
        rows = []
        for p in parts:
            rows += p.get("rows") or []
        r = range_table.parse(rows)
        if r["ok"]:
            # 跨块重复的档位（同表被切时常见）按区间键去重，保留先出现的
            seen, entries = set(), []
            for e in r["entries"]:
                k = (e["lo"], e["hi"], e["lo_open"], e["hi_open"])
                if k in seen:
                    continue
                seen.add(k)
                entries.append(e)
            entries.sort(key=lambda x: x["lo"])
            # 列名：找表头行（首格 RANGE 或含 TOLERANCE），取后面非空格做列名。
            # 折叠连续重复、丢掉粘连的标题栏字段（`Name:外管…`），拿不到就 col1..colN。
            names = []
            for row in rows:
                hit = ((row[0] if row else "").strip().upper() == "RANGE"
                       or any("TOLERANCE" in (c or "").upper() for c in row[:2]))
                if not hit:
                    continue
                cand = [c for c in row[1:] if c and ":" not in c and "：" not in c
                        and len(c) <= 10]
                cand = [c for i, c in enumerate(cand) if i == 0 or c != cand[i - 1]]
                if len(cand) >= 2:
                    names = cand
            ncol = max(len(e["tolerances"]) for e in entries)
            rts.append({"zones": [p["zone"] for p in parts], "orientation": r["orientation"],
                        "entries": entries, "n": len(entries), "hits": r["hits"],
                        "columns": (names + ["col%d" % (i + 1) for i in range(len(names), ncol)])[:ncol]})
    # 同一张表常被两个区各读一部分（Blanc：`title` 区又横读了一遍 0~300/600/1200）。
    # 与更大的那张重叠 ≥50% 的，标 `partial_duplicate_of`，不当成两张独立表。
    for a in rts:
        keys_a = {(e["lo"], e["hi"]) for e in a["entries"]}
        for b in rts:
            if a is b or b["n"] <= a["n"]:
                continue
            keys_b = {(e["lo"], e["hi"]) for e in b["entries"]}
            if keys_a and len(keys_a & keys_b) / len(keys_a) >= 0.5:
                a["partial_duplicate_of"] = b["zones"]
                break
    rts = [a for a in rts if not a.get("partial_duplicate_of")] + \
          [a for a in rts if a.get("partial_duplicate_of")]

    # 回落：OTSL 没给出可用的二维 grid 时，用 L3 的 token 顺序配对。
    # 依据（2026-12-08 交付对账）：L97/M50/G68/H67A 四份契约 `tol_conform` 全报
    # "无可用档位表（≥3 档）"，但 L3 其实把区间和允差都读到了（L97 p1 的
    # `6~15 / ±0.07 / ±0.2 / ±0.5` 按行输出），是 `parse(grid)` 拿不到 grid。
    # 顺序配对在 5 个需求上都建出了表，且 H66A二排 配出的 6 档 2 列
    # 与车间结果图里的那张表逐格一致（`>0~6 ±0.08/±0.14` … `>600~ ±0.5/±0.6`）。
    if not any(rt["n"] >= 3 for rt in rts):
        _tok_rt = range_table.parse_from_tokens(toks)
        if _tok_rt.get("ok"):
            _es = _tok_rt["entries"]
            rts.append({"zones": [_tok_rt.get("zone") or "?"],
                        "orientation": _tok_rt["orientation"],
                        "entries": _es, "n": len(_es), "hits": _tok_rt["hits"],
                        "columns": _tok_rt["columns"],
                        "source": "token_sequence"})
            info["range_from_tokens"] = len(_es)

    info["range_tables"] = rts

    info["finish"] = ",".join(sorted(str(f) for f in info["finish"]))
    info["tables"] = {"zones": len(tables),
                      "usable": sum(1 for t in tables if t["usable"])}
    info["layout"] = len(layouts)
    if not toks and info.get("truncated_zones"):
        info["abstain"] = "truncated"
    return toks, info, tables, layouts

class P2L3Adapter(object):
    """A9/C2 的「单图 → 文本」适配器（走 ocr_l1.run，不新增模型依赖）。

    链路 read_l3 是整页批处理；p2_hardspots 要「小图 → 文本」。
    这里把小图落盘，走同一个 vlm_parse 解析路径；不可用就返回空串，
    上层只标记不猜数，绝不影响已跑出来的 reads。
    """

    def __init__(self, l3_info=None, log=print):
        self.info = l3_info or {}
        self.log = log
        self._fn = None
        if self.info.get("abstain"):
            return
        try:
            import ocr_l1
            self._fn = ocr_l1
        except Exception as _e:
            self.log("[P2-ADAPTER] ocr_l1 不可用：%s" % _e)
            self._fn = None

    def recognize(self, pil_img):
        """单图 → 文本。paddle 读字通道（曲线文字渲染后就是字形，能读）。"""
        if self._fn is None:
            return ""
        tmp = os.path.join(ROOT, "out", "_p2_tile.png")
        try:
            os.makedirs(os.path.dirname(tmp), exist_ok=True)
            pil_img.convert("RGB").save(tmp)
            toks = self._fn.run(tmp)
            return "".join((t.get("text") or "") for t in (toks or []))
        except Exception as e:
            self.log("[P2-ADAPTER] 局部重读失败：%s" % e)
            return ""

def read_page(png, page, W, H, out_dir, l1_tokens=None, reads=None, infos=None):
    """③④ 渲染通道的读数阶段：L1 → L2-a（裁块 spot 优先）→ L3 → reads_raw 留痕 → A9。

    参数：
      png        已渲染好的 300dpi 整页图路径（渲染归 pdf_channel.render_pages，由编排层注入）
      reads/infos 编排层已放入的读数（② 的 p2_vector、① 的 pdf_text 精确票）；原地填充
      l1_tokens  批量模式预跑的 L1 结果（None = 本页现跑 OCR）
    返回 {"reads","infos","tables","layouts"}。
    顺序与拆分前 chain.run 完全一致；任一读数通道截断/退化由编排层 gate_finish 决定是否交付。
    """
    from PIL import Image

    reads = {} if reads is None else reads
    infos = {} if infos is None else infos
    tables, layouts = [], []

    # ---- L1：批量复用 / 本页现跑 ----
    if l1_tokens is not None:
        # 批量模式：L1 已在所有页上并行跑完（CPU 可并行，见 bench_l1 实测 6 worker 2.9×）
        reads["paddle_l1"] = l1_tokens
        infos["paddle_l1"] = {"n": len(l1_tokens), "sec": None, "batch": True}
        _log("[L1] 复用批量 OCR 结果 %d 条" % len(l1_tokens))
    else:
        # 文本层不是"全有或全无"：TEXT_PARTIAL 页（本批 L97 690 字符 / M50 740 / 761 362）
        # 仍有一层**精确码点**的文字（表头、标题栏、技术要求），
        # 之前只在 L0_TEXT 才读 → 这部分被整层丢掉，直接违反"引擎读数不许拒收"。
        # 现在作为独立引擎加入互证：它给的是确定值，正好用来制衡 OCR 的误读
        # （M50 p2 实测 L1 把 `表面处理` 读成 `来面处理`、`基材` 读成 `基村`）。
        t0 = time.time()
        reads["paddle_l1"] = read_l1(png, page)
        infos["paddle_l1"] = {"n": len(reads["paddle_l1"]), "sec": round(time.time() - t0, 1)}
        _log("[L1] OCR %d 条 / %.1fs" % (len(reads["paddle_l1"]), time.time() - t0))

    # ---- L2-a 裁块 spot 优先（整页 ocr 只在几乎无产出时回落）----
    t0 = time.time()
    # 先试裁块 spot（能拿原生坐标）；不成再回落到整页 ocr（无坐标但稳）
    reads["hunyuan_l2"], infos["hunyuan_l2"] = read_l2a_zoned(
        png, page, W, H, l1_tokens=reads.get("paddle_l1"))
    _log("[L2-a] 裁块spot %d 条（纯文本块 %d / 再切 %d / 失败块 %s）/ %.1fs"
         % (len(reads["hunyuan_l2"]), infos["hunyuan_l2"].get("zone_text") or 0,
            infos["hunyuan_l2"].get("resplit") or 0,
            infos["hunyuan_l2"].get("zone_fail") or "无",
            time.time() - t0))
    # 任一分块截断/退化 → 该区内容缺失，整页读数就不完整：
    # 回落整页 ocr（finish=stop，无坐标但完整），不允许交"半份带坐标"的结果。
    # 只有"几乎没产出"才回落整页 ocr。
    # 个别块返回纯文本/被判退化时**不再整页回退**：那些块的读数已经收下
    # （无坐标的会由 ground 贴锚），整页回退等于把它们全扔掉（实测过：更差）。
    if len(reads["hunyuan_l2"]) < 10:
        _log("[L2-a] 裁块 spot 产出不足（%d 条）→ 回落整页 ocr"
             % len(reads["hunyuan_l2"]))
        reads["hunyuan_l2"], infos["hunyuan_l2"] = read_l2a(png, page, W, H)
        _log("[L2-a] 整页ocr %d 条 / %s / %.1fs"
             % (len(reads["hunyuan_l2"]), infos["hunyuan_l2"].get("abstain") or "ok",
                time.time() - t0))

    t0 = time.time()
    reads["teleocr_l3"], infos["teleocr_l3"], tables, layouts = read_l3(
        png, page, os.path.join(out_dir, "l3"))
    _log("[L3] %d 条 / 区间 finish=%s / 弃权区 %s / 表格 %d 区(可用 %d) / 版面区 %s / %.1fs"
         % (len(reads["teleocr_l3"]), infos["teleocr_l3"]["finish"],
            infos["teleocr_l3"]["abstain_zones"] or "无",
            infos["teleocr_l3"]["tables"]["zones"], infos["teleocr_l3"]["tables"]["usable"],
            infos["teleocr_l3"].get("layout_zones") or "无",
            time.time() - t0))

    # ---- 诊断落盘：接地前的各引擎原始读数（不改裁决，仅供误读复盘）----
    dump_reads_raw(reads, infos, page, out_dir)

    # ---- P2-A9：竖排标注按列重读（读不出只标记 p2_vertical_unresolved，不猜数）----
    if os.environ.get("P2_A9", "1") != "0":
        try:
            import p2_hardspots as _p2a9
            _a9eng = P2L3Adapter(infos.get("teleocr_l3"), log=_log)
            if _a9eng is not None:
                _page_pil = Image.open(png)
                for _k in list(reads.keys()):
                    if isinstance(reads[_k], list):
                        reads[_k] = _p2a9.enhance_vertical_tokens(
                            reads[_k], _page_pil, _a9eng, log=_log)
            else:
                _log("[P2-A9] 无 L3 适配器 → 只标记不重读")
        except Exception as _e:
            _log("[P2-A9] 跳过：%s" % _e)

    # ---- 诊断落盘：A9 到底改了哪些读数（契约字段表里看不到，只能留在这里）----
    if os.environ.get("P2_A9", "1") != "0":
        try:
            _a9rows = []
            for _k, _lst in reads.items():
                if not isinstance(_lst, list):
                    continue
                for _t in _lst:
                    _keep = _t.get("p2_vertical_keep_original")
                    if not (_keep or _t.get("p2_vertical_from")):
                        continue
                    _a9rows.append({
                        "engine": _k, "bbox": _t.get("bbox"),
                        "old": _t.get("p2_vertical_from") or _keep.get("old"),
                        "now": _t.get("text"),
                        "kept_original": bool(_keep),
                        "reason": (_keep or {}).get("reason"),
                        "reread": (_keep or {}).get("reread"),
                        "unresolved": _t.get("p2_vertical_unresolved"),
                    })
            with open(os.path.join(out_dir, "reads_a9_p%d.json" % page),
                      "w", encoding="utf-8") as _f:
                json.dump({"page": page, "n": len(_a9rows),
                           "kept": sum(1 for r in _a9rows if r["kept_original"]),
                           "rows": _a9rows}, _f, ensure_ascii=False, indent=1, default=str)
            if _a9rows:
                _log("[P2-A9] 重读 %d 条（拒收保留原读数 %d 条）"
                     % (len(_a9rows), sum(1 for r in _a9rows if r["kept_original"])))
        except Exception as _e:
            _log("[P2-A9] 诊断落盘失败：%s" % _e)

    return {"reads": reads, "infos": infos, "tables": tables, "layouts": layouts}
