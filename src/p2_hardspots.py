# -*- coding: utf-8 -*-
"""p2_hardspots.py — 全景表硬骨头专项（A6 / A7 / A8 / A9 / C2 / C3 / C016 / D1）

基线：2026-12-09 重新拉取的 main（src/ 已完整推上来了）。
本模块只做「全景表里没解决的那几条」，A1~A5、E1~E3 一行不碰。

分工（都落在它们该在的层，不再往 chain.py 里堆兜底正则）：

| 编号 | 问题 | 落点 | 本模块角色 |
|---|---|---|---|
| A6 | `10-3.5` 被当「10 处 -3.5」 | annot_grammar COUNT 分支 | `split_count_leading()` 前置切分 + `parse()` 里的 range 改判 |
| A7 | `222`/`333` 箭头碎片混进尺寸 | repair.plausibility | `is_repeat_run_noise()` |
| A8 | `10 15±0.3` 两个尺寸粘成一条 | 本模块 | `split_glued_dims()` |
| A9 | 竖排标注按横排读 | 本模块 | `vertical_run()` / `is_vertical_box()` / `re_read_vertical()` |
| C2 | 矢量 PDF 文字全变成线 | l0_textlayer / pdf_channel | `probe_outlined_pages()` / `cluster_paths_to_boxes()` / `render_box()` |
| C3 | `称`、`OA` 碎渣占队列 | repair.plausibility | `is_junk_fragment()` |
| C016 | 标题栏零件号给读数「佐证」 | crosscheck._struct_usable | `is_part_number_token()`（只收紧，不放行） |
| D1 | `1650.6` vs `650.6` 只提示不选边 | 本模块 | `pick_digit_prefix_ambiguous()`（选 650.6，置信度封顶） |

纪律（跟仓库既有口径一致）：
  1. **不猜数**。A9/C2 重读不出来就只打标记（`p2_*_unresolved`），绝不拿启发式凑一个数值出来。
  2. **只收紧不放行**。C016/A7/C3 拦下的全部留痕（reason 码），不静默丢。
  3. **纯函数 + 确定性**，不引新模型依赖；重读走调用方注入的 engine（签名为 `recognize(pil_image)->str`）。
  4. 任何一条都能用环境变量单独关掉：P2_A6/P2_A7/P2_A8/P2_A9/P2_C2/P2_C3/P2_C016/P2_D1=0。
"""
import os
import re
_RE_SINGLE_LABEL = re.compile(r"^[A-Za-zØ∅φΦ⌀]$|^[一二三四五六七八九十]$|^[A-Z]$")

# ---------------------------------------------------------------- 开关

def _off(key, default="1"):
    return os.environ.get(key, default) not in ("0", "false", "False", "")


CFG = {
    "A6": _off("P2_A6"),
    "A7": _off("P2_A7"),
    "A8": _off("P2_A8"),
    "A9": _off("P2_A9"),
    "C2": _off("P2_C2"),
    "C3": _off("P2_C3"),
    "C016": _off("P2_C016"),
    "D1": _off("P2_D1"),
    # A9
    "A9_MIN_ASPECT": float(os.environ.get("P2_A9_ASPECT", "2.2")),
    "A9_MAX_W": float(os.environ.get("P2_A9_MAXW", "90")),
    # 重读不得改动已读出的数值语义（2026-12-10 `27/32.7`→`732.7` 事故闸）
    "A9_GUARD": _off("P2_A9_GUARD"),
    # A8
    "A8_MIN_GAP_PX": float(os.environ.get("P2_A8_GAP", "6")),
    # C2
    "C2_MIN_DRAWINGS": int(os.environ.get("P2_C2_MINDRAW", "100")),
    "C2_MAX_TEXT": int(os.environ.get("P2_C2_MAXTEXT", "20")),   # 2026-12-09：5 太紧——G68 L-1 有 10 个字符(标题栏)但 28687 条路径，同属字转曲线页
    "C2_EPS": float(os.environ.get("P2_C2_EPS", "6.0")),
    "C2_MIN_SAMPLES": int(os.environ.get("P2_C2_MINSAMP", "3")),
    "C2_MIN_SIDE": float(os.environ.get("P2_C2_MINSIDE", "4.0")),
    "C2_MAX_BOXES": int(os.environ.get("P2_C2_MAXBOX", "120")),
    "C2_DPI": int(os.environ.get("P2_C2_DPI", "300")),
    # A7
    "A7_MIN_RUN": int(os.environ.get("P2_A7_RUN", "3")),
    "FRAG_ZERO": _off("P2_FRAG_ZERO"),
    "FRAG_NUM": _off("P2_FRAG_NUM"),
    # D1
    "D1_CAP": float(os.environ.get("P2_D1_CAP", "0.85")),
}

_DIA = "ØφΦø∅⌀"

# ---------------------------------------------------------------- A6
# `10-3.5`：减号两边都是「裸数」（无 Ø/R/M/□、无公差），这是范围不是处数。
# `6-Ø7±0.1` / `4-M6` / `2-5.2±0.1` 右边带结构或公差 → 仍是处数，一行不动。
_RE_A6_RANGE = re.compile(r"^(\d{1,3})\s*[-—–－~～]\s*(\d{1,3}(?:\.\d+)?)$")


