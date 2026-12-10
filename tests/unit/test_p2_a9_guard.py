# -*- coding: utf-8 -*-
"""A9 竖排重读的「数值语义闸」单元回归（2026-12-10 M50 golden 回归事故）。

事故样本全部来自 2026-12-10 批次2 全批复跑的真实产物：
  · `p2/reads_raw_p2.json`（A9 落盘**之前**的原始票）里两条都是对的：
      hunyuan_l2 `27/32.7±0.2`、paddle_l1 `32.70.2`；
  · 交付出去的合同里却变成 `732.7±0.2`，且两票**一模一样**（假一致）。
  同批还有 `3/4-5.2±0.1` → `34-5.2±0.1`。
两条都让 golden 从 100% 掉到 91%（`[27]32.7±0.2`、`[3]4-5.2±0.1`）。

本测试锁死闸门判据：已读出的数值语义不许被重读改掉，
但「补符号 / 去污染 / 新增公差」这类**只有增益**的重读必须继续放行。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import p2_hardspots as P  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# M50 p2 上这条竖排标注的真实 bbox：宽 42 / 高 212（aspect 5.0）
VERT_BOX = [1490.0, 990.0, 1533.0, 1202.0]
HORZ_BOX = [926.0, 572.0, 1144.0, 710.0]      # M50 p1 #1 的横排框


class FakeEngine(object):
    """确定性假引擎：不管喂什么图都返回固定串（A9 只调 recognize(pil)->str）。"""

    def __init__(self, out):
        self.out = out

    def recognize(self, _pil):
        return self.out


def _img():
    from PIL import Image
    # 画布必须装得下真实 bbox（M50 p2 是 3508×2481 的 300dpi 渲染），
    # 否则 re_read_vertical 先判 A9_BAD_BOX，测不到闸门。
    return Image.new("L", (3600, 2500), 255)


def _tok(text, bbox, src="hunyuan_l2"):
    return {"text": text, "bbox": list(bbox), "source": src, "page": 2}


# ---------------------------------------------------------------- 1. 判据：事故两条必须拒收
d, rc = P.a9_destructive("27/32.7±0.2", "732.7±0.2")
check("27/32.7 被吃成 732.7 → 拒收", d and rc == "A9_NUMERIC_CHANGED", "%s/%s" % (d, rc))

d, rc = P.a9_destructive("3/4-5.2±0.1", "34-5.2±0.1")
check("3/4-5.2 处数变 34 → 拒收", d and rc == "A9_NUMERIC_CHANGED", "%s/%s" % (d, rc))

d, rc = P.a9_destructive("32.70.2", "732.7±0.2")
check("paddle 32.70.2 被吃成 732.7 → 拒收", d and rc == "A9_NUMERIC_CHANGED", "%s/%s" % (d, rc))

d, rc = P.a9_destructive("6.5±0.1", "6.5±")
check("公差被抹掉 → 拒收", d and rc == "A9_TOL_CHANGED", "%s/%s" % (d, rc))

d, rc = P.a9_destructive("6.5±0.1", "6.5±0.2")
check("公差值被改 → 拒收", d and rc == "A9_TOL_CHANGED", "%s/%s" % (d, rc))

d, rc = P.a9_destructive("10.1", "101")
check("小数点被吃掉（10.1→101）→ 拒收", d and rc == "A9_NUMERIC_CHANGED", "%s/%s" % (d, rc))

d, rc = P.a9_destructive("10-3.5±0.1", "3.5±0.1")
check("处数前缀被丢掉（10-3.5→3.5）→ 拒收", d and rc == "A9_NUMERIC_CHANGED", "%s/%s" % (d, rc))

# ---------------------------------------------------------------- 2. 只增不减的重读必须放行
for old, new, why in (
    ("27/32.7±0.2", "32.7±0.2", "剥掉容器序号（去污染）"),
    ("3/4-5.2±0.1", "4-5.2±0.1", "剥掉容器序号（保留处数 4）"),
    ("26/10.1±0.2", "10.1±0.2", "剥掉容器序号"),
    ("5.2±0.1", "Ø5.2±0.1", "补 Ø 符号"),
    ("V∅5.2±0.1", "Ø5.2±0.1", "▽V 误读归一"),
    ("6.5", "6.5±0.1", "补出公差（新增信息）"),
    ("176-\n07±0.1", "176-07±0.1", "竖排换行接续（原串读不出）"),
    # L97 2026-12-10 实测：竖排尾数黏了垃圾，重读把它读干净 —— 必须放行，
    # 否则会把原本 2/2 一致的条目打回单源（该需求标注待人工 +8）。
    ("17.3101", "17.3±0.1", "去尾部垃圾（17.3101→17.3）"),
    ("15.301", "15.3±0.1", "去尾部垃圾（15.301→15.3）"),
    ("10.1", "10.1", "读法没变"),
):
    d, rc = P.a9_destructive(old, new)
    check("放行：%s  %r→%r" % (why, old, new), not d, rc)

# ---------------------------------------------------------------- 3. 原来读不出来的，交给重读去救
check("原串为空 → 不判破坏", P.a9_destructive("", "732.7±0.2") == (False, ""))

# ---------------------------------------------------------------- 4. 集成：enhance 保持原读数并留痕
tk = _tok("27/32.7±0.2", VERT_BOX)
out = P.enhance_vertical_tokens([tk], _img(), FakeEngine("732.7±0.2"))
check("拒收后 text 不变", tk["text"] == "27/32.7±0.2", tk["text"])
check("拒收留痕 p2_vertical_keep_original",
      (tk.get("p2_vertical_keep_original") or {}).get("reread") == "732.7±0.2"
      and tk["p2_vertical_keep_original"]["reason"] == "A9_NUMERIC_CHANGED"
      and tk["p2_vertical_keep_original"]["old"] == "27/32.7±0.2",
      str(tk.get("p2_vertical_keep_original")))
check("拒收不打 +p2_a9_reread 来源戳", "+p2_a9_reread" not in (tk.get("source") or ""), tk.get("source"))
check("拒收不丢条目（仍在原列表里）", len(out) == 1)

# ---------------------------------------------------------------- 5. 假一致：两家的原始票不能被覆盖成同一串
a = _tok("27/32.7±0.2", VERT_BOX, src="hunyuan_l2")
b = _tok("32.70.2", VERT_BOX, src="paddle_l1")
P.enhance_vertical_tokens([a, b], _img(), FakeEngine("732.7±0.2"))
check("A9 不再制造假一致（两家串仍不同）", a["text"] != b["text"],
      "%r vs %r" % (a["text"], b["text"]))

# ---------------------------------------------------------------- 6. 合法重读仍然生效（不许把 A9 打死）
tk = _tok("5.2±0.1", VERT_BOX)
P.enhance_vertical_tokens([tk], _img(), FakeEngine("Ø5.2±0.1"))
check("补符号重读生效", tk["text"] == "Ø5.2±0.1", tk["text"])
check("生效时记 p2_vertical_from", tk.get("p2_vertical_from") == "5.2±0.1", str(tk.get("p2_vertical_from")))
check("生效时打 +p2_a9_reread", "+p2_a9_reread" in (tk.get("source") or ""), tk.get("source"))

# ---------------------------------------------------------------- 7. 横排 token 不碰
tk = _tok("105.2±0.1", HORZ_BOX)
P.enhance_vertical_tokens([tk], _img(), FakeEngine("732.7±0.2"))
check("横排 token 不被重读", tk["text"] == "105.2±0.1" and not tk.get("p2_vertical"), tk["text"])

# ---------------------------------------------------------------- 8. 重读空 → 只标记不猜数
tk = _tok("6.5±0.1", VERT_BOX)
P.enhance_vertical_tokens([tk], _img(), FakeEngine(""))
check("重读空只打 unresolved", tk["text"] == "6.5±0.1" and tk.get("p2_vertical_unresolved") == "A9_EMPTY",
      str(tk.get("p2_vertical_unresolved")))

# ---------------------------------------------------------------- 9. 闸门可单独关掉（回退开关）
_old_guard = P.CFG["A9_GUARD"]
try:
    P.CFG["A9_GUARD"] = False
    tk = _tok("27/32.7±0.2", VERT_BOX)
    P.enhance_vertical_tokens([tk], _img(), FakeEngine("732.7±0.2"))
    check("P2_A9_GUARD=0 时闸门关闭（可回退）", tk["text"] == "732.7±0.2", tk["text"])
finally:
    P.CFG["A9_GUARD"] = _old_guard

# ---------------------------------------------------------------- 汇总
ok = sum(1 for _, c, _ in results if c)
for name, cond, detail in results:
    if not cond:
        print("FAIL %s  %s" % (name, detail))
print("P2A9 TEST %d/%d" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
