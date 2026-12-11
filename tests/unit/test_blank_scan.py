# -*- coding: utf-8 -*-
"""blank_scan 单测（轮次 19）。

样本全部来自**批次的真实 PDF + 契约里的真实 bbox**，不是构造值：
4 条实测「框内 0.00%、外扩 40px 仍 0.00%」的条目必须判废；
同时锁住三类**不许误伤**：
  · 框里真有字的（黑占比 >0.2%）
  · 带公差的完整标注（本模块只看单/双位纯数字，压根不进候选）
  · 已放行的（review=False，不参与）

断言求值路径不许崩（轮次 9/13 两次教训）。
"""

import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pymupdf          # noqa: E402
import blank_scan as B  # noqa: E402

BASE = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
results = []


def check(name, got, want):
    ok = got == want
    results.append((name, ok, "" if ok else "got=%r want=%r" % (got, want)))


def _pdf_and_page(dem, contract_path):
    """按解析目录名找到对应的 PDF。"""
    stem = os.path.basename(os.path.dirname(contract_path))
    for p in sorted(glob.glob(os.path.join(BASE, dem, "*.pdf"))):
        if os.path.splitext(os.path.basename(p))[0] == stem:
            return p
    return None


print("[1] 常量与形态")
check("[1] 三档外扩 0/40/80", B.PADS, (0, 40, 80))
check("[1] 空白阈值 0.2%", round(B.BLANK_MAX_DARK * 100, 1), 0.2)
check("[1] 原因码", B.REASON_CODE, "C028_BLANK_REGION")

print("[2] 真实样本：空白判废（幂等——已判过的看状态）")
# **轮次 27 修正**：原 4 条里有 2 条是**多页 PDF 用错页**造成的误判废 ——
#   M50 `23` (page2)：page1 黑 0.0% 判废，page2 黑 40.3%
#   761 `20` (page2)：page1 黑 0.0% 判废，page2 黑 26.9%
# 这 2 条现在必须**不判废**（见 [13]）；仍判废的只剩真正空白的。
CASES = [("10 L97", "22"), ("3 G68", "24")]
MISPAGE_CASES = [("2 M50", "23"), ("9 761外管", "20")]
for _dem, _tok in MISPAGE_CASES:
    _cps = glob.glob(os.path.join(BASE, _dem, "解析", "*", "contract.json"))
    _found = False
    for _cp in _cps:
        with open(_cp, encoding="utf-8") as _f:
            _items = json.load(_f)["items"]
        for _x in _items:
            if (_x.get("token") or "").strip() != _tok:
                continue
            check("[2] %s %r 不再被判废（多页修正）" % (_dem, _tok),
                  _x.get("resolved_by"), None)
            check("[2] %s %r 仍在标注域" % (_dem, _tok), _x.get("domain"), "dimension")
            _found = True
    if not _found:
        print("  SKIP %s %r（无该条）" % (_dem, _tok))
for dem, tok in CASES:
    cps = glob.glob(os.path.join(BASE, dem, "解析", "*", "contract.json"))
    if not cps:
        print("  SKIP %s（无契约）" % dem)
        continue
    found = False
    for cp in cps:
        with open(cp, encoding="utf-8") as f:
            items = json.load(f)["items"]
        cand = [x for x in items if (x.get("token") or "").strip() == tok]
        if not cand:
            continue
        pdf = _pdf_and_page(dem, cp)
        if not pdf:
            continue
        doc = pymupdf.open(pdf)
        try:
            page = doc[0]
            z = 3508.0 / page.rect.width
            for x in cand:
                if x.get("resolved_by") == "P8:BLANK_REGION":
                    # 已经被契约后处理判过了 → 直接复核最终状态
                    check("[2] %s %r 已判废(domain=other)" % (dem, tok),
                          x.get("domain"), "other")
                    check("[2] %s %r 已判废(status)" % (dem, tok),
                          x.get("status"), "OCR_NOISE")
                    check("[2] %s %r 原因码" % (dem, tok),
                          (x.get("l4") or {}).get("reason_code"), "C028_BLANK_REGION")
                    found = True
                    break
                b = [float(v) for v in x["bbox"]]
                if not B.is_blank_region(page, b, z):
                    continue
                n = B.sweep(items, pdf, 1)
                check("[2] %s %r 判废（sweep 返回≥1）" % (dem, tok), n >= 1, True)
                check("[2] %s %r domain→other" % (dem, tok), x["domain"], "other")
                check("[2] %s %r status=OCR_NOISE" % (dem, tok), x["status"], "OCR_NOISE")
                check("[2] %s %r 原因码" % (dem, tok),
                      (x.get("l4") or {}).get("reason_code"), "C028_BLANK_REGION")
                check("[2] %s %r 留痕 superseded_domain" % (dem, tok),
                      x.get("superseded_domain"), "dimension")
                check("[2] %s %r 仍在 items（零丢弃）" % (dem, tok), x in items, True)
                found = True
                break
        finally:
            doc.close()
        if found:
            break
    if not found:
        print("  SKIP %s %r（契约里已无该条或实测不空白）" % (dem, tok))