def is_range_not_count(text):
    """A6 判据：整串就是 `裸数-裸数` → 范围（True）；否则 None（不表态，交原 FSM）。"""
    if not CFG["A6"]:
        return None
    t = (text or "").strip()
    if any(ch in t for ch in _DIA + "RM□±+") or "×" in t or "x" in t.lower():
        return None
    m = _RE_A6_RANGE.match(t)
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    if a == b:
        return None                      # `5-5` 不像范围，别乱改
    return True


def split_count_leading(text):
    """A6 前置切分：`5 10-3.5`（三角编号 5 + 范围）→ (["10-3.5"], code="5")。

    只在「后半段确是裸数范围」时才切，避免动到 `12 6-Ø7±0.1` 这种真处数。
    返回 (candidates_list, code_or_None)；不需要切时返回 ([text], None)。
    """
    if not CFG["A6"]:
        return [text], None
    t = (text or "").strip()
    m = re.match(r"^(\d{1,2})\s{1,3}(\d{1,3}\s*[-—–－~～]\s*\d{1,3}(?:\.\d+)?)$", t)
    if m and int(m.group(1)) <= 60 and is_range_not_count(m.group(2)):
        return [m.group(2)], m.group(1)
    return [t], None


# ---------------------------------------------------------------- A7
# 箭头/引线被 OCR 读成同一数字连打：`222`、`3333`、`000`、`111`。
# 判废三条同时成立：纯数字连打 ≥3 位、同一字符重复、不是年份/件号形态。
_RE_REPEAT_RUN = re.compile(r"^(\d)\1{2,}$")
_RE_YEAR = re.compile(r"^(19|20)\d{2}$")


def is_repeat_run_noise(text):
    """A7：True=该判废（进噪声桶留痕，不进人工队列）。"""
    if not CFG["A7"]:
        return False
    t = (text or "").strip()
    if len(t) < CFG["A7_MIN_RUN"]:
        return False
    if not _RE_REPEAT_RUN.match(t):
        return False
    if _RE_YEAR.match(t):          # 2026 这种年份别杀
        return False
    return True


# ---------------------------------------------------------------- C3
# 碎渣：`称`、`OA`、`O A`、`⊥ ` 之类。放行底线跟仓库 _RE_CODE 一致：M6/R5/C1/∅5 不动，
# 标题栏常用词（数量/代号/材料/名称/备注/比例/日期/图号/页码…）不动。
_C3_KEEP_WORDS = set(
    "数量 代号 材料 名称 备注 比例 日期 图号 页次 页码 共 第 张 页 技术要求 视图 重量 "
    "设计 制图 审核 批准 工艺 标准化 标记 处数 分区 更改 文件号 签名 年月日 企业 阶段".split()
)
_RE_C3_LETTERS = re.compile(r"^[A-Za-z]{1,2}$")
_RE_C3_LETTER_SPACE = re.compile(r"^[A-Za-z]\s[A-Za-z]$")
_RE_C3_CODE = re.compile(r"^(?:[A-Za-z]{1,2}\d{1,3}|\d{1,2}[A-Za-z]{1,2})$")
_RE_C3_CJK = re.compile(r"[\u4e00-\u9fa5]")


def is_junk_fragment(text):
    """C3：True=没意义的碎渣，出队（记 reason）。只吃「1~2 个字母」和「单个无意义汉字」。"""
    if not CFG["C3"]:
        return False
    t = (text or "").strip()
    if not t or len(t) > 3:
        return False
    if any(ch.isdigit() for ch in t):        # 带数字的一律不碰（M6/∅5/0.5 归 grammar 管）
        return False
    if any(ch in t for ch in _DIA + "±+°#"):
        return False
    if _RE_C3_CODE.match(t):
        return False
    if t in _C3_KEEP_WORDS:
        return False
    cjk = _RE_C3_CJK.findall(t)
    if len(cjk) == 1 and len(t) <= 2:        # `称`、`、称`
        return True
    if _RE_C3_LETTERS.match(t) and len(t) == 2 and t.upper() in ("OA", "AO", "OO"):
        return True
    if _RE_C3_LETTER_SPACE.match(t) and t.upper().replace(" ", "") in ("OA", "AO", "OO"):
        return True
    return False


# ---------------------------------------------------------------- A8
# `10 15±0.3` = 两个尺寸被读成一条。判据（保守，宁可漏拆不可错拆）：
#   段1 是裸整数，段2 以 数字/Ø/R/M 开头且**自带公差或直径** → 拆。
# `10±0.1`（一段带公差）不拆；`M10×1.5`（有 ×）不拆；`4-Ø5 2-Ø3`（真两条）本来就是两条。
_RE_A8 = re.compile(r"^(\d{1,3})\s+((?:[%s]?)\d+(?:\.\d+)?\s*(?:±\s*\d+(?:\.\d+)?"
                    r"|[+＋]\s*\d+(?:\.\d+)?\s*[/／]?\s*[-−－]?\s*\d*(?:\.\d+)?))$" % _DIA)


