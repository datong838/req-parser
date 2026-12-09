# -*- coding: utf-8 -*-
"""vlm_parse.py — 把 VLM 的文本输出解析成 token（含 TeleOCR 表格标签清洗）。

问题（盲区 4 实测发现）：
  - HYOCR 不指定"逐行输出"会输出重复循环内容，需按行切并剔除模型寒暄
  - TeleOCR 输出带 <fcel>/<lcel>/<ecel>/<ucel>/<rcel> 表格标签，**不是内容**
  - 两者都没有 bbox → 需 ground 到 L1 位置（见 ground.py）

本模块只做"文本 → token 串"，纯函数、确定性，无模型。
"""
import re

import coord

# TeleOCR 的表格结构标签（f=first, l=left, e=empty, u=upper, r=right, x=...）
# 注意：**不要**在这里跟可选的 <[^>]+> —— 会把 `<ecel><lcel>` 误当成一个分隔符，
# 连带吞掉后面的标签（实测 bug：外管(L) 整格丢失）。
_TAG_RE = re.compile(r"<(fcel|lcel|ecel|ucel|rcel|xcel|tcel)>")

# 模型弃权信号。**必须单独识别，不能当内容**：
# 实测（2026-12-02）TeleOCR 对纯图形页/无文字页返回字面量 "NULL"（4 字节），
# 若按普通文本解析会产出 1 个内容为 "NULL" 的 token → 进三票 → 污染证据。
_ABSTAIN_TOKENS = {"", "null", "none", "n/a", "nan"}


def is_abstain(text):
    """模型是否明确弃权（空输出 / 字面量 NULL）。"""
    return (text or "").strip().lower() in _ABSTAIN_TOKENS


# 版面（layout）输出格式：`<box:158 090 327 090 ...><label:image><up>`
# 实测（2026-12-02）：prompt 不匹配时 TeleOCR 会走 layout 分支吐这个格式。
# 它是**版面证据**（区域 + 类别），不是文本/表格证据，绝不能进三票，
# 否则三票会拿"<box:...>"这种坐标串去和 L1 的 "φ48" 投票。
_LAYOUT_TAG_RE = re.compile(r"<box:[\d\s]+>|<label:[a-z0-9_]+>|<up>")


def is_layout_output(text):
    """是否 TeleOCR 的版面输出（说明该次请求走错了任务分支）。"""
    return bool(_LAYOUT_TAG_RE.search(text or ""))


# 一个版面块 = `<box:x y x y …><label:类别><up>`。坐标是 0~1000 归一化坐标
# （原点左上）；矩形给 4 个数，异形/旋转区域给多边形顶点（实测最多 12 点）。
_LAYOUT_BLOCK_RE = re.compile(r"<box:([\d\s]+)>\s*<label:([a-z0-9_]+)>\s*(?:<up>)?")


def parse_layout(text):
    """版面输出 → 区域列表（**只作证据，绝不进三票**）。

    为什么单独一个出口：版面串是"模型走了 layout 分支"的证据，不是读数。
    但它本身有价值（页面有哪些区域、各是什么类别），A21 要求把它留下而不是丢掉。
    解析不出任何区域时返回 []（上游按"没有版面证据"处理，不抛异常）。

    返回 [{"label", "bbox_norm": [x0, y0, x1, y1], "n_points"}]；
    坐标为 0~1000 归一化值，多边形取**外接矩形**（保持确定性，不猜旋转）。
    """
    if not is_layout_output(text or ""):
        return []
    out = []
    for m in _LAYOUT_BLOCK_RE.finditer(text):
        nums = [int(v) for v in m.group(1).split()]
        if len(nums) < 4 or len(nums) % 2:
            continue                                  # 半截坐标不可用，不猜
        xs, ys = nums[0::2], nums[1::2]
        out.append({"label": m.group(2),
                    "bbox_norm": [min(xs), min(ys), max(xs), max(ys)],
                    "n_points": len(xs)})
    return out


def map_layout_bbox(bbox_norm, crop_box):
    """版面归一化坐标（0~1000，相对裁剪图）→ 页面像素坐标。

    **换算不在这里做**：全体系唯一换算入口是 `coord.from_crop_normalized`（见 coord.py）。
    这里只保留函数名做兼容，实现直接转调——否则就是第二套实现，
    换 DPI 或改归一化档位时必然有一边漏改。
    """
    return coord.from_crop_normalized(bbox_norm, crop_box)

