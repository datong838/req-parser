# -*- coding: utf-8 -*-
"""正误图差分检出（src/diff_detect.py）的单元测试。

设计依据（2026-11-26 实测）：
- 同图两次 L1 OCR 输出**逐条完全一致** → 文本差分的噪声基线为 0
- T01 正误两图纸型不同（A3 vs A4，√2 等比）→ 必须用**比例坐标**对齐
  （实测同文本对的中位距离 0.0005，几乎重合）
- 值比较必须**严格**：`φ42 H7` vs `φ42 h7` 的大小写差异正是纠错点本身，
  若用宽松键会漏检 → 这是本模块最关键的设计约束

测试只测"该报的报了 / 不该报的没报"，两边都要有。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import diff_detect as dd  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def tok(text, x, y, w=100, h=40, engine="paddle_l1"):
    return {"text": text, "bbox": [x, y, x + w, y + h], "conf": 0.99,
            "page": 1, "engine": engine}


# 画布：用 1000x1000 方便心算
W = H = 1000

# ============ 1. 基础三态 ============
ok = [tok("φ72", 200, 200), tok("φ42 H7", 400, 400), tok("AL6063", 600, 600)]
ng = [tok("φ42 h7", 400, 400), tok("AL6063", 600, 600), tok("110", 800, 800)]

r = dd.diff(ok, ng, (W, H), (W, H))
check("差分: changed 检出大小写差异 φ42 H7 → φ42 h7",
      len(r["changed"]) == 1 and r["changed"][0]["ok_text"] == "φ42 H7",
      str(r["changed"]))
check("差分: missing 检出 φ72 缺失",
      len(r["missing"]) == 1 and r["missing"][0]["text"] == "φ72", str(r["missing"]))
check("差分: extra 检出多出的 110",
      len(r["extra"]) == 1 and r["extra"][0]["text"] == "110", str(r["extra"]))
check("差分: 相同项不进任何桶",
      all("AL6063" not in str(b) for b in (r["changed"], r["missing"], r["extra"])))

# ============ 2. 严格比较（不能被符号归一吃掉） ============
r2 = dd.diff([tok("φ42 H7", 100, 100)], [tok("φ42 h7", 100, 100)], (W, H), (W, H))
check("严格: H7 vs h7 必须报差异（这是真纠错点）", len(r2["changed"]) == 1,
      str(r2["changed"]))

r3 = dd.diff([tok("15.9±0.2", 100, 100)], [tok("15.9+0.2", 100, 100)], (W, H), (W, H))
check("严格: ± vs + 必须报差异", len(r3["changed"]) == 1, str(r3["changed"]))

r4 = dd.diff([tok("8×42×48×8 EQS", 100, 100)], [tok("□8×42×48×8 EQS", 100, 100)],
             (W, H), (W, H))
check("严格: 花键符号改矩形符号要报", len(r4["changed"]) == 1, str(r4["changed"]))

# 无害格式差异不应报（空白/全半角空格差异不是纠错点）
r5 = dd.diff([tok("AL 6063", 100, 100)], [tok("AL  6063", 100, 100)], (W, H), (W, H))
check("宽松: 纯空白差异不算差异", len(r5["changed"]) == 0, str(r5["changed"]))

# ============ 3. 位置配对：超容差不算同一条 ============
# 相对距离 0.2 远超容差 → 应是 MISSING + EXTRA，不是 CHANGED
r6 = dd.diff([tok("φ72", 100, 100)], [tok("φ73", 700, 700)], (W, H), (W, H))
check("配对: 位置相距很远 → missing+extra（不是 changed）",
      len(r6["changed"]) == 0 and len(r6["missing"]) == 1 and len(r6["extra"]) == 1,
      "changed=%d missing=%d extra=%d" % (len(r6["changed"]), len(r6["missing"]),
                                          len(r6["extra"])))

# 容差内的小抖动仍算同一条
r7 = dd.diff([tok("160", 500, 500)], [tok("160", 512, 506)], (W, H), (W, H))
check("配对: 容差内抖动算同一条且无差异", len(r7["changed"]) == 0 and not r7["missing"],
      str(r7))

# ============ 4. 一对一配对（不能一个配两个） ============
ok8 = [tok("A", 500, 500)]
ng8 = [tok("B", 505, 500), tok("C", 495, 500)]
r8 = dd.diff(ok8, ng8, (W, H), (W, H))
check("配对: 一对一（changed 1 + extra 1）",
      len(r8["changed"]) == 1 and len(r8["extra"]) == 1,
      "changed=%d extra=%d" % (len(r8["changed"]), len(r8["extra"])))

# ============ 4b. 密集区文本锚定（T01 真实踩坑） ============
# 错误图把一组标注整体左移，导致"真配对"距离(0.048) 大于"错配"距离(0.018)。
# 纯距离贪心会选错 → 必须靠文本相似度锚定。
# 正确图: φ48 H10 @(0.40,0.40)   φ42 H7 @(0.45,0.40)
# 错误图: φ48 H10 @(0.35,0.40)   φ42 h7 @(0.38,0.40)   ← 整组左移
ok4b = [tok("φ48 H10", 400, 400), tok("φ42 H7", 450, 400)]
ng4b = [tok("φ48 H10", 350, 400), tok("φ42 h7", 380, 400)]
r4b = dd.diff(ok4b, ng4b, (W, H), (W, H))
check("文本锚定: 只报 φ42 H7→φ42 h7 这一处改动",
      len(r4b["changed"]) == 1 and r4b["changed"][0]["ok_text"] == "φ42 H7"
      and r4b["changed"][0]["ng_text"] == "φ42 h7", str(r4b["changed"]))
check("文本锚定: φ48 H10 不被错配（无 missing/extra）",
      not r4b["missing"] and not r4b["extra"], str([r4b["missing"], r4b["extra"]]))
check("文本锚定: 改动被识别为符号差异(H7 vs h7)",
      r4b["changed"][0]["signal"] == dd.SIGNAL_SYMBOL, r4b["changed"][0]["signal"])

# 单字符不参与文本锚定（避免 `1` 与 `1` 在远处被强行配对）
ok4c = [tok("1", 100, 100, w=20, h=20)]
ng4c = [tok("1", 900, 900, w=20, h=20)]
r4c = dd.diff(ok4c, ng4c, (W, H), (W, H))
check("文本锚定: 短文本不走宽容差（远处 1 不配对）",
      not r4c["changed"] and len(r4c["missing"]) == 1 and len(r4c["extra"]) == 1,
      str(r4c["stats"]))

# ============ 4c. OCR 字形变体（肉眼核对确认的非改动）============
# 实测 T01：正确图 `30°` 被 OCR 读成 `30/0`，错误图读成 `300`；
# 切图肉眼核对两图实际完全相同 → 这类"只差分隔符/度符号"不能当纠错点。
r4d = dd.diff([tok("30/0", 100, 100)], [tok("300", 100, 100)], (W, H), (W, H))
check("字形变体: 30/0 vs 300 判 VARIANT",
      r4d["changed"] and r4d["changed"][0]["signal"] == dd.SIGNAL_VARIANT,
      str(r4d["changed"]))
check("字形变体: 置信度 low", r4d["changed"][0]["confidence"] == "low",
      str(r4d["changed"][0].get("confidence")))

# 但 × → □ 是真实改动（形状符号不同），不是变体
r4e = dd.diff([tok("8×42×48×8", 100, 100)], [tok("□8×42×48×8", 100, 100)], (W, H), (W, H))
check("字形变体: × → □ 仍判 SYMBOL（真改动）",
      r4e["changed"][0]["signal"] == dd.SIGNAL_SYMBOL, str(r4e["changed"]))

# 数值变了不能当变体
r4f = dd.diff([tok("30.2", 100, 100)], [tok("30.5", 100, 100)], (W, H), (W, H))
check("字形变体: 30.2 vs 30.5 仍判 NUMERIC",
      r4f["changed"][0]["signal"] == dd.SIGNAL_NUMERIC, str(r4f["changed"]))

# ============ 5. 纸型不同：比例坐标仍能配对 ============
# 同一内容画在 2000x2000 与 1000x1000 上 → 比例坐标一致，应无差异。
# 注意：字号也随纸型等比缩放（200x80 vs 100x40），否则中心会偏移——
# 初版 fixture 两边都用 100x40，导致相对中心差 0.027 而误判，是实现正确、fixture 错。
ok9 = [tok("φ42 H7", 800, 800, w=200, h=80)]
ng9 = [tok("φ42 H7", 400, 400, w=100, h=40)]
r9 = dd.diff(ok9, ng9, (2000, 2000), (1000, 1000))
check("纸型: 尺度不同但比例一致 → 不算差异",
      not r9["changed"] and not r9["missing"] and not r9["extra"], str(r9))
check("纸型: 记录两图尺寸差异（供报告披露）",
      r9["page"]["size_mismatch"] is True, str(r9["page"]))

# ============ 6. 印章杂字：同位置纯 CJK 变化 → 标噪声嫌疑，不丢 ============
ok10 = [tok("夏勇", 100, 100, w=60, h=30), tok("φ48 H10", 500, 500)]
ng10 = [tok("关", 102, 101, w=20, h=30), tok("φ48 H10", 500, 500)]
r10 = dd.diff(ok10, ng10, (W, H), (W, H))
check("噪声: 印章杂字变化仍记录在 changed（不丢）", len(r10["changed"]) == 1,
      str(r10["changed"]))
check("噪声: 被标 noise_suspect",
      r10["changed"][0]["signal"] == dd.SIGNAL_NOISE,
      str(r10["changed"][0].get("signal")))
check("噪声: 统计里单列 noise 计数", r10["stats"]["noise"] == 1, str(r10["stats"]))

# 但含数字的差异不能被当噪声
ok11 = [tok("φ72", 100, 100)]
ng11 = [tok("φ73", 100, 100)]
r11 = dd.diff(ok11, ng11, (W, H), (W, H))
check("噪声: 含数字的差异不判噪声",
      r11["changed"][0]["signal"] != dd.SIGNAL_NOISE, str(r11["changed"][0]))

# ============ 7. 布局不一致 → fail-closed 报警 ============
# 构造：大量项都对不上（模拟"两图不是同一张图纸"）
ok12 = [tok("A%d" % i, 100 + i * 50, 100) for i in range(6)]
ng12 = [tok("B%d" % i, 100 + i * 50, 800) for i in range(6)]
r12 = dd.diff(ok12, ng12, (W, H), (W, H))
check("fail-closed: 布局严重不一致 → reliable=False",
      r12["stats"]["reliable"] is False, str(r12["stats"]))
check("fail-closed: 给出原因",
      "布局" in r12["stats"].get("unreliable_reason", ""),
      r12["stats"].get("unreliable_reason"))

# 正常情况应 reliable=True
check("fail-closed: 正常差分 reliable=True", r["stats"]["reliable"] is True, str(r["stats"]))

# ============ 8. 空输入 ============
r13 = dd.diff([], [], (W, H), (W, H))
check("空: 两边都空 → 无差异且标记 empty",
      not r13["changed"] and r13["stats"].get("empty") is True, str(r13["stats"]))
r14 = dd.diff([], [tok("φ72", 100, 100)], (W, H), (W, H))
check("空: 一边空 → 全部记为 extra", len(r14["extra"]) == 1, str(r14["extra"]))

# ============ 9. 确定性（同输入同输出） ============
import json as _json
sig = [_json.dumps(dd.diff(ok, ng, (W, H), (W, H))["stats"], sort_keys=True)
       for _ in range(3)]
check("确定性: 三次完全一致", len(set(sig)) == 1)

# ============ 10. 输出可排序（给人工看要稳定顺序） ============
keys = [(c["signal"], round(c["ok_bbox"][1]), round(c["ok_bbox"][0])) for c in r["changed"]]
check("排序: changed 按信号+位置稳定排序", keys == sorted(keys), str(keys))

print("-" * 56)
print("DIFF_DETECT TEST %d/%d" % (_n[0] - len(_fail), _n[0]))
if _fail:
    print("FAILED:", _fail)
    sys.exit(1)