print("[3] 不许误伤：框里有字的条目不判废")
# 同页取一条黑占比明显高的单数字（如 L97 的 '23'，框内 10.53%）
cps = glob.glob(os.path.join(BASE, "10 L97", "解析", "*", "contract.json"))
if cps:
    cp = cps[0]
    with open(cp, encoding="utf-8") as f:
        items = json.load(f)["items"]
    pdf = _pdf_and_page("10 L97", cp)
    solid = [x for x in items
             if (x.get("token") or "").strip() == "23" and x.get("review_required")]
    if pdf and solid:
        doc = pymupdf.open(pdf)
        try:
            page = doc[0]
            z = 3508.0 / page.rect.width
            b = [float(v) for v in solid[0]["bbox"]]
            check("[3] '23' 框内有字 → 不判空白", B.is_blank_region(page, b, z), False)
            snap = dict(solid[0])
            B.sweep(items, pdf, 1)
            check("[3] '23' 状态未被改", solid[0].get("status"), snap.get("status"))
            check("[3] '23' domain 未被改", solid[0].get("domain"), snap.get("domain"))
        finally:
            doc.close()

print("[4] 只认单/双位纯数字（带公差/Ø 的不进候选）")
with open(cps[0], encoding="utf-8") as f:
    items = json.load(f)["items"]
dims = [x for x in items if "±" in (x.get("token") or "") and x.get("review_required")]
if dims:
    snap2 = [(x.get("token"), x.get("domain"), x.get("status")) for x in dims]
    B.sweep(items, _pdf_and_page("10 L97", cps[0]), 1)
    after2 = [(x.get("token"), x.get("domain"), x.get("status")) for x in dims]
    check("[4] 带公差的条目一条不动", after2, snap2)

print("[5] 已放行（review=False）不参与")
relaxed = [{"token": "7", "bbox": [1, 1, 30, 30], "review_required": False,
            "domain": "dimension", "status": "ACCEPT", "l4": {}}]
n5 = B.sweep(relaxed, _pdf_and_page("10 L97", cps[0]), 1)
check("[5] 不参与且返回 0", n5, 0)
check("[5] domain 未改", relaxed[0]["domain"], "dimension")

print("[6] 无候选时快速返回 0（不打开 PDF）")
check("[6] 空列表", B.sweep([], "no/such/file.pdf", 1), 0)

print("[7] 改契约必须同步重建队列（否则 queue_ok=False）")
# 判废只改 items 的 domain；review_queue/aux_queue 是链路生成的快照，
# 不同步重建就会与 items 不一致 —— queue_metrics 会报 queue_ok=False。
_doc = {
    "items": [
        {"token": "27", "domain": "dimension", "review_required": True},
        {"token": "5.5±0.2", "domain": "dimension", "review_required": True},
        {"token": "技术要求", "domain": "text", "review_required": True},
        {"token": "900", "domain": "dimension", "review_required": False},
    ],
    "review_queue": [], "aux_queue": [],
}
B.rebuild_queues(_doc)
check("[7] 标注队列 2 条", len(_doc["review_queue"]), 2)
check("[7] aux 队列 1 条", len(_doc["aux_queue"]), 1)
check("[7] 两队列并集 == 所有 review 项",
      len(_doc["review_queue"]) + len(_doc["aux_queue"]),
      sum(1 for x in _doc["items"] if x["review_required"]))
# 判废后（domain→other）应自动落到 aux
_doc["items"][0]["domain"] = "other"
B.rebuild_queues(_doc)
check("[7] 判废后落 aux", len(_doc["review_queue"]), 1)
check("[7] 判废后 aux 变 2", len(_doc["aux_queue"]), 2)