# 非内容标签（换行/分隔/结构标记），必须丢弃，否则会当成单元格污染三票
_STRUCT_TAG_RE = re.compile(r"</?(nl|br|sep|tr|td|table|row|col)\s*/?>")

# 模型寒暄/前言（不是图纸内容，必须剔除，否则会污染三票）
_PREAMBLE_PATTERNS = [
    re.compile(r"^以下(是|为).{0,20}(文字|内容)"),
    re.compile(r"^这张图片"),
    re.compile(r"^图片中(的)?(文字|内容)"),
    re.compile(r"^Here (is|are)\b", re.I),
    re.compile(r"^The (text|content)\b", re.I),
]


# 尾部客套/总结（模型常加，属污染，必须剔除）
# 自我修正/致歉（模型中途改口，前后都可能出现）
_CORRECTION_PATTERNS = [
    re.compile(r"^(更正|纠正|修正|重新输出|抱歉|对不起|sorry|correction)", re.I),
    re.compile(r"^(以上|前面).{0,6}(有误|不正确|作废)"),
]

_TRAILER_PATTERNS = [
    re.compile(r"^(希望|如需|如需要|若需).{0,30}$"),
    re.compile(r"^(以上|综上|总之|总的来说)"),
    re.compile(r"^[Ii] hope this helps"),
    re.compile(r"^[Ll]et me know"),
    re.compile(r"^[Nn]ote\s*:"),
]


def strip_trailer(lines):
    """剔除尾部客套/总结行（只查末 3 行，避免误删正文）。"""
    out = list(lines)
    for _ in range(3):
        if not out:
            break
        s = out[-1].strip()
        if any(p.search(s) for p in _TRAILER_PATTERNS) \
           or any(p.search(s) for p in _CORRECTION_PATTERNS):
            out.pop()
        else:
            break
    return out


def strip_preamble(lines):
    """剔除首部寒暄行。只剔前 3 行内的匹配项，避免误删正文。"""
    out = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if (i < 3 and any(p.search(s) for p in _PREAMBLE_PATTERNS)) \
           or any(p.search(s) for p in _CORRECTION_PATTERNS):
            continue
        out.append(s)
    return out


def truncate_repetition(tokens, min_cycle=2, max_cycle=12, min_repeats=3):
    """检测退化重复循环并**在循环起点截断**（纯逻辑，确定性）。

    背景（用户 2026-11-25 指出）："读全"是能力问题，"过度生成"是逻辑问题。
    VLM 在密集图上会陷入 n-gram 循环（实测：TeleOCR 连吐 1356 个空 <lcel>；
    HYOCR 把 "B / 7.9±0.1" 循环枚举 215 次）。一旦进循环，后文无新信息，
    截断不会损失真实内容，却能把噪声从几百条降到几条。

    返回 (截断后的 tokens, 是否发生截断)
    """
    n = len(tokens)
    if n < min_cycle * min_repeats:
        return tokens, False
    for i in range(min_cycle * min_repeats, n + 1):
        for cycle in range(min_cycle, max_cycle + 1):
            need = cycle * min_repeats
            if i < need:
                continue
            tail = tokens[i - need:i]
            block = tail[:cycle]
            if all(tail[j] == block[j % cycle] for j in range(need)):
                # 找到循环真正的起点（向前回溯同类块）
                start = i - need
                while start - cycle >= 0 and tokens[start - cycle:start] == block:
                    start -= cycle
                return tokens[:start], True
    return tokens, False


def parse_hunyuan(text):
    """HYOCR 逐行输出 → token 串。按行切分，去寒暄、去 markdown 装饰、截断循环。"""
    if is_abstain(text):
        # 2026-12-07：引擎如实说"NULL/没有"也是表态 → 显性 unknown token，
        # 不再静默清空（不拒绝引擎数据）。空输出仍无内容可记。
        # 返回字符串列表，与正常路径类型一致（to_tokens 统一包装）。
        return ["unknown"] if (text or "").strip() else []
    raw = (text or "").replace("\r\n", "\n").split("\n")
    lines = strip_trailer(strip_preamble(raw))
    tokens = []
    for ln in lines:
        s = ln.strip()
        # 去 markdown 强调/列表/表格符
        s = re.sub(r"^\|+|\|+$", "", s).strip()
        s = s.replace("**", "").strip()
        s = re.sub(r"^[-*]\s+", "", s).strip()
        if not s:
            continue
        # 一行可能用 " | " 分隔多个单元格
        parts = [p.strip() for p in re.split(r"\s\|\s", s) if p.strip()]
        tokens.extend(parts if parts else [s])
    tokens, _ = truncate_repetition(tokens)
    return tokens