def split_glued_dims(text):
    """A8：返回拆分后的 list（长度 1 表示没拆）。原串永远留在 `glued_from` 里备查。"""
    if not CFG["A8"]:
        return [text]
    t = (text or "").strip()
    if "±" not in t and "+" not in t and not any(ch in t for ch in _DIA):
        return [t]                       # 没结构可依，不拆（`10 15` 可能是真的一串序号）
    if "×" in t or "x" in t.lower() or "/" in t:
        return [t]
    m = _RE_A8.match(t)
    if not m:
        return [t]
    a, b = m.group(1).strip(), re.sub(r"\s+", "", m.group(2))
    if not b:
        return [t]
    return [a, b]


# ---------------------------------------------------------------- D1
# `1650.6` vs `650.6`：图上真值是 650.6，多出来的首位 1 是引线/三角序号污染。
# 只在「同页已有 650.6 一类的短读、且长读恰好多一位前缀」时选短的，并压置信度、留痕。
def pick_digit_prefix_ambiguous(cands, short_pref=None):
    """cands: [(text, conf)] → (picked_text, conf, note)；不适用返回 (None, None, None)。"""
    if not CFG["D1"] or not cands:
        return None, None, None
    txts = [c[0] for c in cands]
    if short_pref is None:
        return None, None, None
    sp = str(short_pref).strip()
    for t, c in cands:
        if t == sp and any(o != sp and o.endswith(sp) and len(o) == len(sp) + 1 for o in txts):
            return sp, min(c if c is not None else 1.0, CFG["D1_CAP"]), "P2_D1_选短读:%s(长读并存留痕)" % sp
    return None, None, None


# ---------------------------------------------------------------- C016 收紧（只收紧）
_RE_PARTNO_ALNUM = re.compile(r"^[0-9]{2,}[A-Za-z][0-9A-Za-z\-]{2,}$")   # 26111A00262-01
_RE_PARTNO_DIGITS = re.compile(r"^\d{5,}$")                                # 26111 这种截断位
_RE_PARTNO_MIXED = re.compile(r"^[0-9A-Za-z]{2,}-[0-9]{2,}$")              # 26111A00262-0101 尾段


def is_part_number_token(text):
    """C016：这串是不是「零件号/图号」而不是尺寸。crosscheck._struct_usable 里加一道，
    命中就不许拿去给尺寸读数佐证。**只在原判据之上多拦，不放行任何新条目。**"""
    if not CFG["C016"]:
        return False
    t = (text or "").strip().replace(" ", "")
    if not t:
        return False
    if _RE_PARTNO_DIGITS.match(t):
        return True
    if _RE_PARTNO_ALNUM.match(t) and sum(ch.isdigit() for ch in t) >= 4:
        return True
    if _RE_PARTNO_MIXED.match(t) and sum(ch.isdigit() for ch in t) >= 5:
        return True
    return False


# ---------------------------------------------------------------- A9 竖排
def is_vertical_box(bbox, min_aspect=None, max_w=None):
    """窄高框 = 竖排候选。bbox 为 [x0,y0,x1,y1]（显示坐标系）。"""
    if not CFG["A9"]:
        return False
    if not bbox or len(bbox) < 4:
        return False
    w = float(bbox[2]) - float(bbox[0])
    h = float(bbox[3]) - float(bbox[1])
    if w <= 0 or h <= 0:
        return False
    min_aspect = CFG["A9_MIN_ASPECT"] if min_aspect is None else min_aspect
    max_w = CFG["A9_MAX_W"] if max_w is None else max_w
    return (h / w) >= min_aspect and w <= max_w


def vertical_run(text):
    """把竖排 OCR 串里被拆散的行接起来（`176-\n07±0.1` → `176-07±0.1`）。
    **只接不猜**：不动任何一个字符。
    """
    if not text:
        return ""
    return re.sub(r"\s*\n\s*", "", str(text)).strip()


def re_read_vertical(page_pil, bbox, engine, pad=5, rotate=-90):
    """A9 真正的重读：裁 → 转 → 交 engine。失败返回 (None, reason)，上层只标记不猜数。"""
    if not CFG["A9"] or engine is None or page_pil is None:
        return None, "A9_NO_ENGINE"
    try:
        x0, y0, x1, y1 = [int(v) for v in bbox]
        W, H = page_pil.size
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(W, x1 + pad), min(H, y1 + pad)
        if x1 <= x0 or y1 <= y0:
            return None, "A9_BAD_BOX"
        crop = page_pil.crop((x0, y0, x1, y1)).rotate(rotate, expand=True, fillcolor=(255, 255, 255))
        txt = engine.recognize(crop)
        txt = vertical_run(txt)
        return (txt or None), ("A9_OK" if txt else "A9_EMPTY")
    except Exception as e:                                    # noqa: BLE001
        return None, "A9_ERR:%s" % type(e).__name__