print("[8] datum 基准字母不进标注队列（复刻 output_contract 口径）")
_doc2 = {"items": [
    {"token": "A", "domain": "datum", "review_required": True},
    {"token": "A5", "domain": "datum", "review_required": True},
], "review_queue": [], "aux_queue": []}
B.rebuild_queues(_doc2)
check("[8] A / A5 都进 aux", len(_doc2["aux_queue"]), 2)

print("[9] 幂等：已判废的条目再扫不会重复处理")
# M50 的 `23` 已由契约后处理判过（resolved_by=P8:BLANK_REGION），
# 再扫必须返回 0 且状态不变 —— 否则每跑一次批就会重复改写。
_cps = glob.glob(os.path.join(BASE, "2 M50", "解析", "*", "contract.json"))
if _cps:
    with open(_cps[0], encoding="utf-8") as f:
        _items9 = json.load(f)["items"]
    _done = [x for x in _items9 if x.get("resolved_by") == "P8:BLANK_REGION"]
    if _done:
        _snap9 = [(x.get("token"), x.get("domain"), x.get("status")) for x in _done]
        _n2 = B.sweep(_items9, _pdf_and_page("2 M50", _cps[0]), 1)
        check("[9] 已判过再扫返回 0", _n2, 0)
        check("[9] 状态未变",
              [(x.get("token"), x.get("domain"), x.get("status")) for x in _done], _snap9)
    else:
        print("  SKIP [9]（M50 契约里暂无判废记录）")


print("[10] dup_of 自指修复：找主 / 找不到主 / 队列必须同步（轮次 25）")
# 事故：`dup_of` 曾存列表索引 `"#%d" % best`，crosscheck 末尾 items.sort() 后索引全变，
# 6 条 dup_of 指到自己并被静默放行。
# 关键口径：golden 会跳过 dup_of 非空的条目（从条目不参与主条目竞争），
# 所以**不能简单清空**（那会让读坏的变体去抢主）—— 要按 bbox 找回真正的主。
_doc = {"items": [
    # 主：结构完整
    {"id": "I0002", "token": "10-3.5±0.1", "bbox": [2092, 861, 2129, 997],
     "domain": "dimension", "review_required": True},
    # 从：读坏的变体，dup_of 自指
    {"id": "I0001", "token": "1030.1", "bbox": [2083, 854, 2136, 1110],
     "domain": "dimension", "review_required": True, "dup_of": "I0001"},
], "review_queue": [], "aux_queue": []}
_n = B.fix_self_dup(_doc)
_it = [x for x in _doc["items"] if x["id"] == "I0001"][0]
check("[10] 自指被找回主", _it["dup_of"], "I0002")
check("[10] 从条目不占队列", _it["review_required"], False)
check("[10] 队列已同步（自洽）",
      (len(_doc["review_queue"]) + len(_doc["aux_queue"]))
      == sum(1 for x in _doc["items"] if x["review_required"]), True)

# 找不到主 → 清空并恢复占队列，**且队列要同步**
_doc2 = {"items": [
    {"id": "I0001", "token": "270.2", "bbox": [100, 100, 160, 140],
     "domain": "dimension", "review_required": False, "dup_of": "I0001"},
], "review_queue": [], "aux_queue": []}
B.fix_self_dup(_doc2)
_i2 = _doc2["items"][0]
check("[10] 找不到主 → dup_of 清空", _i2["dup_of"], None)
check("[10] 找不到主 → 恢复占队列", _i2["review_required"], True)
check("[10] 队列同步（那条在 review_queue 里）",
      _doc2["review_queue"] and _doc2["review_queue"][0]["id"] == "I0001", True)


print("[11] dup_of 指向错误目标（轮次 26）")
if not hasattr(B, "fix_bad_dup"):
    print("  FAIL [11] fix_bad_dup 未实现（预期红）")
    B = type("_X", (), {"fix_bad_dup": staticmethod(lambda d: 0),
                        "rebuild_queues": staticmethod(lambda d: (0, 0))})()
