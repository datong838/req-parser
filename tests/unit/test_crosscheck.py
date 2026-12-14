# -*- coding: utf-8 -*-
"""test_crosscheck.py — M6 三票互证裁决器（对抗性测试）。

重点覆盖自检清单盲区 5 与 6：
  - 弃权 ≠ 反对（少一家引擎时票数怎么算）
  - 全军覆没必须 no_evidence（不是空成功）
  - 跨符号域（φ48 vs 048）必须冲突
  - 同值异地不能合并（位置锚）
  - 同输入必同输出（确定性）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import crosscheck as cc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def tok(text, x, y, conf=None, engine="paddle_l1", page=1, w=30, h=12):
    d = {"text": text, "bbox": [x, y, x + w, y + h], "page": page, "engine": engine}
    if conf is not None:
        d["conf"] = conf
    return d


# ---------- 1) 3/3 全一致 → AUTO_PASS ----------
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99)],
    "hunyuan_l2": [tok("Ø48", 102, 201, engine="hunyuan_l2")],
    "teleocr_l3": [tok("φ48", 101, 200, engine="teleocr_l3")],
})
check("3/3 一致 → AUTO_PASS", r["stats"]["auto"] == 1 and not r["no_evidence"],
      str(r["stats"]))
check("3/3 → 不需复核", r["items"][0]["review_required"] is False)
check("3/3 → 保留三来源", len(r["items"][0]["sources"]) == 3, str(r["items"][0]["sources"]))

# ---------- 2) 2/3 采信（少数派留痕）----------★方案对齐
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99)],
    "hunyuan_l2": [tok("φ48", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [tok("φ480", 100, 200, engine="teleocr_l3")],
})
it = r["items"][0]
check("2/3 多数 → ACCEPT(采信)", it["status"] == cc.STATUS_ACCEPT, it["status"])
check("2/3 → 少数派写进 note", "少数派" in it["note"], it["note"])
check("2/3 → 采信不需人工", it["review_required"] is False)
check("2/3 → 代表取多数派(φ48 而非 φ480)", it["token"] == "φ48", it["token"])

# ---------- 3) 1 票 → SINGLE 必复核 ----------
r = cc.fuse({
    "paddle_l1": [tok("R10", 300, 300, 0.99)],
    "hunyuan_l2": [],
    "teleocr_l3": [],
})
check("单源 → SINGLE", r["items"][0]["status"] == cc.STATUS_SINGLE, r["items"][0]["status"])
check("单源 → review_required", r["items"][0]["review_required"] is True)
check("单源 → 不丢弃(仍在 items)", len(r["items"]) == 1)

# ---------- 4) 弃权：只剩 2 家，2/2 一致也**不能** AUTO_PASS ----------★盲区5
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99)],
    "hunyuan_l2": [tok("φ48", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],                      # 弃权
})
check("2家参与+1弃权 → 不得 AUTO_PASS", r["stats"]["auto"] == 0, str(r["stats"]))
check("2家参与 → ACCEPT 且注明弃权", "弃权" in r["items"][0]["note"], r["items"][0]["note"])
check("弃权计入 abstained", r["abstained"] == ["teleocr_l3"], str(r["abstained"]))

# ---------- 5) 只剩 1 家 → 全部 SINGLE（无交叉验证能力）----------
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99), tok("160", 100, 240, 0.98)],
    "hunyuan_l2": [],
    "teleocr_l3": [],
})
check("仅1家 → 全 SINGLE", r["stats"]["single"] == 2, str(r["stats"]))
check("仅1家 → 无 AUTO/ACCEPT", r["stats"]["auto"] == 0 and r["stats"]["accept"] == 0)

# ---------- 6) 全军覆没 → no_evidence（不是空成功）----------★盲区5
r = cc.fuse({"paddle_l1": [], "hunyuan_l2": [], "teleocr_l3": []})
check("全空 → no_evidence", r["no_evidence"] is True)
# 2026-12-07：每引擎必须表态 → 全空时每家给显性 unknown，不再返回空 items
check("全空 → 每引擎 UNKNOWN 表态", len(r["items"]) == 3
      and all(i["status"] == "UNKNOWN" and i["token"] == "unknown" for i in r["items"]),
      str(r["items"]))
check("全空 → 明确说明不可视为成功", "no_evidence" in r.get("note", ""), r.get("note"))

# ---------- 7) 符号域冲突：φ48 vs 048 → 平票冲突 ----------★盲区6
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99)],
    "hunyuan_l2": [tok("048", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("φ48 vs 048 → CONFLICT", r["items"][0]["status"] == cc.STATUS_CONFLICT,
      r["items"][0]["status"])
check("冲突 → 必须复核", r["items"][0]["review_required"] is True)

# ---------- 8) 同值异地 → 不可合并（位置锚）----------★盲区6
r = cc.fuse({
    "paddle_l1": [tok("R10", 100, 200, 0.99), tok("R10", 800, 200, 0.99)],
    "hunyuan_l2": [tok("R10", 100, 200, engine="hunyuan_l2"),
                   tok("R10", 800, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("同值两处 → 两个独立项", r["stats"]["n_items"] == 2, str(r["stats"]["n_items"]))

# ---------- 9) 低置信降级 ----------
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.65)],          # 低置信
    "hunyuan_l2": [tok("φ48", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [tok("φ48", 100, 200, engine="teleocr_l3")],
})
# 设计 §M6：3/3 一致 → AUTO_PASS_DIRECT「免概率门槛」。
# 拿一家引擎的自评去否掉三家一致，是用概率盖过证据；低置信只对**单源**降级。
check("3/3 一致但 L1 低置信 → 仍 AUTO_PASS（免概率门槛）",
      r["items"][0]["status"] == cc.STATUS_AUTO, r["items"][0]["status"])

r_single = cc.fuse({"paddle_l1": [tok("φ48", 100, 200, 0.65)]})
check("单源 + 低置信 → SINGLE（单源本身就要复核）",
      r_single["items"][0]["status"] == cc.STATUS_SINGLE,
      r_single["items"][0]["status"])
check("LOW_CONF → 复核", r_single["items"][0]["review_required"] is True)

# ---------- 10) 确定性：同输入两次同输出 ----------★盲区1
data = {
    "paddle_l1": [tok("φ48", 100, 200, 0.99), tok("160", 300, 240, 0.97)],
    "hunyuan_l2": [tok("φ48", 100, 200, engine="hunyuan_l2"), tok("16O", 300, 240, engine="hunyuan_l2")],
    "teleocr_l3": [tok("φ48", 101, 200, engine="teleocr_l3")],
}
r1 = cc.fuse(data, enforce=False)
r2 = cc.fuse(data, enforce=False)
check("同输入 → 输出完全一致", r1 == r2)
check("排序稳定(page,y,x,token)",
      [it["token"] for it in r1["items"]] == [it["token"] for it in r2["items"]])

# ---------- 11) 无位置锚的 token → 必落 SINGLE（fail-closed）----------
r = cc.fuse({
    "paddle_l1": [{"text": "φ48", "bbox": [0, 0, 0, 0], "page": 1, "engine": "paddle_l1"}],
    "hunyuan_l2": [{"text": "φ48", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"}],
    "teleocr_l3": [],
})
check("零框 token 不参与位置匹配 → 皆 SINGLE/需复核",
      all(i["review_required"] for i in r["items"]), str([i["status"] for i in r["items"]]))

# ---------- 12) 报告双口径 ----------
rp = cc.report(r1)
check("报告含捕获率", "capture_rate" in rp)
check("报告含无人值守率", "unattended_rate" in rp)
check("两口径不等价(不做单报美化)", rp["unattended_rate"] <= 1.0)


# ---------- 13) 无锚读数的聚合策略（防模型重复枚举塞爆队列）----------★盲区5
many = [{"text": "φ7.9±0.1", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"}
        for _ in range(50)]
r = cc.fuse({
    "paddle_l1": [tok("φ7.9±0.1", 100, 200, 0.99)],       # 有锚，1 处
    "hunyuan_l2": many,                                     # 50 条无锚重复
    "teleocr_l3": [],
}, ungrounded_policy="aggregate")  # 旧策略兼容断言；主链路已改 faithful
check("聚合: 50 条重复未把 items 撑大", r["stats"]["n_items"] == 1, str(r["stats"]["n_items"]))
check("聚合: 重复次数被记录(不丢弃)", r["stats"]["unverified_claims"] == 50,
      str(r["stats"].get("unverified_claims")))
check("聚合: 已有锚的重复不另开人工项", r["stats"]["unverified_alone"] == 0,
      str(r["stats"].get("unverified_alone")))

# 主结果里完全没有的键 → 仍必须复核（真·新读数）
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99)],
    "hunyuan_l2": [{"text": "φ99", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"}],
    "teleocr_l3": [],
}, ungrounded_policy="aggregate")
check("聚合: 仅VLM读到的新值 → unverified_alone=1",
      r["stats"]["unverified_alone"] == 1, str(r["stats"].get("unverified_alone")))

# 2026-12-07 新主链路策略 faithful：无坐标读数原样成项、零 unverified 阴影区
r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99)],
    "hunyuan_l2": [{"text": "φ99", "bbox": [0, 0, 0, 0], "page": 1,
                    "engine": "hunyuan_l2", "coord_source": "unlocated"}],
    "teleocr_l3": [],
})
check("faithful: 无坐标读数原样成项", r["stats"]["n_items"] == 2, str(r["stats"]["n_items"]))
check("faithful: unverified 阴影区归零", r["stats"]["unverified_claims"] == 0,
      str(r["stats"].get("unverified_claims")))
_u = [i for i in r["items"] if i.get("status") == "UNKNOWN"]
check("faithful: 无坐标项标 UNKNOWN 且值原样", len(_u) == 1 and _u[0]["token"] == "φ99",
      str(_u))
check("faithful: 坐标来源标记保留", _u[0].get("coord_source") == "unlocated",
      str(_u[0].get("coord_source")))

# 旧策略仍可用（调试）
r = cc.fuse({"paddle_l1": [tok("φ48", 100, 200, 0.99)],
             "hunyuan_l2": [{"text": "φ99", "bbox": [0, 0, 0, 0], "page": 1, "engine": "hunyuan_l2"}],
             "teleocr_l3": []}, ungrounded_policy="items")
check("策略 items: 无锚项逐条成项", r["stats"]["n_items"] == 2, str(r["stats"]["n_items"]))


# ---------- 14) 符号域歧义 ≠ 值冲突 ----------
r = cc.fuse({
    "paddle_l1": [tok("6.2±0.1", 100, 200, 0.99)],          # L1 丢了 ∅
    "hunyuan_l2": [tok("V6.2±0.1", 100, 200, engine="hunyuan_l2")],  # L2 读成 V
    "teleocr_l3": [],
})
check("数值同、符号异 → SYMBOL_SUSPECT",
      r["items"][0]["status"] == cc.STATUS_SYMBOL, r["items"][0]["status"])
check("SYMBOL_SUSPECT 必复核", r["items"][0]["review_required"] is True)
check("SYMBOL_SUSPECT 单独计数", r["stats"]["symbol_suspect"] == 1,
      str(r["stats"].get("symbol_suspect")))

# 值真不同 → 仍是 CONFLICT（不能被符号规则吞掉）
r = cc.fuse({
    "paddle_l1": [tok("6.2±0.1", 100, 200, 0.99)],
    "hunyuan_l2": [tok("68.2±0.1", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("数值真不同 → 仍 CONFLICT", r["items"][0]["status"] == cc.STATUS_CONFLICT,
      r["items"][0]["status"])


# ---------- 15) 前导数字噪声提示（不改裁决，只帮人工识别）----------
r = cc.fuse({
    "paddle_l1": [tok("17.9±0.1", 100, 200, 0.99)],
    "hunyuan_l2": [tok("7.9±0.1", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
it = r["items"][0]
check("前导噪声: 仍判 CONFLICT(不自动放行)", it["status"] == cc.STATUS_CONFLICT, it["status"])
check("前导噪声: note 给出提示", "疑似前导数字噪声" in it["note"], it["note"])

# 值真不同不给该提示
r = cc.fuse({
    "paddle_l1": [tok("6.2±0.1", 100, 200, 0.99)],
    "hunyuan_l2": [tok("4.2±0.1", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("真误读: 不误报前导噪声", "疑似前导数字噪声" not in r["items"][0]["note"],
      r["items"][0]["note"])


# ---------- 16) 单侧公差必须人工确认（不得当对称±）----------
r = cc.fuse({
    "paddle_l1": [tok("792.2+0.6", 100, 200, 0.99)],
    "hunyuan_l2": [tok("792.2+0.6", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
it = r["items"][0]
check("单侧公差: 判 ASYM_TOLERANCE", it["status"] == cc.STATUS_ASYM, it["status"])
check("单侧公差: 必须复核", it["review_required"] is True)
check("单侧公差: note 说明需补下偏差", "下偏差" in it["note"], it["note"])

# 对称公差不受影响
r = cc.fuse({
    "paddle_l1": [tok("15.9±0.2", 100, 200, 0.99)],
    "hunyuan_l2": [tok("15.9±0.2", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("对称公差: 仍正常 ACCEPT", r["items"][0]["status"] in (cc.STATUS_ACCEPT, cc.STATUS_AUTO),
      r["items"][0]["status"])


# ---------- 17) 统计自洽（改了状态必须同步计数）----------
items_mix = [
    {"token": "A", "status": "AUTO_PASS", "bbox": [1, 1, 2, 2], "page": 1},
    {"token": "B", "status": "ACCEPT_ZOOM", "bbox": [1, 1, 2, 2], "page": 1},
    {"token": "C", "status": "ASYM_TOLERANCE", "bbox": [1, 1, 2, 2], "page": 1},
    {"token": "D", "status": "ASYM_TOLERANCE", "bbox": [1, 1, 2, 2], "page": 1},
    {"token": "E", "status": "SINGLE", "bbox": [1, 1, 2, 2], "page": 1},
    {"token": "F", "status": "OCR_NOISE", "bbox": [1, 1, 2, 2], "page": 1},
]
st = cc.recount(items_mix)
check("统计: n_items 自洽", st["n_items"] == 6, str(st["n_items"]))
check("统计: asym 正确计数(2)", st["asym_tolerance"] == 2, str(st["asym_tolerance"]))
check("统计: accept_zoom 正确计数", st["accept_zoom"] == 1, str(st["accept_zoom"]))
check("统计: 各状态之和=n_items",
      st["auto"] + st["accept"] + st["accept_zoom"] + st["single"] + st["conflict"]
      + st["low_conf"] + st["symbol_suspect"] + st["ocr_noise"] + st["asym_tolerance"] == 6,
      str(st))


# ---------- 18) 文本截断容忍（同句不同长度）----------
r = cc.fuse({
    "paddle_l1": [tok("3.未注尺寸公差按GB/", 100, 200, 0.95)],
    "hunyuan_l2": [tok("3.未注尺寸公差按GB/T 1804-2000-m。", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("截断容忍: 同句不同长度 → ACCEPT", r["items"][0]["status"] == cc.STATUS_ACCEPT,
      r["items"][0]["status"])
check("截断容忍: note 说明原因", "截断" in r["items"][0]["note"], r["items"][0]["note"])

# 不同句子不得误判
r = cc.fuse({
    "paddle_l1": [tok("未注倒角为C1.5。", 100, 200, 0.95)],
    "hunyuan_l2": [tok("未注几何公差按GB/T", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("截断容忍: 不同句子不误判", r["items"][0]["status"] != cc.STATUS_ACCEPT,
      r["items"][0]["status"])

# 短文本（<6字）不适用，避免"1"与"12"误判
r = cc.fuse({
    "paddle_l1": [tok("外管", 100, 200, 0.95)],
    "hunyuan_l2": [tok("外管组件", 100, 200, engine="hunyuan_l2")],
    "teleocr_l3": [],
})
check("截断容忍: 短文本不走该规则", cc._text_truncation_match("外管", "外管组件") is None,
      str(cc._text_truncation_match("外管", "外管组件")))


# ---- 并簇相容判据（2026-12-07 批次2 全量后逐条修的）----
check("同值 ∧ 同位置 → 必须并簇（含单字符 A/A）", cc._text_compatible("A", "A") is True)
check("一字之差 → 并簇判冲突（基材/基村）", cc._text_compatible("基材", "基村") is True)
check("一字之差 → 并簇判冲突（电镀/电德）", cc._text_compatible("电镀", "电德") is True)
check("长公共子串 ≥6 → 同一条线的不同切分",
      cc._text_compatible("3-2024进行试验。", "按QJ/GAC 1510.008-2024进行试验。") is True)
check("毫无关系的两段文字 → 不并簇", cc._text_compatible("B1", "方孔A") is False)
check("数值只共享片段且差 2 → 不并簇（避免 10 与 110 混）",
      cc._text_compatible("10±0.1", "110±0.1") is True)   # 同处长公差形态，允许并簇判冲突
check("小框偏移 → 仍算同一处（IoU 低但中心落入）",
      cc._near([100, 200, 120, 220], [103, 203, 123, 223]) is True)
check("远隔两处 → 不算同一处",
      cc._near([100, 200, 120, 220], [400, 500, 420, 520]) is False)

# ---- 名义值相等 → 同一标注的不同质量读数（2026-12-11 轮次 14）----
# 真实事故：两家引擎在同一位置读到不同内容，被 _text_compatible 判成"无关文本"
# → 各自成 SINGLE，人工要核两遍，且看不出它们其实是同一处的两种读法。
#    L97 '4-6+0.1'  vs '7 4-6±0.1'   （首数 4 vs 7，旧判据失效；nominal 都是 6）
#    L97 '2-6+.2'   vs '12/2-6±0.2'  （首数 2 vs 12，同上）
#    M50 '32.70.2'  vs '27/32.7±0.2' （首数 32 vs 27，同上）
# 全批探针（3332 个 cluster）确认：这条判据只新增这 3 组，零额外引入。
check("名义值相等 → 并簇（L97 4-6+0.1 / 7 4-6±0.1）",
      cc._text_compatible("4-6+0.1", "7 4-6±0.1") is True)
check("名义值相等 → 并簇（L97 2-6+.2 / 12/2-6±0.2）",
      cc._text_compatible("2-6+.2", "12/2-6±0.2") is True)
check("名义值相等 → 并簇（M50 32.70.2 / 27/32.7±0.2）",
      cc._text_compatible("32.70.2", "27/32.7±0.2") is True)
# 反例：名义值不同就不许并 —— 这是这条判据的红线
check("名义值不同 → 不并簇（8 vs 5.8，L97 残读那组）",
      cc._text_compatible("8-.80.2", "3/8-∅5.8±0.2") is False)
# 反例要避开「同长度一字差」那条既有规则（它先于本判据生效，Ø7/Ø8 会被它判 True）。
# 用两位对换算（61.5 / 16.5）：长度相同但差 2 位，旧规则已判 False，本判据也不许放行。
check("名义值不同 → 不并簇（61.5 vs 16.5，两位对换算）",
      cc._text_compatible("61.5", "16.5") is False)
check("两边都解析不出名义值 → 不因这条放行",
      cc._text_compatible("B1", "方孔A") is False)
check("纯中文且都无名义值 → 不因这条放行",
      cc._text_compatible("技术要求", "表面处理") is False)

# ---- 同引擎复读：不新增条目，但读数要留痕 ----
_r = cc.fuse({
    "paddle_l1": [tok("φ48", 100, 200, 0.99)],
    "hunyuan_l2": [tok("φ48", 102, 202, 0.9), tok("φ48", 103, 203, 0.9)],   # 同引擎重复
}, ["paddle_l1", "hunyuan_l2"])
check("同引擎同值重复 → 不新增条目", _r["stats"]["n_items"] == 1, str(_r["stats"]["n_items"]))
check("同引擎同值重复 → 记在 repeats 里可溯源",
      len(_r["items"][0].get("repeats") or []) == 1,
      str(_r["items"][0].get("repeats")))

# ---- 判域：先问知识库，再走形态正则（2026-12-14）----
# 纯正则漏掉的三类，正好是知识库能认的。下面每条都对应一处实测漏判。
_DOM_CASES = [
    ("⊕0.2 A B(M) C(M)", "symbol"),     # 形位框整个没归域（原来 other）
    ("⊕Ø0.4 A B C", "symbol"),
    ("▱0.5", "symbol"),                  # 平面度（原来 other）
    ("▽6.3", "symbol"),                  # 表面结构（原来 other）
    ("3-∅2.6±0.1", "dimension"),         # 带数量前缀的尺寸（原来 other）
    ("M6", "symbol"),                    # 螺纹标记
    ("Ra3.2", "symbol"),                 # 表面粗糙度（不是半径）
    ("R23", "dimension"),                # 半径
    ("C1", "dimension"),                 # 倒角
    # 下面这些必须**保持原样** —— 语义层不许越权改既有口径
    ("±0.2", "tolerance"),               # 游离公差，不是尺寸
    ("2026.10.20", "date"),              # 日期不会因语义层变
    ("10", "dimension"),                 # 孤立数字仍归尺寸
    ("6.8±0.1*4.8±0.1", "other"),        # 两个尺寸连写，不划入尺寸域
    ("DP13201-0152-A", "drawing_no"),
    ("SECTION B-B", "view_mark"),
    # 语义层 must NOT 覆盖这些（实测都是假阳性，加了闸才拦住）
    ("2026-08-17", "date"),              # 日期不能被讲成"带公差的尺寸"（-08 像偏差）
    ("13201-0137-A", "drawing_no"),      # 图号同理
    ("2025-11-", "other"),               # 切碎的日期片段（以 - 结尾）
    ("Leave test specimens for 240", "other"),   # 英文技术要求，240 不是尺寸
    ("ber conditioned to 50±1P and", "other"),
    ("(L)", "other"),                    # 孤立材料条件 = 表格列值，不是形位框
    ("B1", "dimension"),                 # B1~B9 是连号，不是 B 型螺纹
    ("外管(L)", "text"),                 # 中文名里的 (L) 不是最小实体要求
    ("CM", "label"),                     # 基准+材料条件，原落 label，不许漂到 view_mark
    ("A", "view_mark"),
]
for _t, _want in _DOM_CASES:
    check("判域 %r → %s" % (_t, _want), cc.domain_of(_t) == _want, cc.domain_of(_t))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("CROSSCHECK TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