def _numeric_sig(text):
    """一条读数的「数值语义签名」字典；解析不出给 None。

    用 `annot_grammar.parse` + `legal` 取**结构值**，因为：
      · `27/32.7±0.2` 与 `32.7±0.2` 签名相同（只差容器序号 `27/`）→ A9 去污染应放行；
      · `27/32.7±0.2` 与 `732.7±0.2` 签名不同（名义值 32.7 vs 732.7）→ 必须拒收。

    字段：nom 名义值 / count 处数 / frac 分数规格 / tol 公差（None=没读到公差）。
    """
    s = (text or "").strip()
    if not s:
        return None
    try:
        import annot_grammar as _ag
        p = _ag.parse(s)
        ok, _why = _ag.legal(p)
        if not ok:
            return None
        t = p.get("tol") or {}
        if t.get("mode") == "sym":
            tol = ("sym", t.get("sym"))
        elif t.get("mode") == "asym":
            tol = ("asym", t.get("up"), t.get("down"))
        elif t.get("mode") == "one":
            tol = ("one", t.get("up"), t.get("down"))
        else:
            tol = None
        return {"nom": p.get("nominal"), "count": p.get("count"),
                "frac": p.get("frac"), "tol": tol}
    except Exception:                                          # noqa: BLE001
        return None


def _junk_variant(a, b):
    """a、b 是不是「同一个数，只是头/尾黏了垃圾」（`17.3101` ↔ `17.3`）。

    为什么不能只比相等（2026-12-10 实测，两条都要能过）：
      · M50 竖排 `27/32.7±0.2` 重读成 `732.7±0.2` —— 32.7 与 732.7 **互不为前缀** → 换数，必须拒；
      · L97 竖排 `17.3101` 重读成 `17.3±0.1` —— `17.3101` 以 `17.3` 开头 → 是去垃圾，必须放行。
    只比相等的话，第二条会被误拒：L97 因此标注待人工 +8（原本 2/2 一致的条目被打成单源）。
    """
    if a is None or b is None:
        return False
    try:
        sa, sb = "%g" % float(a), "%g" % float(b)
    except (TypeError, ValueError):
        return False
    if sa == sb:
        return True
    return sa.startswith(sb) or sb.startswith(sa)


def a9_destructive(old_text, new_text):
    """A9 重读是否**换了数**（而不是把同一个数读干净）。返回 (是否破坏, 原因码)。

    事故（2026-12-10 M50 全批复跑实测，golden 100% → 91%）：
      · 竖排 `27/32.7±0.2` 被重读成 `732.7±0.2` —— `/` 前一位被吃掉，名义值 32.7 → 732.7；
      · 竖排 `3/4-5.2±0.1` 被重读成 `34-5.2±0.1` —— 处数 4 → 34。
    更糟的是重读用的是**同一个 L3 适配器**，两家引擎各自被覆盖成同一串，
    交叉校验于是看到"2/2 一致"直采 —— 把独立性抹掉换来的假一致。

    判据（宁漏不误杀，对齐模块纪律 1「不猜数」）：
      · 原读数解析得出、重读解析不出            → 拒收 `A9_NEW_ILLEGAL`
      · 名义值 / 处数变成**另一个数**（互不为前缀） → 拒收 `A9_NUMERIC_CHANGED`
      · 分数规格变了                            → 拒收 `A9_NUMERIC_CHANGED`
      · 原读数带公差、重读把公差丢了或改了      → 拒收 `A9_TOL_CHANGED`
      · 符号（Ø/R/□）、容器序号变化、去尾部垃圾、**新增**公差 → **放行**
        （`27/32.7±0.2`→`32.7±0.2`、`17.3101`→`17.3±0.1`、`5.2±0.1`→`Ø5.2±0.1`）
    """
    o = _numeric_sig(old_text)
    if o is None:
        return False, ""                      # 原本就读不出来 → 让重读去救
    n = _numeric_sig(new_text)
    if n is None:
        return True, "A9_NEW_ILLEGAL"
    for k in ("nom", "count"):
        if o[k] != n[k] and not _junk_variant(o[k], n[k]):
            return True, "A9_NUMERIC_CHANGED"
    if o["frac"] != n["frac"]:
        return True, "A9_NUMERIC_CHANGED"
    if o["tol"] is not None and n["tol"] != o["tol"]:
        return True, "A9_TOL_CHANGED"
    return False, ""


def enhance_vertical_tokens(tokens, page_pil, engine, log=None):
    """对 token 列表做 A9：竖排的重读并替换，读不动就打 `p2_vertical_unresolved`。
    tokens: [{"text","bbox","source",...}]，原地改并返回同一个 list（不改已 ok 的非竖排项）。

    2026-12-10 起多一道闸：重读结果要先过 `a9_destructive`。会改动已读出的数值语义的
    重读一律**拒收并留痕**（`p2_vertical_keep_original` 带原/新两串与原因码），
    原读数照旧参与投票 —— 拒收不等于丢条目，最坏是这条落进冲突/单源进人工队列。
    """
    if not CFG["A9"]:
        return tokens
    for tk in tokens:
        if not is_vertical_box(tk.get("bbox")):
            continue
        tk["p2_vertical"] = True
        _old = tk.get("text")
        new, why = re_read_vertical(page_pil, tk.get("bbox"), engine)
        if new:
            _bad, _rc = (a9_destructive(_old, new) if CFG["A9_GUARD"] else (False, ""))
            if _bad:
                tk["p2_vertical_keep_original"] = {"old": _old, "reread": new, "reason": _rc}
                if log:
                    log("A9 拒收重读 bbox=%s %r -> %r（%s）"
                        % (tk.get("bbox"), _old, new, _rc))
                continue
            tk["p2_vertical_from"] = _old
            tk["text"] = new
            tk["p2_vertical_why"] = why
            tk["source"] = (tk.get("source") or "") + "+p2_a9_reread"
        else:
            tk["p2_vertical_unresolved"] = why      # 不猜数，留给人/下一步定向裁图
        if log:
            log("A9 vertical bbox=%s %s -> %s" % (tk.get("bbox"), tk.get("p2_vertical_from"), why))
    return tokens