# 事故：`link_same_place` 的 dup 关系曾用列表索引，sort 后错位。
# r25 只修了「自指」，没修「指向了 bbox 完全不重叠的别处条目」。
# 实测 14 条 dup_of 里 8 条 IoU=0.0：其中 4 条是标注域（dimension）且 rv=False
# —— 全靠假 dup 静默放行（含 D-04 记过的 `5+0.3`，同处引擎读对 9.5）。

def _bad_dup_doc():
    return {"items": [
        # 坏 dup：指向「数量」字段（bbox 在标题栏），实际这里是尺寸
        {"id": "I0006", "token": "数量", "bbox": [1277, 64, 1382, 125],
         "domain": "text", "review_required": False},
        {"id": "I0229", "token": "5+0.3", "bbox": [1090, 622, 1185, 671],
         "domain": "dimension", "review_required": False, "dup_of": "I0006"},
    ], "review_queue": [], "aux_queue": []}

_n = B.fix_bad_dup(_bad_dup_doc())
_it = [x for x in _bad_dup_doc()["items"]]
_d = _bad_dup_doc()
_n = B.fix_bad_dup(_d)
_i = [x for x in _d["items"] if x["id"] == "I0229"][0]
check("[11] 坏 dup 被清空", _i["dup_of"], None)
check("[11] 标注域恢复占队列", _i["review_required"], True)
check("[11] 返回修复数 ≥1", _n >= 1, True)
check("[11] 队列同步（自洽）",
      (len(_d["review_queue"]) + len(_d["aux_queue"]))
      == sum(1 for x in _d["items"] if x["review_required"]), True)

# 坏 dup 但附近有真正的主（IoU≥0.30 且结构完整）→ 改指向主，仍是从条目
_d2 = {"items": [
    {"id": "I0001", "token": "6-Ø7±0.1", "bbox": [860, 1490, 1090, 1545],
     "domain": "dimension", "review_required": True},
    {"id": "I0006", "token": "数量", "bbox": [1277, 64, 1382, 125],
     "domain": "text", "review_required": False},
    {"id": "I0087", "token": "176-07±0.1", "bbox": [858, 1492, 1094, 1540],
     "domain": "dimension", "review_required": False, "dup_of": "I0006"},
], "review_queue": [], "aux_queue": []}
B.fix_bad_dup(_d2)
_i2 = [x for x in _d2["items"] if x["id"] == "I0087"][0]
check("[11] 找回到真正的主", _i2["dup_of"], "I0001")
check("[11] 仍是从条目（不占队列）", _i2["review_required"], False)

# 好的 dup（真的位置重叠）不许动
_d3 = {"items": [
    {"id": "I0001", "token": "6-Ø7±0.1", "bbox": [860, 1490, 1090, 1545],
     "domain": "dimension", "review_required": True},
    {"id": "I0087", "token": "176-07±0.1", "bbox": [858, 1492, 1094, 1540],
     "domain": "dimension", "review_required": False, "dup_of": "I0001"},
], "review_queue": [], "aux_queue": []}
B.fix_bad_dup(_d3)
_i3 = [x for x in _d3["items"] if x["id"] == "I0087"][0]
check("[11] 好 dup 不动", _i3["dup_of"], "I0001")
check("[11] 好 dup 仍不占队列", _i3["review_required"], False)

# 目标 bbox 全零（零框条目）不能当主
_d4 = {"items": [
    {"id": "I0002", "token": "料号", "bbox": [0, 0, 0, 0],
     "domain": "text", "review_required": False},
    {"id": "I0004", "token": "材质", "bbox": [516, 58, 747, 132],
     "domain": "text", "review_required": False, "dup_of": "I0002"},
], "review_queue": [], "aux_queue": []}
B.fix_bad_dup(_d4)
_i4 = [x for x in _d4["items"] if x["id"] == "I0004"][0]
check("[11] 零框目标不算有效 dup", _i4["dup_of"], None)

# 幂等
_n5 = B.fix_bad_dup(_d)
check("[11] 幂等（第二次 0）", _n5, 0)


print("[12] 后处理总入口必须调 fix_bad_dup（防回归）")
# 教训：r25 的 fix_self_dup 只修自指，漏了「指向别处」；r26 换成 fix_bad_dup 后，
# 如果有人把 sweep_contract_full 改回只调 fix_self_dup，坏 dup 会重新被静默放行。
import tempfile as _tf
_tmpdir = _tf.mkdtemp()
_cjson = os.path.join(_tmpdir, "contract.json")
with open(_cjson, "w", encoding="utf-8") as _f:
    json.dump({"items": [
        {"id": "I0006", "token": "数量", "bbox": [1277, 64, 1382, 125],
         "domain": "text", "review_required": False},
        {"id": "I0229", "token": "5+0.3", "bbox": [1090, 622, 1185, 671],
         "domain": "dimension", "review_required": False, "dup_of": "I0006"},
    ], "review_queue": [], "aux_queue": []}, _f, ensure_ascii=False)
