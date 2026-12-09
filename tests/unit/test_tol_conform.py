# -*- coding: utf-8 -*-
"""test_tol_conform.py — 公差合规自检：方向性是核心（紧=安全，松=危险）。

首版把"不等于任何一列"一律判可疑，Blanc 页1 出了 21/29 可疑——全是**偏紧**的正常标注。
本组用例把三条判定（等档/更紧/更松）与配对规则钉死。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import tol_conform as tc  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


TABLE = {"zones": ["bottom"], "n": 3, "columns": ["√", "A"], "entries": [
    {"range": ">0~6", "lo": 0.0, "hi": 6.0, "lo_open": True, "hi_open": False,
     "tolerances": [{"raw": "±0.08", "sign": "±", "value": 0.08},
                    {"raw": "±0.14", "sign": "±", "value": 0.14}]},
    {"range": "6~30", "lo": 6.0, "hi": 30.0, "lo_open": False, "hi_open": False,
     "tolerances": [{"raw": "±0.1", "sign": "±", "value": 0.1},
                    {"raw": "±0.2", "sign": "±", "value": 0.2}]},
    {"range": ">30~120", "lo": 30.0, "hi": 120.0, "lo_open": True, "hi_open": False,
     "tolerances": [{"raw": "±0.2", "sign": "±", "value": 0.2},
                    {"raw": "±0.3", "sign": "±", "value": 0.3}]},
]}


def dim(token, nominal, up, low=None, mode="sym", bbox=None, page=1, iid="I0001",
        domain="dimension"):
    return {"id": iid, "token": token, "domain": domain, "page": page,
            "bbox": bbox or [0, 0, 10, 10],
            "dimension": {"nominal": nominal, "mode": mode,
                          "upper": up, "lower": low, "raw": token}}


# ===== 三条判定 =====
r = tc.check([dim("22.1±0.1", "22.1", "+0.1", "-0.1")], [TABLE])
check("等档: ±0.1 命中 √ 列 → exact", r["exact"] == 1 and r["suspect"] == 0, str(r))

r = tc.check([dim("22.1±0.05", "22.1", "+0.05", "-0.05")], [TABLE])
check("更紧: ±0.05 严于 ±0.2 → tighter（合法，不算错）",
      r["tighter"] == 1 and r["suspect"] == 0, str(r))

r = tc.check([dim("22.1±0.3", "22.1", "+0.3", "-0.3")], [TABLE])
check("更松: ±0.3 松于最松 ±0.2 → suspect", r["suspect"] == 1, str(r))
check("更松: note 说清档位与允许值",
      "6~30" in r["suspects"][0]["note"] and "±0.2" in r["suspects"][0]["note"],
      r["suspects"][0]["note"])

# ===== 不对称公差：上下界分别比档（RP-04）=====
# +x/-y 两侧各比一次；任一侧松于该档最松列 → suspect 并点名是哪一侧。
# 不能拿"两侧平均"或"带符号总和"糊过去：+0.4/0 上限松、下限紧，平均下来没事。
r = tc.check([dim("22.1+0.2/-0.1", "22.1", "+0.2", "-0.1", mode="asym")], [TABLE])
check("不对称: 上 0.2/下 0.1 都在 √A 列 → exact",
      r["checked"] == 1 and r["asym"] == 1 and r["exact"] == 1, str(r))

r = tc.check([dim("22.1+0.05/-0.02", "22.1", "+0.05", "-0.02", mode="asym")], [TABLE])
check("不对称: 两侧都严于最松 ±0.2 → tighter",
      r["checked"] == 1 and r["tighter"] == 1 and r["suspect"] == 0, str(r))

r = tc.check([dim("8.5+0.4/0", "8.5", "+0.4", "0", mode="asym")], [TABLE])
check("不对称: +0.4/0 上限超 ±0.2 → suspect（不再整条跳过）",
      r["suspect"] == 1 and r["checked"] == 1, str(r))
check("不对称: note 点名上偏差、不把 0 下偏差算松",
      "上偏差" in r["suspects"][0]["note"] and "下偏差" not in r["suspects"][0]["note"],
      r["suspects"][0]["note"])
check("不对称: suspects 带 sides/tol_lower，人工能看出哪侧松",
      r["suspects"][0]["sides"] == ["upper"] and r["suspects"][0]["tol_lower"] == 0.0,
      str(r["suspects"][0]))

r = tc.check([dim("22.1+0.1/-0.5", "22.1", "+0.1", "-0.5", mode="asym")], [TABLE])
check("不对称: 下偏差 0.5 超 → suspect 且只点名下偏差",
      r["suspect"] == 1 and r["suspects"][0]["sides"] == ["lower"]
      and "下偏差" in r["suspects"][0]["note"], str(r["suspects"][0]))

# ===== 单侧/角度/形位：只记录，不进判定（RP-04）=====
r = tc.check([dim("5+0.15", "5", "+0.15", None, mode="one")], [TABLE])
check("单侧: 下偏差缺失 → 不判、记 one_sided",
      r["checked"] == 0 and r["suspect"] == 0
      and r["recorded"] == 1 and r["recorded_kinds"] == {"one_sided": 1}, str(r))

r = tc.check([dim("45°±0.5°", "45", "+0.5", "-0.5")], [TABLE])
check("角度: 尺寸域的角度公差 → 只记 angle，不拿线性表判",
      r["checked"] == 0 and r["recorded_kinds"] == {"angle": 1}, str(r))

r = tc.check([dim("⊥0.05", None, None, None, mode="none", domain="tolerance")], [TABLE])
check("形位: ⊥0.05 → 只记 form",
      r["checked"] == 0 and r["recorded_kinds"] == {"form": 1}, str(r))

r = tc.check([dim("6. 韦伯硬度≥12°。", None, None, None, mode="none", domain="text")],
             [TABLE])
check("技术要求里的度数不算角度公差（不进 recorded）",
      r["recorded"] == 0 and r["checked"] == 0, str(r))

# ===== 计数不变量：checked 分项和 + recorded 分项和（foundation_check 也按此断言）=====
mixed = [
    dim("22.1±0.1", "22.1", "+0.1", "-0.1"),
    dim("8.5+0.4/0", "8.5", "+0.4", "0", mode="asym", iid="I0002"),
    dim("5+0.15", "5", "+0.15", None, mode="one", iid="I0003"),
    dim("45°±0.5°", "45", "+0.5", "-0.5", iid="I0004"),
]
r = tc.check(mixed, [TABLE])
check("不变量: checked = exact+tighter+suspect+out_of_range",
      r["checked"] == r["exact"] + r["tighter"] + r["suspect"] + r["out_of_range"],
      str(r))
check("不变量: recorded = sum(recorded_kinds)",
      r["recorded"] == sum(r["recorded_kinds"].values()), str(r))
check("不变量: asym ≤ checked", r["asym"] <= r["checked"], str(r))

# ===== 超档 =====
r = tc.check([dim("500±0.1", "500", "+0.1", "-0.1")], [TABLE])
check("超档: 500 不在任何档 → out_of_range 且不算可疑",
      r["out_of_range"] == 1 and r["suspect"] == 0, str(r))

# ===== 配对：独立 ± 回配左侧尺寸（Blanc 真实坐标）=====
items = [
    {"id": "I0001", "token": "310.2", "domain": "dimension", "page": 1,
     "bbox": [1166, 303, 1298, 346],
     "dimension": {"nominal": "310.2", "mode": "plain", "upper": None, "lower": None,
                   "raw": "310.2"}},
    {"id": "I0002", "token": "±0.2", "domain": "tolerance", "page": 1,
     "bbox": [1315, 309, 1403, 340]},
]
pairs = tc.pair_tolerances(items)
check("配对: 同排右侧 ±0.2 配给 310.2", len(pairs) == 1 and pairs[0]["tol"] == 0.2,
      str(pairs))
r = tc.check(items, [{"zones": ["bottom"], "n": 3, "columns": ["A"],
                      "entries": [{"range": ">300~600", "lo": 300.0, "hi": 600.0,
                                   "lo_open": True, "hi_open": False,
                                   "tolerances": [{"raw": "±0.4", "sign": "±", "value": 0.4}]}]}])
check("配对: 310.2 ±0.2 比 ±0.4 紧 → tighter", r["tighter"] == 1, str(r))

# 公差在尺寸左侧或离得远 → 不配
far = [dict(items[0]), {"id": "I0003", "token": "±0.2", "domain": "tolerance", "page": 1,
                        "bbox": [100, 309, 200, 340]}]
check("配对: 在左侧不配", tc.pair_tolerances(far) == [], str(tc.pair_tolerances(far)))
away = [dict(items[0]), {"id": "I0004", "token": "±0.2", "domain": "tolerance", "page": 1,
                         "bbox": [1315, 700, 1403, 731]}]
check("配对: 不同行不配", tc.pair_tolerances(away) == [], str(tc.pair_tolerances(away)))

# ===== 没有可用档位表 =====
r = tc.check([dim("22.1±0.1", "22.1", "+0.1", "-0.1")], [])
check("无表: 不检、给原因", r["checked"] == 0 and "reason" in r, str(r))
r = tc.check([dim("5+0.15", "5", "+0.15", None, mode="one")], [])
check("无表: 单侧仍记录（记录不依赖档位表）",
      r["checked"] == 0 and r["recorded"] == 1, str(r))
small = {"zones": ["x"], "n": 2, "entries": TABLE["entries"][:2]}
check("无表: 档数不足 3 视为不可用", tc.pick_table([small]) is None)


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("TOL_CONFORM TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