# ---------------------------------------------------------------- C2 矢量文字（PDF 字转线）
def probe_outlined_pages(path, min_drawings=None, max_text=None):
    """C2 探针：找出 PDF 里「文字层几乎空、矢量对象一大堆」的页（=G68 那种字转成线）。

    返回 {"outlined":[页码...], "pages":[{page,chars,drawings,cls}], "error":None}
    打不开/异常 → outlined=[] + error，**调用方保持原路由**（fail-open，跟 l0_vector 同纪律）。
    """
    out = {"outlined": [], "pages": [], "error": None}
    if not CFG["C2"]:
        return out
    min_drawings = CFG["C2_MIN_DRAWINGS"] if min_drawings is None else min_drawings
    max_text = CFG["C2_MAX_TEXT"] if max_text is None else max_text
    try:
        import pymupdf
    except Exception as e:                                     # noqa: BLE001
        out["error"] = "no_pymupdf:%s" % e
        return out
    try:
        doc = pymupdf.open(path)
        for i, page in enumerate(doc):
            try:
                chars = len("".join((page.get_text() or "").split()))
                dr = len(page.get_drawings())
            except Exception as e:                             # noqa: BLE001
                out["error"] = "page%d:%s" % (i + 1, type(e).__name__)
                continue
            cls = "outlined" if (chars <= max_text and dr >= min_drawings) else "ok"
            out["pages"].append({"page": i + 1, "chars": chars, "drawings": dr, "cls": cls})
            if cls == "outlined":
                out["outlined"].append(i + 1)
        doc.close()
    except Exception as e:                                     # noqa: BLE001
        out["error"] = "%s:%s" % (type(e).__name__, e)
        out["outlined"] = []
    return out


def cluster_paths_to_boxes(path, page_no, eps=None, min_samples=None, min_side=None,
                           max_boxes=None):
    """把一页里零散的矢量线聚成「标注框」候选（DBSCAN on 路径端点）。

    page_no 为 1-based。返回 [[x0,y0,x1,y1], ...]（显示坐标系，与 pdf_channel 同口径）。
     sklearn 不在 → 返回 [] + 不报错（调用方落到原 L0_RENDER，绝不因此中断）。
    """
    if not CFG["C2"]:
        return []
    eps = CFG["C2_EPS"] if eps is None else eps
    min_samples = CFG["C2_MIN_SAMPLES"] if min_samples is None else min_samples
    min_side = CFG["C2_MIN_SIDE"] if min_side is None else min_side
    max_boxes = CFG["C2_MAX_BOXES"] if max_boxes is None else max_boxes
    try:
        import pymupdf
        import numpy as np
        from sklearn.cluster import DBSCAN
    except Exception:                                          # noqa: BLE001
        return []
    try:
        doc = pymupdf.open(path)
        page = doc[page_no - 1]
        rot = page.rotation or 0
        mat = page.rotation_matrix if rot else None
        pts = []

        def _add(q):
            """类型安全取点：Point→xy；Quad→四角+rect；Rect→两角；其他跳过。"""
            if q is None:
                return
            if hasattr(q, "x") and hasattr(q, "y"):
                pts.append((q.x, q.y))
                return
            if hasattr(q, "tl") and hasattr(q, "br"):
                for _a in ("tl", "tr", "bl", "br"):
                    _p = getattr(q, _a, None)
                    if _p is not None and hasattr(_p, "x"):
                        pts.append((_p.x, _p.y))
                return
            if hasattr(q, "x0") and hasattr(q, "y1"):
                pts.append((q.x0, q.y0)); pts.append((q.x1, q.y1))

        for d in page.get_drawings():
            for it in d.get("items", ()):
                # 2026-12-09 修：G68 L-2 全是 ("qu", Quad)，旧代码不认 → AttributeError。
                for _el in it[1:]:
                    _add(_el)
        doc.close()
        if len(pts) < min_samples:
            return []
        arr = np.asarray(pts, dtype=float)
        if mat is not None:                                   # 换到显示坐标系（同 pdf_channel）
            m = pymupdf.Matrix(mat)
            arr = np.asarray([(pymupdf.Point(x, y) * m).x for x, y in
                              [(a, b) for a, b in arr]]) if False else arr
            # pymupdf Matrix 作用于 Point；逐点变换保持可读
            arr = np.asarray([[ (pymupdf.Point(x, y) * mat).x, (pymupdf.Point(x, y) * mat).y]
                              for x, y in arr], dtype=float)
        lab = DBSCAN(eps=eps, min_samples=min_samples).fit(arr).labels_
        boxes = []
        for l in set(lab):
            if l == -1:
                continue
            c = arr[lab == l]
            x0, y0, x1, y1 = (float(c[:, 0].min()), float(c[:, 1].min()),
                              float(c[:, 0].max()), float(c[:, 1].max()))
            if (x1 - x0) >= min_side and (y1 - y0) >= min_side:
                boxes.append([round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)])
        # 大框套小框时留小框（标注字多在里层），按面积升序截断
        boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        return boxes[:max_boxes]
    except Exception:                                          # noqa: BLE001
        return []