def _cells_in(chunk):
    """取一段（行内）的有效单元格文本。空单元标签不产生内容。"""
    parts = _TAG_RE.split(chunk)
    cells = []
    i = 0
    while i < len(parts):
        seg = parts[i]
        if seg in ("fcel", "lcel", "ecel", "ucel", "rcel", "xcel", "tcel"):
            content = parts[i + 1] if i + 1 < len(parts) else ""
            if seg != "ecel":
                c = _STRUCT_TAG_RE.sub("", (content or "")).strip()
                if c:
                    cells.append(c)
            i += 2
        else:
            c = (seg or "").strip()
            if c:
                cells.append(c)
            i += 1
    return cells


def parse_teleocr_rows(text):
    """按 <nl> 切行，返回 [[cell,...],...]。末尾全空行丢弃。"""
    t = (text or "").replace("\r\n", "\n")
    if "<nl>" not in t and "<fcel>" not in t:
        return [[ln.strip()] for ln in t.split("\n") if ln.strip()]
    rows = [_cells_in(chunk) for chunk in t.split("<nl>")]
    while rows and not rows[-1]:
        rows.pop()
    return rows


def table_check(rows):
    """表格结构校验：数据行列数是否一致（防"表格行列错位"污染）。

    实测样本：BOM 5 列 × 4 行，行末跟一串空填充标签。若模型漏/错列，
    非空单元格数会偏离众数 → 判定结构异常（值可能被归错列）。
    """
    counts = [len(r) for r in rows if r]
    if len(counts) < 2:
        return {"ok": True, "reason": "行数不足<2，跳过校验", "col_counts": counts}
    mode = max(set(counts), key=counts.count)
    bad = [i for i, c in enumerate(counts) if c != mode]
    return {
        "ok": not bad,
        "mode_cols": mode,
        "col_counts": counts,
        "bad_rows": bad,
        "reason": "各行列数一致(%d列)" % mode if not bad
                  else "%d/%d 行列数与众数(%d列)不符: 行%s"
                       % (len(bad), len(counts), mode, bad[:5]),
    }


def parse_teleocr(text):
    """TeleOCR 输出 → 单元格文本串（扁平，供三票用）。

    输入形如 `<fcel>No.<fcel>零件名称<ecel><lcel>外管(L)<fcel>AL6063...`
    处理：按标签切分；丢弃空单元（ecel 后面若无文字则跳过）；保留顺序。

    注意：**只要扁平文本是本函数的职责**。表格的行列关系在 `structured()` 里，
    两者用途不同——三票投票要扁平 token（和 L1/L2 对齐位），
    下游要表结构（料号属于哪个零件）走 `structured()`。
    """
    if is_abstain(text):
        # 2026-12-07：显性 unknown，不静默丢弃引擎的"NULL"表态
        return ["unknown"] if (text or "").strip() else []
    if is_layout_output(text):
        return []                                  # 版面输出不是读数（见 is_layout_output）
    if "<fcel>" not in (text or "") and "<lcel>" not in (text or ""):
        return parse_hunyuan(text)

    rows = parse_teleocr_rows(text)
    _JUNK = {"<nl>", "</nl>", "<br>", "<br/>", "<sep>", "|", "-", "—"}
    out = []
    for row in rows:
        for c in row:
            c = _STRUCT_TAG_RE.sub("", c).strip()
            if not c or c in _JUNK:
                continue
            if out and out[-1] == c:
                continue
            out.append(c)
    out, _ = truncate_repetition(out)
    out = strip_trailer(out)
    return out


def pick_header(grid, max_scan=3, tail_scan=2):
    """找表头行号；找不到返回 None。

    为什么不能直接拿首行当表头（2026-12-03 实测）：
      - 公差表首行是**跨列标题**（`STANDARD TOLE UNLESS OTHER` 并格重复到每列），
        当表头会产出 `{'STANDARD TOLE UNLESS OTHER': 'RANGE'}` 这种假键；
      - 标题栏那种"标签 + 并格"布局，首行本身就可能是空的。

    **表头可能在最后**：工程图技术要求表的 `序号/特性符号/试验项目/试验标准/判定基准`
    常常印在表格底部（761 p4 实测，表头在 y=2346，数据行在它上方）。
    所以先扫前 max_scan 行，再扫后 tail_scan 行；两处都没有就返回 None（不猜）。
    """
    rows = grid or []
    order = list(range(len(rows)))[:max_scan] + list(range(len(rows)))[-tail_scan:]
    for i in order:
        cells = [(c or "").strip() for c in rows[i]]
        if not cells or not all(cells):
            continue
        # 并格（span）在 grid 里是"同一文本连续重复"，不是重名 → 先折叠连续重复再判重。
        # 折叠后仍需 ≥2 个不同列名：全是同一个词的那行是跨列标题，不是表头。
        collapsed = [c for k, c in enumerate(cells) if k == 0 or c != cells[k - 1]]
        if len(collapsed) >= 2 and len(set(collapsed)) == len(collapsed):
            return i
    return None


