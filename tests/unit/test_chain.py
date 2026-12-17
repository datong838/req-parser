# -*- coding: utf-8 -*-
"""test_chain.py — 业务链路里两个"最容易错且不用 GPU 就能测"的点。

1. 坐标换算：PDF 文本层是 pt，L1/L2 是 300dpi 像素；不换算就聚不到一起。
2. 交付闸门：弃权通道的 length 不该拦交付；真截断必须拦。
"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import chain  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# 1) 坐标换算：841.9pt（A4 横）→ 3508px @300dpi
w = chain.scale_bbox([0, 0, 841.9, 595.3], 300)[2]
check("pt→px 换算正确（841.9pt→3508px）", abs(w - 3508) < 2, str(w))
check("scale_bbox 保持 4 个分量", len(chain.scale_bbox([1, 2, 3, 4], 300)) == 4)

# 2) 闸门：正常收尾 → 无阻断
ok = {"pdf_text": {"finish": "stop"}, "hunyuan_l2": {"finish": "stop"},
      "teleocr_l3": {"finish": "stop", "truncated_zones": []}}
check("全 stop 可交付", chain.gate_finish(ok) == [], str(chain.gate_finish(ok)))

# 3) 闸门：弃权通道的 length 不拦（弃权本来就不进三票）
abst = {"pdf_text": {"finish": "stop"},
        "hunyuan_l2": {"finish": "length", "abstain": "degenerate"},
        "teleocr_l3": {"finish": "stop"}}
check("弃权通道的 length 不拦交付", chain.gate_finish(abst) == [],
      str(chain.gate_finish(abst)))

# 4) 闸门：非弃权的 length 必须拦（fail-closed，不给半份契约）
trunc = {"paddle_l1": {"finish": "stop"},
         "hunyuan_l2": {"finish": "length"},
         "teleocr_l3": {"finish": "stop"}}
b = chain.gate_finish(trunc)
check("真截断必须拦", b == ["hunyuan_l2:length"], str(b))

# 5) 闸门：L3 有区被截断且未弃权 → 拦
l3tr = {"pdf_text": {"finish": "stop"},
        "teleocr_l3": {"finish": "stop", "truncated_zones": ["notes"]}}
b = chain.gate_finish(l3tr)
check("L3 分区截断必须拦", b == ["l3:notes:length"], str(b))

# 6) 全部通道弃权时，不因"没有 finish"而误放行（由 no_evidence 兜底，此处只保证不抛）
allab = {"hunyuan_l2": {"finish": "length", "abstain": "degenerate"},
         "teleocr_l3": {"finish": "stop", "truncated_zones": []}}
check("全弃权时闸门不报错", chain.gate_finish(allab) == [], str(chain.gate_finish(allab)))


# 7) 通道处置：退化优先于截断；截断=整通道弃权
check("退化判 degenerate", chain.channel_disposition("length", degenerate=True) == "degenerate")
check("stop 可用", chain.channel_disposition("stop") is None)
check("非退化截断判 truncated", chain.channel_disposition("length") == "truncated")
check("散文判 prose", chain.channel_disposition("stop", prose=True) == "prose")
check("退化且 stop 也不可用",
      chain.channel_disposition("stop", degenerate=True) == "degenerate")


# 8) 表格计数：契约 counts 与 extra.tables 的唯一口径（RP-02 链路冒烟）
tc = chain.table_counts([{"usable": True}, {"usable": False}, {}])
check("表格计数：区数/可用数", tc == {"table_zones": 3, "table_usable": 1}, str(tc))
check("表格计数：空列表 → 0/0",
      chain.table_counts([]) == {"table_zones": 0, "table_usable": 0})
check("表格计数：None → 0/0（不因缺表抛异常）",
      chain.table_counts(None) == {"table_zones": 0, "table_usable": 0})
check("表格计数：usable 必须是 True 才算（真值不算）",
      chain.table_counts([{"usable": 1}])["table_usable"] == 0)



# ---------------------------------------------------------------- 跨页去重误并（轮次 28）
# 事故：`mark_cross_page_repeats` 用 `normalize.compare_key` 分组，而对**含数字**的文本
# `compare_key` 只返回数值元组、**丢掉所有文字**。实测 90 条 repeat_of 里 35 条的 head
# 与 follow 原文完全不同：
#   '缩放：1:2'     key ('1','2')  ← '定位孔B、C1-C2'      key ('1','2')
#   '腰孔D1-D7'     key ('1','7')  ← '腰孔B1-B7'           key ('1','7')   ← 不同孔！
#   '卡接孔…c…共7处' key ('7',)    ← '安装孔…e…共7处'      key ('7',)      ← 不同孔！
# 这些 follow 被 rv=False 静默带走，永远不会被单独核。

def _mk(tok, dom="text", rv=True, page=1):
    _mk.n += 1          # id 必须唯一，否则断言「并到首条」会恒真（假绿）
    return {"token": tok, "domain": dom, "review_required": rv, "page": page,
            "id": "I%04d" % _mk.n, "bbox": [0, 0, 10, 10]}


_mk.n = 100

# 1) 真重复（只差空白/标点）必须仍然合并
_items = [_mk("Scale:1:6"), _mk("Scale: 1:6")]
chain.mark_cross_page_repeats(_items)
check("[C1] 只差空白的重复仍合并", _items[1].get("repeat_of") == _items[0]["id"],
      _items[1].get("repeat_of"))
check("[C1] follow 不占队列", _items[1]["review_required"] is False)

# 2) 语义完全不同的不许合并
for _a, _b, _why in [("缩放：  1:2", "定位孔B、C1-C2", "数值键相同但文字无关"),
                     ("腰孔D1-D7", "腰孔B1-B7", "不同孔位"),
                     ("卡接孔，标记为c’，共7处", "安装孔，标记为e’，共7处", "不同孔/不同标记"),
                     ("详图C缩放: 1:1", "详图B缩放:1:1", "不同详图"),
                     ("12、测试要求", "内，硬度≥12°", "不同语义")]:
    _its = [_mk(_a), _mk(_b)]
    chain.mark_cross_page_repeats(_its)
    check("[C2] 不合并：%s" % _why, _its[1].get("repeat_of") is None,
          _its[1].get("repeat_of"))
    check("[C2] 各自保留占队列：%s" % _why, _its[1]["review_required"] is True)

# 3) 前缀/后缀差异仍算重复（截断读法）
_items = [_mk("Code:DP26111A00262-01"), _mk("Item Code:DP26111A00262-01")]
chain.mark_cross_page_repeats(_items)
check("[C3] 前缀差异仍合并", _items[1].get("repeat_of") == _items[0]["id"])

# 4) 同 key 但文本不同 → 各自成组，后续真正相同的仍能并到自己的组
_items = [_mk("腰孔B1-B7"), _mk("腰孔D1-D7"), _mk("腰孔B1-B7")]   # 同页也算
chain.mark_cross_page_repeats(_items)
check("[C4] 不同孔自成组", _items[1].get("repeat_of") is None, _items[1].get("repeat_of"))
check("[C4] 三条 id 互不相同",
      len({x["id"] for x in _items}) == 3, [x["id"] for x in _items])
check("[C4] 相同孔仍并到首条", _items[2].get("repeat_of") == _items[0]["id"],
      _items[2].get("repeat_of"))


# ===== 后处理顺序契约（2026-12-17 第3项：finalize_page 从 run 拆出后固化次序）=====
# finalize_page 有 20+ 个共享后处理步骤，彼此顺序敏感（如 coord 必须在 cell/prim
# 之后、fuse 必须在 coord 之后、sweep/B1 必须在 fuse 之后、build 必须在所有
# 改 items 的步骤之后）。这里用 AST 锚定每步"关键调用/赋值"的首次出现行号，
# 断言严格递增——任何一步被挪动/删除，守卫立刻红。
import ast as _ast  # noqa: E402

_chain_path = os.path.join(ROOT, "scripts", "chain.py")
_ct = _ast.parse(io.open(_chain_path, encoding="utf-8").read())
_fp = next((n for n in _ct.body
            if isinstance(n, _ast.FunctionDef) and n.name == "finalize_page"), None)
check("chain 定义 finalize_page（后处理内聚单元）", _fp is not None)
if _fp is not None:
    _fn_src = "\n".join(io.open(_chain_path, encoding="utf-8").read().splitlines()
                        [_fp.lineno - 1:_fp.end_lineno])

    def _anchor(sub):
        """锚点语句在 finalize_page 里的首次出现行号（相对）。"""
        for i, ln in enumerate(_fn_src.splitlines()):
            if sub in ln:
                return i
        return -1

    # 顺序契约：(名字, 源码锚点) —— 严格按执行先后排列
    _contract = [
        ("ground",     "reads[k] = ground.ground("),
        ("cell",       "cell_assembly.detect_cells("),
        ("prim",       "prim_container.read("),
        ("coord",      "reads, coord_audit = coord.enforce("),
        ("fuse",       "fused = crosscheck."),
        ("sweep",      "_p2sw.sweep_items("),
        ("geom",       "geom_by_item, gev = geom_authority.bind("),
        ("semantics",  "_K.explain("),
        ("l4",         "l4 = l4_arbitrate.arbitrate_items("),
        ("ocr_code",   "C023_OCR_NOISE_FRAGMENT"),
        ("domain",     "annot_grammar.domain_of(_it.get(\"token\")"),
        ("token_norm", "annot_grammar.normalize_tokens("),
        ("same_place", "annot_grammar.link_same_place("),
        ("symbol",     "symbol_channel.read_page("),
        ("sym_refill", "symbol_refill.refill("),
        ("seq",        "_seq.sweep("),
        ("aux",        "_auxc.classify("),
        ("range",      "_rtg.parse_from_items("),
        ("build",      "doc = oc.build("),
        ("tol_check",  "tcr = tol_conform.check("),
        ("field",      "fld = field_projection.project("),
        ("validate",   "oc.validate(doc)"),
        ("summary",    "return summary"),
    ]
    _pos = [(nm, _anchor(anc)) for nm, anc in _contract]
    _missing = [nm for nm, p in _pos if p < 0]
    check("顺序契约所有锚点存在", not _missing, "缺:%s" % _missing)
    _bad_order = [(a[0], b[0]) for a, b in zip(_pos, _pos[1:])
                  if not (a[1] < b[1])]
    check("顺序契约严格递增（22 步无错位）", not _bad_order, "逆序:%s" % _bad_order)
    # run() 只做调度，不再持有后处理实现
    _run = next(n for n in _ct.body
                if isinstance(n, _ast.FunctionDef) and n.name == "run")
    check("run() 是薄调度（<50 行）", _run.end_lineno - _run.lineno + 1 < 50,
          str(_run.end_lineno - _run.lineno + 1))
    check("run() 调用 finalize_page 完成后续",
          "return finalize_page(" in _ast.unparse(_run))
    check("finalize_page 签名含读数四元组与坐标",
          {"reads", "infos", "tables", "layouts", "png", "W", "H"}
          <= {a.arg for a in _fp.args.args})


def main():
    ok_n = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("CHAIN TEST %d/%d" % (ok_n, len(results)))
    return 0 if ok_n == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