def render_box(path, page_no, bbox, dpi=None, pad=2):
    """C2：把候选框按 dpi 渲染成 PIL 图，交给 OCR/VLM。失败返回 (None, reason)。"""
    dpi = CFG["C2_DPI"] if dpi is None else dpi
    try:
        import pymupdf
        from PIL import Image
    except Exception as e:                                    # noqa: BLE001
        return None, "C2_NO_DEP:%s" % e
    try:
        doc = pymupdf.open(path)
        page = doc[page_no - 1]
        x0, y0, x1, y1 = bbox
        clip = pymupdf.Rect(max(0, x0 - pad), max(0, y0 - pad), x1 + pad, y1 + pad)
        pix = page.get_pixmap(dpi=dpi, clip=clip)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        doc.close()
        return img, "C2_OK"
    except Exception as e:                                    # noqa: BLE001
        return None, "C2_ERR:%s" % type(e).__name__


def bbox_pt_to_px(bbox, dpi=None):
    """PDF pt 框 → page_px@dpi（与 pdf_channel 同口径）。

    2026-12-11 轮次 16 修：C2 的聚类框来自 `page.get_drawings()`，坐标是 **pt**；
    而 OCR 引擎（paddle_l1 / hunyuan_l2）的 bbox 是 **page_px@300**。
    两者相差 dpi/72 = 4.17 倍，但 `crosscheck._cluster` 把它们放在同一空间比 IoU ——
    pt 框永远碰不到 px 框，于是 **p2_vector 的每条都独立成簇、全部判 SINGLE（C001）**。
    它本来可以是第二/第三票。

    G68 L-2 p1 离线模拟（转 ×300/72 后重新聚类）：
        cluster 数 160 → 124（-36）；单家簇 112 → 70（-42）；多家簇 48 → 54
        `583±0.3` / `482.4±0.3` / `385±0.3` / `289±0.3` / `15.7±0.3` 全部变成三家一致

    零框（无位置锚）原样返回：下游靠 `has_pos=False` 识别，不许被乘法改成非零。
    """
    if not bbox or len(bbox) != 4:
        return list(bbox or [])
    try:
        vals = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return list(bbox)
    if all(abs(v) < 1e-9 for v in vals):
        return [0.0, 0.0, 0.0, 0.0]
    z = (CFG["C2_DPI"] if dpi is None else dpi) / 72.0
    return [round(v * z, 2) for v in vals]


def recover_vector_text(path, page_no, engine, boxes=None, log=None):
    """C2 主入口：字转线的页 → 聚类 → 逐框渲染 → engine 读 → 标准 token 列表。

    返回的 token 形如 {"text","bbox","page","source":"vector_cluster"}，可直接并进
    pdf_channel.extract_text_tokens 的结果。读不出的框不计入，只在 log 里留 unresolved 数。
    """
    toks, unresolved = [], 0
    if not CFG["C2"] or engine is None:
        return toks, {"why": "C2_OFF_OR_NO_ENGINE", "unresolved": 0}
    boxes = cluster_paths_to_boxes(path, page_no) if boxes is None else boxes
    for b in boxes:
        img, why = render_box(path, page_no, b)
        if img is None:
            unresolved += 1
            continue
        # A9 与 C2 叠加：竖排框先转正在读
        if is_vertical_box(b):
            img = img.rotate(-90, expand=True, fillcolor=(255, 255, 255))
        try:
            txt = vertical_run(engine.recognize(img))
        except Exception:                                      # noqa: BLE001
            txt = ""
        if txt:
            toks.append({"text": txt,
                         # bbox 统一换成 page_px@C2_DPI，与 OCR 引擎同空间（否则永远聚不到一起）
                         "bbox": bbox_pt_to_px(b),
                         # 原始 pt 框留一份：溯源用，也供"确实是竖排"的复核
                         "bbox_pt": [float(v) for v in b],
                         "page": page_no,
                         "source": "vector_cluster",
                         # 竖排判定用**原始 pt**：宽高比与单位无关，但先转换再判容易把
                         # 阈值（w<=90 之类）套错空间
                         "p2_vertical": is_vertical_box(b)})
        else:
            unresolved += 1
    info = {"why": "C2_OK", "boxes": len(boxes), "unresolved": unresolved}
    if log:
        log("C2 p%d boxes=%d got=%d unresolved=%d" % (page_no, len(boxes), len(toks), unresolved))
    return toks, info