def structured(text):
    """TeleOCR 输出 → **表格结构**（L3 的结构出口）。

    这是 `parse_teleocr` 之外的第二条出口，二者不可互相替代：
      - `parse_teleocr`  → 扁平 token，进三票（和 L1/L2 对齐、投票）
      - `structured`     → 行 / 列 / span / records，进交付（料号归属哪个零件）

    返回 otsl.parse 的结果 + {"records","records_reason","abstain","layout"}。
    弃权和版面输出都返回空结构并带原因，**不抛异常**——L3 拿不到表是常态，
    上游要能继续跑（L1/L2 仍然有票）。
    """
    import otsl                                    # 同仓模块，延迟导入避免加载顺序耦合
    base = otsl.parse(text)
    out = dict(base)
    out["abstain"] = is_abstain(text)
    out["layout"] = is_layout_output(text)
    if out["abstain"]:
        out["reason"] = "模型弃权（NULL/空输出）"
    elif out["layout"]:
        out["reason"] = ("版面输出（<box>/<label>），非表格——说明 prompt 走错任务分支，"
                         "需用 table 任务 prompt")
    recs, why = otsl.to_records(base["grid"]) if base["ok"] else ([], "无有效表格")
    out["records"] = recs
    out["records_reason"] = why
    return out


# 带坐标输出：(x1,y1),(x2,y2)，坐标归一化到 1000×1000（实测验证：与 L1 位置 IoU 0.55~0.79）
_COORD2 = re.compile(r"\((\d{1,4}),(\d{1,4})\),\((\d{1,4}),(\d{1,4})\)")
_COORD4 = re.compile(r"\((\d{1,4}),(\d{1,4})\),\((\d{1,4}),(\d{1,4})\),"
                     r"\((\d{1,4}),(\d{1,4})\),\((\d{1,4}),(\d{1,4})\)")


def parse_hunyuan_spot(text, img_w, img_h, scale=1000.0):
    """解析 HYOCR 的 text spotting 输出（带坐标）→ 带真实 bbox 的 token。

    格式：`No.(22,20),(36,33)零件名称(63,18),(124,35)...`
    坐标归一化到 scale×scale（实测 1000），映射回渲染图像素坐标。

    关键难点：文本可能自带括号（`外管(L)`），所以**不能**用"文本紧跟坐标"的
    正则整体匹配，而要按坐标切分、取坐标之间的文本。
    """
    t = (text or "").replace("\r\n", "\n")
    out = []
    last = 0
    for m in _COORD2.finditer(t):
        raw = t[last:m.start()]
        last = m.end()
        label = raw.strip().strip(":：,，;；")
        # 去掉前导换行/管道/markdown 装饰
        label = re.sub(r"^[|\-*\s]+", "", label).replace("**", "").strip()
        if not label:
            continue
        x0, y0, x1, y1 = [int(g) for g in m.groups()]
        # 换算统一走 coord（全体系唯一入口），这里不再自己乘除
        bbox = coord.from_normalized([x0, y0, x1, y1], img_w, img_h, scale=scale)
        # 坐标顺序可能反（模型偶发），保证 x1>x0, y1>y0
        bx0, by0 = min(bbox[0], bbox[2]), min(bbox[1], bbox[3])
        bx1, by1 = max(bbox[0], bbox[2]), max(bbox[1], bbox[3])
        out.append({"text": label,
                    "bbox": [round(bx0, 2), round(by0, 2), round(bx1, 2), round(by1, 2)]})
    out, _ = truncate_repetition(out, min_cycle=2, max_cycle=12, min_repeats=3) \
        if False else (out, False)   # spot 输出按坐标切分，重复检测另做（见下）
    return out


def has_spot_format(text):
    """是否包含 spotting 坐标格式。"""
    return bool(_COORD2.search(text or ""))


# 「这一行能不能当读数」的信号：数字、尺寸/角度符号、螺纹/圆角代号。
_READABLE_RE = re.compile(r"[0-9]|[φΦøØ⌀±°]|(?<![A-Za-z])[RM]\d")


