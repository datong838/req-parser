# -*- coding: utf-8 -*-
"""p2_vertical.py — 竖排重读规则（A9），从 p2_hardspots 拆出。

调用方：render_channel.read_page、vector_curve（is_vertical_box/vertical_run）。
函数体与拆分前逐字一致。只依赖 p2_config；数值签名在运行时延迟 import
annot_grammar（纯语法规则层，非通道），不 import 渲染/矢量通道、路由或引擎原语。
"""
import re

from p2_config import CFG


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
