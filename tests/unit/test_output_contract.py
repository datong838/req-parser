# -*- coding: utf-8 -*-
"""test_output_contract.py — M8 输出契约（P5 交付物）契约测试。

重点：
  - 公差解析**不猜**：单侧公差 lower 必须为 None，不许补 0
  - 契约校验**拦得住**：缺 note / 缺坐标 / review_queue 不一致 / 单口径 → 报错
  - 零丢弃：OCR_NOISE 也在 items 里
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import output_contract as oc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ===== 公差解析（只认图上明确形式）=====
d = oc.parse_dimension("15.9±0.2")
check("解析: 对称公差", d["mode"] == "sym" and d["upper"] == "+0.2" and d["lower"] == "-0.2", str(d))

d = oc.parse_dimension("792.2+0.6/-0")
check("解析: 非对称双值", d["mode"] == "asym" and d["upper"] == "+0.6" and d["lower"] == "-0",
      str(d))

d = oc.parse_dimension("792.2+0.6")
check("解析: 单侧公差 lower 必须为 None（不猜）",
      d["mode"] == "one" and d["upper"] == "+0.6" and d["lower"] is None, str(d))

d = oc.parse_dimension("5-4.5")
# 2026-12-09 P0 口径更新：`n-x` 在真实图纸里是**数量-尺寸**（全批 36 条实测：6-5±0.15、
# 4-5.2±0.1、10-3.5±0.1、2-9±0.1，没有一条是范围）。旧断言把 `5-4.5` 当 range（5~4.5），
# 且 5>4.5 的递减"范围"本身不合理。数量语义优先后 range 通道被前缀截获，见 DEBT.md。
# 2026-12-09 P2-A6 落地：`n-裸小数` 判范围（图纸不会写 4.5 处）。
# 与 P0 的"数量优先"是同一批数据推出的更深一层判据：带 Ø/公差 的仍算数量。
check("解析: 裸小数范围（n-x）",
      d["mode"] == "range" and d["nominal"] == "5" and d["upper"] == "4.5", str(d))

d = oc.parse_dimension("φ48")
check("解析: 无公差", d["mode"] == "plain" and d["nominal"] == "φ48", str(d))

d = oc.parse_dimension("AL6063")
check("解析: 非尺寸文本 mode=none", d["mode"] == "none", str(d))

d = oc.parse_dimension("φ7.9±0.1")
check("解析: 带直径的对称公差", d["mode"] == "sym" and d["nominal"] == "φ7.9", str(d))

# ===== 契约构建 =====
items = [
    {"token": "AL6063", "status": "AUTO_PASS", "review_required": False,
     "bbox": [10, 20, 60, 32], "page": 1, "sources": ["paddle_l1", "hunyuan_l2"],
     "votes": {"paddle_l1": "AL6063"}, "conf": 1.0, "note": "", "kind": "文字"},
    {"token": "792.2±0.6", "status": "ASYM_TOLERANCE", "review_required": True,
     "bbox": [100, 200, 180, 220], "page": 1, "sources": ["paddle_l1"],
     "votes": {"paddle_l1": "792.2±0.6"}, "conf": 0.99,
     "note": "疑为叠写非对称公差", "kind": "疑似畸形"},
    {"token": ".90.2", "status": "OCR_NOISE", "review_required": False,
     "bbox": [300, 300, 340, 320], "page": 1, "sources": ["paddle_l1"],
     "votes": {"paddle_l1": ".90.2"}, "conf": 0.98, "note": "碎片", "kind": "碎片"},
]
metrics = {"capture_rate": 1.0, "unattended_rate": 0.667, "review_count": 1}
doc = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics,
               img_size=(900, 900),
               fingerprints={"paddle_l1": {"model": "PP-OCRv6"}})
check("构建: 三条 item 全保留(含噪声)", doc["counts"]["items"] == 3, str(doc["counts"]))
# 2026-12-09 拆双队列：标注进 review_queue、文字/碎片进 aux_queue；
# 断言改为"两队列合计 == 需复核数"（零丢弃语义不变）。
check("构建: 两队列合计只含需复核",
      len(doc["review_queue"]) + len(doc["aux_queue"]) == 1,
      "review=%d aux=%d" % (len(doc["review_queue"]), len(doc["aux_queue"])))
check("构建: 带引擎指纹", "paddle_l1" in doc["engines"])
check("构建: 带 schema 版本", doc["schema_version"] == oc.SCHEMA_VERSION)

# 公差已被结构化
asym = [i for i in doc["items"] if i["status"] == "ASYM_TOLERANCE"][0]
check("构建: 非对称项显式标记 asym_suspected",
      asym["dimension"].get("asym_suspected") is True, str(asym["dimension"]))
check("构建: 非对称项标记符号不可信",
      asym["dimension"].get("symbol_reliable") is False, str(asym["dimension"]))
check("构建: 正常项不带 asym 标记",
      all("asym_suspected" not in i["dimension"]
          for i in doc["items"] if i["status"] != "ASYM_TOLERANCE"))

check("校验: 正常文档通过", oc.validate(doc) is True)

# ===== 位置分组（事实描述，永远成立）=====
W, H = 900, 900
check("位置: 左上", oc.position_group([10, 10, 50, 40], W, H) == "上部·左",
      oc.position_group([10, 10, 50, 40], W, H))
check("位置: 正中", oc.position_group([400, 400, 500, 500], W, H) == "中部·中",
      oc.position_group([400, 400, 500, 500], W, H))
check("位置: 右下", oc.position_group([700, 700, 800, 800], W, H) == "下部·右",
      oc.position_group([700, 700, 800, 800], W, H))
check("位置: 缺尺寸返回未知", oc.position_group([1, 1, 2, 2], 0, 0) == "未知")
check("位置: 顺序表含全部组合", len(oc.POS_ORDER) == 10, str(len(oc.POS_ORDER)))

doc_p = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics,
                 img_size=(900, 900))
check("位置: 契约里带 pos_group",
      all("pos_group" in i for i in doc_p["items"]), "缺字段")

# ===== 语义角色（只影响归组，不影响复核）=====
zones = [
    {"name": "bom", "bbox": [0, 0, 1000, 200]},
    {"name": "main", "bbox": [0, 200, 700, 800]},
    {"name": "notes_right", "bbox": [700, 200, 1000, 550]},
]
check("角色: BOM 区", oc.classify_role([10, 20, 60, 32], zones) == "bom")
check("角色: 主视图区", oc.classify_role([300, 400, 360, 420], zones) == "main")
check("角色: 说明区", oc.classify_role([800, 300, 860, 320], zones) == "notes_right")
check("角色: 区外返回 None", oc.classify_role([2000, 2000, 2100, 2100], zones) is None)
check("角色: 无 zones 不报错", oc.classify_role([1, 1, 2, 2], None) is None)

# ===== 三角被读成拉丁 V（2026-12-10 回归：M50 `V∅5.2±0.1`）=====
# P0-1 把容器切分收进 container_sym 时漏了 `V`，`parse_dimension` 拿不到名义值
# → geom_authority._num 返回 None → 数模 Ø5.2 绑不上 → C013 消失 → golden 掉一条。
d = oc.parse_dimension("V∅5.2±0.1")
check("V 前缀: 三角误读能剥出名义值", d["nominal"] == "φ5.2" and d["mode"] == "sym", str(d))
d = oc.parse_dimension("V[1]∅5.2±0.1")
check("V 前缀: 方括号编号一起剥", d["nominal"] == "φ5.2", str(d))
d = oc.parse_dimension("Vφ5.2±0.1")
check("V 前缀: 后接 φ 也认", d["nominal"] == "φ5.2", str(d))
# 反向：真字母开头 / 裸数字代号不许被剥（`F20`/`W5` 是焊接代号，剥完会凭空多一条尺寸）
check("V 前缀: Valve 不动首字母", oc.parse_dimension("Valve")["nominal"] is None)
check("V 前缀: V型槽 不动首字母", oc.parse_dimension("V型槽")["nominal"] is None)
check("V 前缀: F20 焊接代号不成尺寸", oc.parse_dimension("F20")["nominal"] is None,
      str(oc.parse_dimension("F20")))
check("V 前缀: W5 不剥成裸 5", oc.parse_dimension("W5")["nominal"] is None)

doc_z = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics,
                 zones=zones, img_size=(900, 900))
check("角色: 契约里带 role_label",
      all("role_label" in i for i in doc_z["items"]), "缺字段")
check("角色: 分类不影响复核标记",
      doc_z["counts"]["review"] == doc["counts"]["review"], "复核数变了")

# fail-fast：有 items 但没图尺寸 → 必须报错（不许静默降级成"未知"）
try:
    oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics)   # 故意不传
    check("fail-fast: 缺 img_size 应报错", False, "未抛")
except oc.ContractViolation:
    check("fail-fast: 缺 img_size 应报错", True)
check("fail-fast: 空 items 允许不传 img_size",
      oc.build(file="x.pdf", route="L0_RENDER", items=[], metrics=metrics) is not None)

# ===== 契约校验必须拦得住 =====
bad = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics, img_size=(900, 900))
bad["items"][1]["note"] = ""
try:
    oc.validate(bad)
    check("校验: 复核项缺 note 应报错", False, "未抛")
except oc.ContractViolation:
    check("校验: 复核项缺 note 应报错", True)

bad2 = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics, img_size=(900, 900))
bad2["items"][1]["bbox"] = [0.0, 0.0, 0.0, 0.0]
try:
    oc.validate(bad2)
    check("校验: 复核项无坐标应报错", False, "未抛")
except oc.ContractViolation:
    check("校验: 复核项无坐标应报错", True)

# 2026-12-07：UNKNOWN 项值原样保留、坐标未知（独立维度），零框允许复核
unk = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics, img_size=(900, 900))
unk["items"][1]["status"] = "UNKNOWN"
unk["items"][1]["bbox"] = [0.0, 0.0, 0.0, 0.0]
try:
    oc.validate(unk)
    check("校验: UNKNOWN 项无坐标允许复核", True)
except oc.ContractViolation as e:
    check("校验: UNKNOWN 项无坐标允许复核", False, str(e))

bad3 = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics, img_size=(900, 900))
bad3["review_queue"] = []
bad3["counts"]["review"] = 0
try:
    oc.validate(bad3)
    check("校验: review_queue 不一致应报错", False, "未抛")
except oc.ContractViolation:
    check("校验: review_queue 不一致应报错", True)

bad4 = oc.build(file="x.pdf", route="L0_RENDER", items=items,
                metrics={"capture_rate": 1.0}, img_size=(900, 900))
try:
    oc.validate(bad4)
    check("校验: 单口径应报错(G4)", False, "未抛")
except oc.ContractViolation:
    check("校验: 单口径应报错(G4)", True)

# ===== 落盘 =====
tmp = tempfile.mkdtemp()
p = oc.dump(doc, os.path.join(tmp, "out.json"))
check("落盘: 文件存在且可读回", os.path.exists(p) and os.path.getsize(p) > 100)
import json
back = json.load(open(p, encoding="utf-8"))
check("落盘: 中文未乱码", back["items"][0]["token"] == "AL6063")

# ============ finish_reason 硬门禁（方案 §7.5 第三层） ============
try:
    oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics,
             img_size=(900, 900), finish_reason="length")
    _caught = False
except oc.ParseIncomplete:
    _caught = True
check("门禁: finish_reason=length → 抛 ParseIncomplete（绝不出半份契约）", _caught)

for bad_fr in ("max_tokens", "abort", "eos_token", None):
    try:
        oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics,
                 img_size=(900, 900), finish_reason=bad_fr)
        _c = False
    except oc.ParseIncomplete:
        _c = True
    check("门禁: finish_reason=%r 也拦" % (bad_fr,), _c)

_d = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics,
              img_size=(900, 900), finish_reason="stop")
check("门禁: finish_reason=stop → 通过并写入 quality",
      _d["quality"].get("finish_reason") == "stop")

_d2 = oc.build(file="x.pdf", route="L0_RENDER", items=items, metrics=metrics,
               img_size=(900, 900))
check("门禁: 没上报时留痕 finish_reason_missing（不无声通过）",
      "finish_reason_missing" in (_d2["quality"].get("warnings") or []))

check("门禁: ParseIncomplete 是 ContractViolation 子类（可统一捕获）",
      issubclass(oc.ParseIncomplete, oc.ContractViolation))


# ---- 带前缀/装饰的尺寸（2026-12-07 补）----
_d = oc.parse_dimension("6-5±0.15")
check("数量前缀：6-5±0.15 → 名义 5、对称 ±0.15、count=6",
      _d["nominal"] == "5" and _d["mode"] == "sym" and _d.get("count") == 6, str(_d))

_d = oc.parse_dimension("3/8-∅5.8±0.2")
check("螺纹前缀：3/8-∅5.8±0.2 → 名义 φ5.8、thread=3/8",
      _d["nominal"] == "φ5.8" and _d.get("thread") == "3/8", str(_d))

_d = oc.parse_dimension("4-5.8±0.1▼")
check("尾部装饰符号先剥：4-5.8±0.1▼ → 名义 5.8", _d["nominal"] == "5.8", str(_d))

_d = oc.parse_dimension("±0.2")
check("孤立公差不得凭空造名义值", _d["nominal"] is None, str(_d))

_d = oc.parse_dimension("24(h)")
check("时长(24(h)) 不当尺寸", _d["nominal"] is None, str(_d))

# ===== 连续单数字带（seq_mark）的序列证据要进契约（2026-12-10 轮次 9）=====
# 探针实测：契约里 12 条 seq_mark 全部没有 seq_run 字段（`_item_out` 未投影）。
# 结果 note 里只有一句"连续单数字带"，查不到"哪个轴、哪些值、多长"，
# 归因被中性化之后（轮次 5）反而更需要这份结构证据。
_seq_items = [{
    "token": "4", "domain": "seq_mark", "status": "SINGLE", "review_required": True,
    "bbox": [2767, 1882, 2780, 1898], "page": 1, "sources": ["hunyuan_l2"], "votes": {},
    "seq_run": {"page": 1, "axis": "col", "values": [4, 3, 2, 1], "n": 4,
                "kind": "unknown_sequence"},
}]
_doc_seq = oc.build(file="x.pdf", route="L0_RENDER", items=_seq_items, metrics={},
                    img_size=(3507, 2480), finish_reason="stop")
_it = _doc_seq["items"][0]
check("seq_run 进契约（不再丢失）", _it.get("seq_run") is not None, str(_it.keys()))
check("seq_run 带轴/值/长度",
      (_it.get("seq_run") or {}).get("axis") == "col"
      and (_it.get("seq_run") or {}).get("values") == [4, 3, 2, 1]
      and (_it.get("seq_run") or {}).get("n") == 4, str(_it.get("seq_run")))
check("seq_run 带 kind=unknown_sequence（归属未定）",
      (_it.get("seq_run") or {}).get("kind") == "unknown_sequence",
      str((_it.get("seq_run") or {}).get("kind")))
check("非 seq 条目 seq_run 为 None（不造空块）",
      oc.build(file="x.pdf", route="L0_RENDER",
               items=[{"token": "10", "domain": "dimension", "status": "ACCEPT",
                       "review_required": False, "bbox": [0, 0, 10, 10], "page": 1,
                       "sources": [], "votes": {}}],
               metrics={}, img_size=(900, 900), finish_reason="stop"
               )["items"][0].get("seq_run") is None)

def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("OUTPUT_CONTRACT TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
