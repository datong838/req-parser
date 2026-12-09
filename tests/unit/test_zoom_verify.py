# -*- coding: utf-8 -*-
"""test_zoom_verify.py — 高倍局部重读裁决（无 GPU 单测，注入假读数）。

覆盖：
  - 裁剪框数学（越界、留白、反向坐标）
  - 高倍文本清洗（"图中文字为：6.2±0.1" → "6.2±0.1"）
  - 裁决逻辑：与某方一致→采纳；都不一致→保持争议（不猜）
  - 修复层参与比对（8-3.20 与 8-3.2±0.1 归一后同键）
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import zoom_verify as zv  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ===== 裁剪框数学 =====
b = zv.crop_box([100, 200, 300, 260], 3509, 2481, pad=20)
check("裁剪: 正常加留白", b == (80, 180, 321, 281), str(b))

b = zv.crop_box([5, 5, 300, 60], 3509, 2481, pad=20)
check("裁剪: 越界钳到 0", b[0] == 0 and b[1] == 0, str(b))

b = zv.crop_box([3400, 2400, 3500, 2480], 3509, 2481, pad=20)
check("裁剪: 右/下越界钳住", b[2] <= 3509 and b[3] <= 2481, str(b))

b = zv.crop_box([300, 260, 100, 200], 3509, 2481, pad=0)   # 反向坐标
check("裁剪: 反向坐标自动纠正", b[0] < b[2] and b[1] < b[3], str(b))

# ===== 高倍文本清洗 =====
for raw, want in [("图中文字为：6.2±0.1", "6.2±0.1"),
                  ("图中文字是：∅0.4", "∅0.4"),
                  ("图中文字内容是：V8-3.2±0.1", "V8-3.2±0.1"),
                  ("6.2±0.1\n", "6.2±0.1")]:
    got = zv.clean_zoom_text(raw)
    check("清洗: %r → %r" % (raw[:14], want), want in got or got in want, got)

# ===== 裁决逻辑 =====
item = {"status": "CONFLICT", "token": "4.2±0.1", "bbox": [0, 0, 10, 10],
        "review_required": True, "note": "无多数",
        "votes": {"hunyuan_l2": "4.2±0.1", "paddle_l1": "6.2±0.1"}}
d = zv.decide(item, "6.2±0.1")
check("裁决: 与 L1 一致 → 采纳 L1", d["verdict"] == "confirm" and d["adopt"] == "paddle_l1", str(d))

d = zv.decide(item, "4.2±0.1")
check("裁决: 与 L2 一致 → 采纳 L2", d["verdict"] == "confirm" and d["adopt"] == "hunyuan_l2", str(d))

d = zv.decide(item, "9.9±0.3")
check("裁决: 都不一致 → unknown（不猜）", d["verdict"] == "unknown" and d["adopt"] is None, str(d))

# 修复参与比对：8-3.20 经 R? 修成 8-3.2±0.1 后应与高倍读数同键
item2 = {"status": "CONFLICT", "token": "8-3.2±0.1", "bbox": [0, 0, 10, 10],
         "votes": {"hunyuan_l2": "8-3.2±0.1", "paddle_l1": "8-3.20"}}
d2 = zv.decide(item2, "8-3.2±0.1")
check("裁决: 修复层参与比对", d2["verdict"] == "confirm" and d2["adopt"] == "hunyuan_l2", str(d2))

# 符号歧义：高倍确认 ∅ 存在 → 采纳带 ∅ 的一方
item3 = {"status": "SYMBOL_SUSPECT", "token": "∅0.4", "bbox": [0, 0, 10, 10],
         "review_required": True, "note": "符号域不一致",
         "votes": {"hunyuan_l2": "∅0.4", "paddle_l1": "0.4"}}
d3 = zv.decide(item3, "∅0.4")
check("裁决: 符号歧义被高倍确认", d3["verdict"] == "confirm" and d3["adopt"] == "hunyuan_l2", str(d3))

# 放大读数混入其他数值（真实反例："10 6.2±0.1"）
d5 = zv.decide(item, "10 6.2±0.1")
check("裁决: 混入其它数字仍能命中(10 6.2±0.1→采纳L1)",
      d5["verdict"] == "confirm" and d5["adopt"] == "paddle_l1", str(d5))

# 保险：无关数字不得误撞（放大图混入粗糙度 10，而双方都是 48）
item_w = {"status": "CONFLICT", "token": "48", "bbox": [0, 0, 10, 10],
          "review_required": True, "note": "无多数",
          "votes": {"hunyuan_l2": "48", "paddle_l1": "84"}}
d6 = zv.decide(item_w, "10 48")
check("保险: 裸数字候选不误撞无关值", d6["verdict"] == "confirm" and d6["adopt"] == "hunyuan_l2",
      str(d6))

# 单源升格门槛：裸数字不得升格（实测 M→T、3→3 都不可靠）
single_item = {"status": "SINGLE", "token": "3", "bbox": [0, 0, 10, 10],
               "review_required": True, "note": "仅1家读到",
               "votes": {"paddle_l1": "3"}}
d7 = zv.decide(single_item, "3")
check("单源门槛: 裸数字不升格(weak)", d7["verdict"] == "weak", str(d7))

single_dim = {"status": "SINGLE", "token": "9.7±0.1", "bbox": [0, 0, 10, 10],
              "review_required": True, "note": "仅1家读到",
              "votes": {"paddle_l1": "9.7±0.1"}}
d8 = zv.decide(single_dim, "F 14 9.7±0.1")
check("单源门槛: 带公差尺寸可升格", d8["verdict"] == "confirm", str(d8))

# 单字/文字精确一致 = 强证据，允许升格
for tok in ("M", "C", "CM"):
    it_txt = {"status": "SINGLE", "token": tok, "bbox": [0, 0, 10, 10],
              "review_required": True, "note": "仅1家读到", "votes": {"paddle_l1": tok}}
    dt = zv.decide(it_txt, tok)
    check("单源门槛: 文字 %r 精确一致可升格" % tok, dt["verdict"] == "confirm", str(dt))
# 但 zoom 读成别的（M→T）必须拦下
it_t = {"status": "SINGLE", "token": "M", "bbox": [0, 0, 10, 10],
        "review_required": True, "note": "仅1家读到", "votes": {"paddle_l1": "M"}}
dt2 = zv.decide(it_t, "T")
check("单源门槛: M 被读成 T → unknown", dt2["verdict"] == "unknown", str(dt2))

# 争议项不受门槛影响（本来就是两方对峙）
d9 = zv.decide(item, "6.2±0.1")
check("争议项仍可确认(不受单源门槛影响)", d9["verdict"] == "confirm", str(d9))

# 非对称公差铁证（实测：792.2±0.6 vs zoom 792.2+0.6，图纸实为 +0.6/-0）
item_asym = {"status": "SINGLE", "token": "792.2±0.6", "bbox": [0, 0, 10, 10],
             "review_required": True, "note": "仅1家读到",
             "votes": {"paddle_l1": "792.2±0.6", "hunyuan_l2": "792.2+0.6"}}
da = zv.decide(item_asym, "792.2+0.6")
check("非对称: ± vs + 且 zoom 为单侧 → asym_suspect", da["verdict"] == "asym_suspect", str(da))
out_asym = zv.apply([(item_asym, da, "792.2+0.6")], [item_asym])
check("非对称: 回写为 ASYM_TOLERANCE", out_asym[0]["status"] == "ASYM_TOLERANCE",
      out_asym[0]["status"])
check("非对称: 必须复核", out_asym[0]["review_required"] is True)

# 单 vote 形态（簇里只有 L1 的 ±，zoom 读到 +x）也要触发
item_asym2 = {"status": "SINGLE", "token": "792.2±0.6", "bbox": [0, 0, 10, 10],
              "review_required": True, "note": "仅1家读到",
              "votes": {"paddle_l1": "792.2±0.6"}}
da2 = zv.decide(item_asym2, "792.2+0.6")
check("非对称: 单vote形态也识别", da2["verdict"] == "asym_suspect", str(da2))

# 普通单源尺寸不得误判为不对称
item_norm = {"status": "SINGLE", "token": "15.9±0.2", "bbox": [0, 0, 10, 10],
             "review_required": True, "note": "仅1家读到", "votes": {"paddle_l1": "15.9±0.2"}}
d_norm = zv.decide(item_norm, "17 15.9±0.2")
check("非对称: 对称公差+边框数字不误判", d_norm["verdict"] == "confirm", str(d_norm))

# 空读数
d4 = zv.decide(item, "")
check("裁决: 空读数 skip", d4["verdict"] == "skip", str(d4))

# ===== apply 回写 =====
items = [dict(item), dict(item3)]
res = [(items[0], zv.decide(items[0], "6.2±0.1"), "6.2±0.1"),
       (items[1], zv.decide(items[1], "∅0.4"), "∅0.4")]
out = zv.apply(res, items)
check("回写: 确认项升 ACCEPT_ZOOM", out[0]["status"] == "ACCEPT_ZOOM", out[0]["status"])
check("回写: 不再需要人工", out[0]["review_required"] is False)
check("回写: 采用被确认读法", out[0]["token"] == "6.2±0.1", out[0]["token"])
check("回写: 保留原分歧于 note", "原分歧" in out[0]["note"], out[0]["note"])
check("回写: 记录第三方读数", out[1].get("zoom_text") == "∅0.4", str(out[1].get("zoom_text")))

# unknown 项保持争议
items2 = [dict(item)]
res2 = [(items2[0], zv.decide(items2[0], "9.9±0.3"), "9.9±0.3")]
out2 = zv.apply(res2, items2)
check("回写: unknown 保持 RESCONFLICT", out2[0]["status"] == "CONFLICT", out2[0]["status"])
check("回写: unknown 仍需人工", out2[0]["review_required"] is True)

# ===== 裁剪产物真实生成 =====
try:
    from PIL import Image
    tmp = tempfile.mkdtemp()
    p = os.path.join(tmp, "t.png")
    Image.new("L", (400, 300), 255).save(p)
    pairs = zv.make_crops(p, [{"bbox": [50, 50, 150, 110]}, {"bbox": [300, 250, 380, 290]}],
                          tmp, pad=10, scale=3)
    check("裁剪: 生成两张图", len(pairs) == 2 and all(os.path.exists(x[1]) for x in pairs))
    w, h = Image.open(pairs[0][1]).size
    check("裁剪: 放大 3 倍生效", w > 300 and h > 150, "%dx%d" % (w, h))
except ImportError:
    check("裁剪: PIL 可用", False)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("ZOOM_VERIFY TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