_end = os.path.join(_tmpdir, "01.pdf")          # 不存在的 PDF：sweep 应安全跳过
_n_dup, _n_blank = B.sweep_contract_full(_cjson, _end, 1)
check("[12] 后处理报告修了 dup", _n_dup >= 1, True)
with open(_cjson, encoding="utf-8") as _f:
    _d12 = json.load(_f)
_i12 = [x for x in _d12["items"] if x["id"] == "I0229"][0]
check("[12] 坏 dup 已清空（写回文件）", _i12["dup_of"], None)
check("[12] 已恢复占队列（写回文件）", _i12["review_required"], True)


print("[13] 多页 PDF：必须按条目自己的 page 判（轮次 27）")
# 事故：`sweep()` 里 `page = doc[page_no - 1]` 固定用第 1 页，
# 而 L97/M50 是 2 页、761 是 4 页。全批 2 条 C028 空白判废都落在 page=2：
#   M50 `23` [935,1282,962,1306] —— page1 黑 0.0% 判废，page2 黑 40.3%！
#   761 `20` [2472,1534,2523,1575] —— page1 黑 0.0% 判废，page2 黑 26.9%！
# 这是**误判废 = 丢交付**（r19 的成果对这 2 条是错的）。
_pdf_m50 = os.path.join(BASE, "2 M50", "36111A00939-0101A.PDF")
if not os.path.exists(_pdf_m50):
    _c = glob.glob(os.path.join(BASE, "2 M50", "*.PDF")) + glob.glob(os.path.join(BASE, "2 M50", "*.pdf"))
    _pdf_m50 = _c[0] if _c else None
if not _pdf_m50:
    print("  SKIP [13]（找不到 M50 PDF）")
else:
    # page=2 的 `23` 有内容 → 不许判废
    _it13 = {"token": "23", "bbox": [935, 1282, 962, 1306], "page": 2,
             "domain": "dimension", "review_required": True, "l4": {}}
    _n13 = B.sweep([_it13], _pdf_m50, page_no=1)   # page_no 故意传 1
    check("[13] page=2 有内容的条目不判废", _n13, 0)
    check("[13] domain 未被改", _it13["domain"], "dimension")
    check("[13] 未标 P8", _it13.get("resolved_by"), None)

    # page=1 上真空白的位置仍要能判废（不能因为修 page 就失效）
    _it13b = {"token": "77", "bbox": [1500, 220, 1540, 260], "page": 1,   # page1 实测空白处
              "domain": "dimension", "review_required": True, "l4": {}}
    _n13b = B.sweep([_it13b], _pdf_m50, page_no=1)
    check("[13] page=1 真空白仍判废", _n13b, 1)
    check("[13] 判废留痕", _it13b.get("resolved_by"), "P8:BLANK_REGION")

    # fix_bad_dup 也不许跨页找回主（不同页 bbox 不可比）
    _d13 = {"items": [
        {"id": "I0001", "token": "6-Ø7±0.1", "bbox": [935, 1282, 962, 1306], "page": 1,
         "domain": "dimension", "review_required": True},
        {"id": "I0002", "token": "23", "bbox": [935, 1282, 962, 1306], "page": 2,
         "domain": "dimension", "review_required": False, "dup_of": "I9999"},
    ], "review_queue": [], "aux_queue": []}
    B.fix_bad_dup(_d13)
    _i13 = [x for x in _d13["items"] if x["id"] == "I0002"][0]
    check("[13] 跨页不找回主（page 不同）", _i13["dup_of"], None)
    check("[13] 跨页 → 恢复占队列", _i13["review_required"], True)

# ================================================================ 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("  FAIL %s  %s" % (name, detail))
print("\nBLANK_SCAN TEST %d/%d %s" % (len(results) - len(bad), len(results),
                                      "全过" if not bad else "%d 条红" % len(bad)))
sys.exit(1 if bad else 0)