def output_quality(tokens):
    """判定输出是"token 级抽取"还是"散文描述"（后者不可当读数用）。

    实测反例：HYOCR 用错 prompt 时输出"这张图片是一份汽车配件图纸，包含…"，
    平均行长 80+ 字。这类输出喂进三票制会污染，必须识别并让该引擎弃权。

    **2026-12-03 判据修正（761 p4 实测）**：旧判据只看"像句子"（行长/句读），
    把**技术要求页**整页误杀——p4 是 43 条技术条款（Taber 磨损试验、TSL2105G
    标准号、4.9N 载荷），avg_len 39.3、句读 16%，但 **51% 的行带数值/符号**。
    "像句子"≠"不是读数"：技术条款本来就是句子，而它是读数来源。
    故散文 = **像句子 且 读数密度低**；只有 1~3 行的整页摘要才无条件判散文。
    """
    n = len(tokens)
    if n == 0:
        return {"prose": False, "empty": True, "n": 0, "avg_len": 0.0, "long_ratio": 0.0,
                "punct_ratio": 0.0, "readable_ratio": 0.0, "reason": "空输出"}
    lens = [len(t) for t in tokens]
    avg = sum(lens) / n
    long_ratio = sum(1 for x in lens if x >= 40) / n
    # 句读特征：技术 token（如 AL6063 / φ48 / KUNSHAN MACAUTO）几乎不含中文句号逗号；
    # 散文几乎必带。实测这是区分"描述"与"抽取"最稳的信号。
    punct = sum(1 for t in tokens if re.search(r"[。，；]|\bthe\b.*\bthe\b", t))
    punct_ratio = punct / n
    readable_ratio = sum(1 for t in tokens if _READABLE_RE.search(t)) / n

    reason = "逐条形态正常"
    if n <= 3 and avg >= 30:
        prose = True
        reason = "整页 %d 行长文，判为摘要式描述" % n
    elif readable_ratio >= 0.2:
        # 至少 1/5 的行带数值/符号/标准号 → 有读数可用，句子形态不构成弃权理由
        prose = False
        reason = "句子形态但读数密度 %.0f%%（技术条款），可用" % (readable_ratio * 100)
    elif punct_ratio >= 0.3 or avg >= 30 or long_ratio >= 0.4:
        prose = True
        reason = "像句子且读数密度仅 %.0f%%，判为散文描述" % (readable_ratio * 100)
    else:
        prose = False
    return {"prose": prose, "empty": False, "n": n, "avg_len": round(avg, 1),
            "long_ratio": round(long_ratio, 2), "punct_ratio": round(punct_ratio, 2),
            "readable_ratio": round(readable_ratio, 2), "reason": reason}


def to_tokens(strings, engine, page=1, bbox=None):
    """字符串列表 → 统一 token 契约（bbox 缺省为零框，等 ground 补）。"""
    return [{"text": s, "bbox": list(bbox or [0.0, 0.0, 0.0, 0.0]),
             "page": page, "engine": engine}
            for s in strings if s and s.strip()]


def repetition_ratio(text, n=8):
    """输出退化度：不同 n-gram 数 / 总 n-gram 数（0~1，越低越像复读）。

    为什么需要它（2026-12-02 批次2 实测）：
      L3 在密集图框区 table prompt 下吐 `<fcel>6<nl>` 反复；
      L2-b 在同一类页上吐 `no凹陷等不良 (no凹陷等不良)` 反复 8087 字。
      **这不是容量不够**——把 max_tokens 从 2048 抬到 4096，
      只是把复读延长一倍（23.9s/4096 token，仍 length）。
      所以判据不能是"够不够长"，只能是"有没有在复读"。
    """
    s = (text or "").strip()
    if len(s) < n * 4:
        return 1.0
    grams = [s[i:i + n] for i in range(len(s) - n + 1)]
    return len(set(grams)) / float(len(grams))


def is_degenerate(text, min_ratio=0.35, tail_chars=1200):
    """是否退化复读（用于结构性弃权，不是用于判对错）。

    只看整体比值不够：实测有"开头正常、结尾无限复读"的输出
    （L2-b 在 H66A 三排页：前面 1/3 是像样描述，后面 `no凹陷等不良` 复读几千字，
    整体比值 0.428 逃过阈值）。所以**整体与尾部各判一次**，任一退化即退化。
    """
    if repetition_ratio(text) < min_ratio:
        return True
    tail = (text or "")[-tail_chars:]
    return repetition_ratio(tail) < min_ratio