# ---------------------------------------------------------------- 统一入口（给 repair / crosscheck 调）
def screen_token(text, existing_plausible=None):
    """A7 + C3 的一道闸。返回 None 表示放行（交原逻辑），否则返回 (kind, reason) 判废。

    `existing_plausible` 是 repair.plausibility 原本就判 True 的短路位：
    原本判「尺寸/编号/日期」的，**A7/C3 不许把它们翻掉**（只收紧原判废的那堆）。
    """
    if existing_plausible and existing_plausible in ("尺寸", "编号", "日期"):
        # 唯一例外：A7 的纯数字连打连 _RE_DIM 都过得了（'222' 是合法尺寸形态），这里要拦
        if is_repeat_run_noise(text):
            return "箭头碎片", "P2_A7_重复数字连打:%s" % (text or "").strip()
        return None
    if is_repeat_run_noise(text):
        return "箭头碎片", "P2_A7_重复数字连打:%s" % (text or "").strip()
    if is_junk_fragment(text):
        return "OCR碎渣", "P2_C3_无意义碎片:%s" % (text or "").strip()
    return None


def audit_text(text):
    """A6/A8 的一道闸：返回 {"range":..., "split":[...]}，供 annot_grammar / 调用方取用。"""
    return {
        "is_range": is_range_not_count(text),
        "split": split_glued_dims(text),
    }


def selfcheck():
    """内置用例（跟全景表逐条对应；本机跑 `python -m src.p2_hardspots`）。"""
    ok, bad = [], []

    def chk(name, cond):
        (ok if cond else bad).append(name)

    # A6
    chk("A6 范围", is_range_not_count("10-3.5") is True)
    chk("A6 范围~", is_range_not_count("6~15") is True)
    chk("A6 处数Ø放行", is_range_not_count("6-Ø7±0.1") is None)
    chk("A6 处数M放行", is_range_not_count("4-M6") is None)
    chk("A6 带公差放行", is_range_not_count("2-5.2±0.1") is None)
    c, code = split_count_leading("12 10-3.5")
    chk("A6 切编号", c == ["10-3.5"] and code == "12")
    chk("A6 真处数不切", split_count_leading("12 6-Ø7±0.1")[1] is None)
    # A7
    chk("A7 222", is_repeat_run_noise("222") is True)
    chk("A7 3333", is_repeat_run_noise("3333") is True)
    chk("A7 2026放行", is_repeat_run_noise("2026") is False)
    chk("A7 5.2放行", is_repeat_run_noise("5.2") is False)
    # A8
    chk("A8 粘连拆", split_glued_dims("10 15±0.3") == ["10", "15±0.3"])
    chk("A8 单值不拆", split_glued_dims("10±0.1") == ["10±0.1"])
    chk("A8 裸数不拆", split_glued_dims("10 15") == ["10 15"])
    chk("A8 螺纹不拆", split_glued_dims("M10×1.5") == ["M10×1.5"])
    # C3
    chk("C3 称", is_junk_fragment("称") is True)
    chk("C3 OA", is_junk_fragment("OA") is True)
    chk("C3 O A", is_junk_fragment("O A") is True)
    chk("C3 M6放行", is_junk_fragment("M6") is False)
    chk("C3 ∅5放行", is_junk_fragment("∅5") is False)
    chk("C3 数量放行", is_junk_fragment("数量") is False)
    chk("C3 代号放行", is_junk_fragment("代号") is False)
    # C016
    chk("C016 件号", is_part_number_token("26111A00262-01") is True)
    chk("C016 截断位", is_part_number_token("26111") is True)
    chk("C016 尺寸放行", is_part_number_token("650.6") is False)
    chk("C016 尺寸放行2", is_part_number_token("6-Ø7") is False)
    # D1
    t, c, n = pick_digit_prefix_ambiguous([("1650.6", 1.0), ("650.6", 0.99)], short_pref="650.6")
    chk("D1 选短读", t == "650.6" and c <= 0.85 and bool(n))
    # A9
    chk("A9 竖框", is_vertical_box([100, 100, 118, 320]) is True)
    chk("A9 横框放行", is_vertical_box([100, 100, 300, 118]) is False)
    chk("A9 接行", vertical_run("176-\n07±0.1") == "176-07±0.1")
    # 闸
    chk("闸 A7", screen_token("222", "尺寸")[0] == "箭头碎片")
    chk("闸 C3", screen_token("称", None)[0] == "OCR碎渣")
    chk("闸 放行M6", screen_token("M6", "编号") is None)
    return ok, bad


if __name__ == "__main__":
    o, b = selfcheck()
    print("\n".join("  PASS %s" % x for x in o))
    for x in b:
        print("  FAIL %s" % x)
    print("p2_hardspots selfcheck: %d passed, %d failed" % (len(o), len(b)))



# ---------------------------------------------------------------- 融合后统一清洗

_RE_BARE_RANGE = re.compile(r"^\s*(\d{1,3})\s*[-－−]\s*(\d{1,3}\.\d+)\s*$")

