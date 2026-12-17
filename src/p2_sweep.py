# -*- coding: utf-8 -*-
"""p2_sweep.py — 融合后统一清洗（sweep_items），从 p2_hardspots 拆出。

调用方：scripts/chain.py（L4 之前清洗契约项）。函数体与拆分前逐字一致。
复用 p2_noise 的 A7 判据与 p2_grammar 的 A8 拆分；只依赖纯规则模块 + p2_config，
不 import 通道 / 路由 / 引擎。output_contract 在拆分尺寸时延迟 import（契约层）。
"""
import re

from p2_config import CFG
from p2_noise import is_repeat_run_noise
from p2_grammar import split_glued_dims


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