_RE_BARE_ZERO = re.compile(r"^0{1,2}\.?0?$")      # 0 / 00 / 0. / 0.0
_RE_ONE_DIGIT = re.compile(r"^\d$")


def _bbox_inside(inner, outer, tol=2.0):
    """inner 是否被 outer 完全包含（容差 2px，OCR 框有细微差）。"""
    try:
        return (inner[0] >= outer[0] - tol and inner[1] >= outer[1] - tol
                and inner[2] <= outer[2] + tol and inner[3] <= outer[3] + tol)
    except (TypeError, IndexError):
        return False


def sweep_items(items, log=None):
    """融合后一次清洗，返回 (kept, dropped)。

    与 repair.plausibility 的分工：那边是**单 token 形态闸**（进融合前），
    这里是**契约项闸**（融合后），能改 dimension.mode 也能整项出队。

    - p2_dropped 标记（C3 在文本层阶段打的）→ 出队
    - 同数字连打（A7）→ 出队（兜底，repair 层已拦）
    - 裸整数-裸小数（A6）且契约判成 plain/none → 改 range；
      nominal 取**左端**（与 _RE_RANGE 一致），左右颠倒标 p2_a6_desc
    """
    kept, dropped = [], []
    for it in items:
        if not isinstance(it, dict):
            kept.append(it)
            continue
        if it.get("p2_dropped"):
            dropped.append(it)
            continue
        tok = (it.get("token") or "").strip()
        if CFG.get("A7", True) and is_repeat_run_noise(tok):
            dropped.append(it)
            continue
        # ---- 裸零：`0` 被读成尺寸（尺寸线端点）。只判 bbox 短边 <25px 的，
        #      大 bbox 的零可能是真标注，留着交人工。----
        if CFG.get("FRAG_ZERO", True) and _RE_BARE_ZERO.match(tok):
            b = it.get("bbox") or [0, 0, 0, 0]
            if 0 <= (b[2] - b[0]) < 25 and 0 <= (b[3] - b[1]) < 25:
                dropped.append(dict(it, p2_drop_reason="BARE_ZERO"))
                continue

        # ---- 单数字真碎片：同页 + bbox 被完全包含 + 文本包含该数字（三个都满足）。
        #      38 条独立单数字是真尺寸，只靠 token 形态判废会误杀。----
        if CFG.get("FRAG_NUM", True) and _RE_ONE_DIGIT.match(tok):
            b = it.get("bbox") or [0, 0, 0, 0]
            _host = None
            for _o in items:
                if _o is it or not isinstance(_o, dict):
                    continue
                if _o.get("page") != it.get("page"):
                    continue
                _ot = (_o.get("token") or "")
                if tok not in _ot or len(_ot.strip()) <= 1:
                    continue
                if _bbox_inside(b, _o.get("bbox") or [0, 0, 0, 0]):
                    _host = _ot
                    break
            if _host:
                dropped.append(dict(it, p2_drop_reason="NUM_FRAGMENT_OF:%s" % _host[:24]))
                continue

        if CFG.get("A8", True):
            _sp = split_glued_dims(tok)
            if len(_sp) > 1:
                # `10 15±0.3` → 两条。RENDER_ONLY 页不进 read_text_layer，
                # 原实现只挂在那里对 G68 无效，所以这里也拆一次。
                _base = dict(it)
                _base["token"] = _sp[0]
                _base["p2_glued_from"] = tok
                kept.append(_split_item(_base, _sp[0], tail=False))
                for _tail in _sp[1:]:
                    _nt = dict(_base)
                    _nt["token"] = _tail
                    _nt["p2_glued_tail"] = 1
                    kept.append(_split_item(_nt, _tail, tail=True))
                if log:
                    log("[P2-A8] %s → %s" % (tok, _sp))
                continue
        if CFG.get("A6", True):
            m = _RE_BARE_RANGE.match(tok)
            dim = it.get("dimension")
            if m and isinstance(dim, dict) and dim.get("mode") in ("plain", "none", None):
                a, b = m.group(1), m.group(2)
                it = dict(it)
                d2 = dict(dim)
                d2["mode"] = "range"
                d2["nominal"] = a
                d2["upper"] = b
                d2["lower"] = a
                d2["p2_a6"] = "range_bare_decimal"
                it["dimension"] = d2
                if float(a) > float(b):
                    it["p2_a6_desc"] = 1
                if log:
                    log("[P2-A6] %s → range(%s~%s)%s" % (
                        tok, a, b, " ⚠左右颠倒" if it.get("p2_a6_desc") else ""))
        kept.append(it)
    if log and dropped:
        log("[P2-SWEEP] 出队 %d 条（C3 碎渣/A7 连打）" % len(dropped))
    return kept, dropped

def _split_item(it, token, tail=False):
    """A8 拆出的新条：重解析 dimension（值必须对），status 沿用原条（保守，仍走人工）。"""
    try:
        import output_contract as _oc
        it["dimension"] = _oc.parse_dimension(token)
    except Exception:                                          # noqa: BLE001
        pass
    if tail:
        it["note"] = ((it.get("note") or "") + "｜A8粘连拆分尾段").strip("｜")
    return it
