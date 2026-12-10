# -*- coding: utf-8 -*-
"""test_range_table_geom.py — 区间表的**几何配对**（按 bbox 行列，不按文本顺序）。

为什么要另写一条配对路径（2026-12-10 轮次 6 探针）
--------------------------------------------------
`parse_from_tokens` 是「按 L3 区 + 文本顺序线性配对」，适用于 OTSL 已切好的表。
但 G68 L-1 那张未注公差表**没被 OTSL 切出来**，token 顺序也乱，
结果只认出 4 条 range（`11~30`…`81~120`），公差列全散成 9 条 C027 孤立残片。

实测该表几何极规整（探针 tmp/probe_tol_table.py）：
  RANGE 列   x≈2063~2082   `11~30` y2152 / `31~50` y2194 / `51~80` y2234 / `81~120` y2273
  general 列 x≈2210~2220   ±0.15 / ±0.2 / ±0.3 / ±0.4（同 y 对齐）
  hole 列    x≈2320~2332   +0.20 / +0.30 / +0.50 / +0.50
  axis 列    x≈2446~2455   +00.25 / +00.3 / +00.5 / +0-0.5
所以按 x 分列、按 y 配对即可还原 —— 这是几何事实，不是猜。

判据（宁漏不误杀）
  ① x 带容差 ≤ 0.8×中位字高（列不能串）
  ② y 行容差 ≤ 0.7×中位字高（行不能错位）
  ③ 同列同行多候选 → 该格置 None 并记 conflict（不取"看着像的那个"）
  ④ 字高 > 2×中位 → 判噪音排除（G68 实测 `99` 字高 61 vs 中位 35）
  ⑤ 单边区间（`10>` / `120<`）不参与（parse_range 不认，不许硬猜档位）
  ⑥ 配出 < min_rows 行 → ok=False
只读，不改 items。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import range_table as rt  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def it(tok, bbox, dom="dimension", page=1):
    return {"token": tok, "bbox": list(bbox), "domain": dom, "page": page}


# ---------------------------------------------------------------- 真实表（G68 L-1）
# bbox 取自探针实测坐标，字高统一按 ~30px 造
def cell(tok, cx, cy, w=52, h=30, dom="dimension"):
    return it(tok, [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], dom=dom)


G68 = [
    # RANGE 列（x≈2078）
    cell("10>", 2078, 2112), cell("11~30", 2078, 2152),
    cell("31~50", 2078, 2194), cell("51~80", 2078, 2234),
    cell("81~120", 2078, 2273), cell("120<", 2078, 2313),
    # general 列（x≈2214）
    cell("±0.1", 2214, 2112), cell("±0.15", 2214, 2152),
    cell("±0.2", 2214, 2195), cell("±0.3", 2214, 2234),
    cell("±0.4", 2214, 2273), cell("±0.5", 2214, 2312),
    # hole 列（x≈2327）
    cell("+0.15", 2327, 2104), cell("+0.20", 2327, 2152),
    cell("+0.30", 2327, 2193), cell("+0.50", 2327, 2233),
    cell("+0.50", 2327, 2273), cell("+0.50", 2327, 2313),
    # axis 列（x≈2450）
    cell("+00.2", 2450, 2112), cell("+00.25", 2450, 2152),
    cell("+00.3", 2450, 2193), cell("+00.5", 2450, 2233),
    cell("+0-0.5", 2450, 2272), cell("+0-0.6", 2450, 2313),
]

print("[1] G68 未注公差表：按 x 分列 + 按 y 配对")
r = rt.parse_from_items(G68)
check("ok=True", r.get("ok") is True, str(r.get("reason")))
check("配出 6 档（含首末单边档 10> / 120<）", len(r.get("entries") or []) == 6,
      str([e.get("range") for e in (r.get("entries") or [])]))
check("档位顺序正确", [e["range"] for e in r["entries"]] ==
      ["10>", "11~30", "31~50", "51~80", "81~120", "120<"],
      str([e["range"] for e in (r.get("entries") or [])]))
check("每档 3 列允差（general/hole/axis）",
      all(len([t for t in e["tolerances"] if t]) == 3 for e in r["entries"]),
      str([[t["raw"] if t else None for t in e["tolerances"]] for e in r["entries"]]))
check("11~30 档 values = ±0.15 / +0.20 / +00.25",
      [t["raw"] for t in r["entries"][1]["tolerances"]] == ["±0.15", "+0.20", "+00.25"],
      str([t["raw"] for t in r["entries"][1]["tolerances"]]))

print("[2] 分列不串（range 列与三个公差列分开）")
check("列数 = 4（含 range 列）", len(r.get("columns") or []) == 4, str(r.get("columns")))
check("range 列记下 x 位置", abs((r.get("range_x") or 0) - 2078) < 30, str(r.get("range_x")))

print("[3] 字高异常判噪音（实测 G68 `99` 字高 61 vs 中位 35）")
noise = G68 + [cell("99", 2327, 2212, h=61), cell("0.", 2327, 2272, h=56)]
r2 = rt.parse_from_items(noise)
check("`99` 不进公差列", all(
    "99" not in [t["raw"] for t in (e["tolerances"] or []) if t] for e in r2["entries"]),
    str([[t["raw"] if t else None for t in e["tolerances"]] for e in r2["entries"]]))

print("[4] 同列同行多候选 → 该格置 None（不挑'看着像的那个'）")
dup = G68 + [cell("+0.99", 2327, 2193)]      # 与 +0.30 同列同 y
r3 = rt.parse_from_items(dup)
hit = [e for e in r3["entries"] if e["range"] == "31~50"]
check("31~50 档该列置 None", hit and hit[0]["tolerances"][1] is None,
      str([t["raw"] if t else None for t in (hit[0]["tolerances"] if hit else [])]))
check("并记 conflict", hit and any("31~50" in str(c) for c in (r3.get("conflicts") or [])),
      str(r3.get("conflicts")))

print("[5] min_rows 不足则判不成立")
few = [cell("11~30", 2078, 2152), cell("±0.15", 2214, 2152)]
r4 = rt.parse_from_items(few, min_rows=3)
check("2 档 <3 → ok=False", r4.get("ok") is False, str(r4.get("reason")))

print("[6] 字高不一致的表不硬配")
mixed = [cell("11~30", 2078, 2152, h=30), cell("±0.15", 2214, 2152, h=90),
         cell("31~50", 2078, 2194, h=30), cell("±0.2", 2214, 2194, h=90),
         cell("51~80", 2078, 2234, h=30), cell("±0.3", 2214, 2234, h=90)]
r5 = rt.parse_from_items(mixed, min_rows=3)
check("整列字高异常 → 不配或配出但标注异常",
      r5.get("ok") is False or all(len([t for t in e["tolerances"] if t]) == 0
                                   for e in r5["entries"]),
      str(r5.get("reason")) + str(r5.get("entries"))[:80])

print("[7] 只读：不许改 items")
snap = [dict(x) for x in G68]
rt.parse_from_items(G68)
check("items 未被改", all(a == b for a, b in zip(G68, snap)))

print("[8] 空输入 / 无 range 列")
check("空输入 ok=False", rt.parse_from_items([]).get("ok") is False)
check("只有公差没有区间 ok=False",
      rt.parse_from_items([cell("±0.1", 2214, 2152), cell("±0.2", 2214, 2194)]).get("ok") is False)

# ---------------------------------------------------------------- 真实数据的三个坑
# G68 L-1 实测（探针输出）：配出 4 档但冒出 3 个假列（x=280/522/1425 的别处表格数字）、
# 列名取到了长注释、11~30 档因 `+0.20` 与 OCR 噪音 `02` 同格而置空。

print("[9] 假列过滤：离 range 列太远的同类**小数值**不是本表的公差列")
# 注意：必须用 <5 的数值（真实公差量级）。用 `3`/`5` 会碰巧被 parse_tol 的
# 「无符号且 ≥5 → 不是公差」规则挡掉，测不到本判据。
far = G68 + [cell("0.2", 522, 2152), cell("0.4", 1425, 2152),
             cell("0.25", 522, 2194), cell("0.5", 1425, 2194),
             cell("0.3", 522, 2234), cell("0.6", 1425, 2234)]
r6 = rt.parse_from_items(far)
check("远处 x=522 / x=1425 不成列", len(r6["columns"]) == 4, str(r6.get("columns")))
check("近处四列仍在（range + general + hole + axis）",
      all(abs(c["x"] - ex) < 40 for c, ex in zip(r6["columns"], (2078, 2214, 2327, 2450))),
      str([c["x"] for c in r6["columns"]]))

print("[10] 列名：取表头行附近的短标签，不取长注释")
named = [dict(x) for x in G68]
named.append(it("一般", [2196, 2064, 2232, 2094], dom="label"))
named.append(it("NOTE:1. 不可漏贴贴布2. 贴布需平整", [2190, 2200, 2470, 2240], dom="label"))
named.append(it("hole", [2305, 2064, 2355, 2094], dom="label"))
named.append(it("axis", [2425, 2064, 2470, 2094], dom="label"))
r7 = rt.parse_from_items(named)
names = [c["name"] for c in r7["columns"]]
check("general 列名 = 一般（不取长注释）", "一般" in names, str(names))
check("hole 列名 = hole", "hole" in names, str(names))
check("axis 列名 = axis", "axis" in names, str(names))
check("没有长注释被当列名", not any(len(n) > 12 for n in names), str(names))

print("[11] 同格多候选：已判 NOISE 的不算候选")
noisy = [dict(x) for x in G68]
# 把 hole 列 31~50 档改成「正常值 + 上游已判 NOISE 的 02」
noisy = [c for c in noisy if not (c["token"] == "+0.30")]
noisy.append(cell("+0.30", 2327, 2193))
n02 = cell("02", 2327, 2193, h=61)
n02["status"] = "NOISE"
noisy.append(n02)
r8 = rt.parse_from_items(noisy)
hit = [e for e in r8["entries"] if e["range"] == "31~50"]
check("NOISE 候选被排除后取正常值",
      hit and hit[0]["tolerances"][1] is not None and hit[0]["tolerances"][1]["raw"] == "+0.30",
      str([t["raw"] if t else None for t in (hit[0]["tolerances"] if hit else [])]))
check("该格不再记 conflict",
      not any("31~50" in c for c in (r8.get("conflicts") or [])), str(r8.get("conflicts")))

print("[12] 两个正常候选仍然置空（纪律不变）")
r9 = rt.parse_from_items(dup)   # [4] 里的 +0.99 与 +0.30
hit9 = [e for e in r9["entries"] if e["range"] == "31~50"]
check("两个正常候选 -> None", hit9 and hit9[0]["tolerances"][1] is None,
      str([t["raw"] if t else None for t in (hit9[0]["tolerances"] if hit9 else [])]))

# ---------------------------------------------------------------- 单边区间（轮次 7）
# G68 实测：表首末档是 `10>`(y2112) 和 `120<`(y2313)，parse_range 都不认。
# 语义**不靠惯例猜**，靠档位连续性推：
#   `10>`  后接 `11~30` → 上界 10（含 10，否则与 11 之间漏一档）
#   `120<` 前接 `81~120` → 下界 120（不含 120，否则与 81~120 在 120 重叠）
# 推不出来就标 open=None，绝不给默认值。

print("[13] parse_half：单边区间解析")
h1 = rt.parse_half("10>")
check("10> -> half=upper bound=10", h1 and h1["half"] == "upper" and h1["bound"] == 10.0, str(h1))
check("10> 的 open 不预设（None）", h1 and h1["open"] is None, str(h1))
h2 = rt.parse_half("120<")
check("120< -> half=lower bound=120", h2 and h2["half"] == "lower" and h2["bound"] == 120.0, str(h2))
check("120< 的 open 不预设（None）", h2 and h2["open"] is None, str(h2))
check("双区间不被 parse_half 抢走", rt.parse_half("11~30") is None)
check("纯数字不是单边区间", rt.parse_half("120") is None)
check("普通文本不是单边区间", rt.parse_half("RANGE") is None)

print("[14] 单边档入表：6 档（G68 原始数据已含 10> / 120<）")
rf = rt.parse_from_items(G68)
check("配出 6 档", len(rf["entries"]) == 6,
      str([e["range"] for e in (rf.get("entries") or [])]))
check("档位顺序正确（首档 10>，末档 120<）",
      rf["entries"][0]["range"] == "10>" and rf["entries"][-1]["range"] == "120<",
      str([e["range"] for e in (rf.get("entries") or [])]))
check("单边档 lo/hi 为 None（不编另一侧）",
      rf["entries"][0]["lo"] is None and rf["entries"][0]["hi"] is None,
      str({k: rf["entries"][0].get(k) for k in ("lo", "hi", "half", "bound")}))
check("单边档带 half/bound", rf["entries"][0].get("half") == "upper"
      and rf["entries"][0].get("bound") == 10.0,
      str(rf["entries"][0]))
check("单边档公差照常配对（3 列）",
      len([t for t in rf["entries"][0]["tolerances"] if t]) == 3,
      str([t["raw"] if t else None for t in rf["entries"][0]["tolerances"]]))

print("[15] 开闭靠连续性推导，并标 derived")
check("10> 推出闭区间（接 11~30）", rf["entries"][0].get("open") is False,
      str(rf["entries"][0].get("open")))
check("120< 推出开区间（接 81~120 的 120）", rf["entries"][-1].get("open") is True,
      str(rf["entries"][-1].get("open")))
check("推导来源被记录", rf["entries"][0].get("open_derived") == "adjacent",
      str(rf["entries"][0].get("open_derived")))

print("[16] 推不出连续性时不许默认")
lone = [cell("10>", 2078, 2112), cell("±0.5", 2214, 2112)]   # 只有一档，无从推
rl = rt.parse_from_items(lone, min_rows=1)
if rl.get("ok") and rl["entries"]:
    check("孤立单边档 open 保持 None", rl["entries"][0].get("open") is None,
          str(rl["entries"][0].get("open")))
    check("且不标 derived", rl["entries"][0].get("open_derived") is None,
          str(rl["entries"][0].get("open_derived")))
else:
    check("孤立单边档不成表（也可接受）", True, str(rl.get("reason")))

print("[17] lookup 不误匹配单边档")
ents = rf["entries"]
check("value=5 不被单边档 10> 抢走（lo/hi 为 None）",
      (rt.lookup(ents, 5) or {}).get("range") != "10>",
      str((rt.lookup(ents, 5) or {}).get("range")))
check("value=200 不被单边档 120< 抢走",
      (rt.lookup(ents, 200) or {}).get("range") != "120<",
      str((rt.lookup(ents, 200) or {}).get("range")))

# ---------------------------------------------------------------- 多页合并（轮次 8）
# 实测：merge_contracts 只搬了 extra.tables / layout / fields，**漏了 tol_tables**。
# G68 单页契约有表，761/L97/M50 这类多页件合并后 extra 里什么都没有。
print("[18] merge_tol_tables：多页合并逐页带上，标来源页")
t1 = {"ok": True, "range_x": 2077.0, "columns": [{"x": 2077, "name": "RANGE", "n": 6}],
      "entries": [{"range": "11~30", "lo": 11, "hi": 30, "tolerances": []}], "conflicts": []}
t2 = {"ok": True, "range_x": 1948.0, "columns": [{"x": 1948, "name": "RANGE", "n": 6}],
      "entries": [{"range": "16~60", "lo": 16, "hi": 60, "tolerances": []}], "conflicts": []}
docs = [{"extra": {"tol_tables": [t1]}}, {"extra": {"tol_tables": [t2]}}]
m = rt.merge_tol_tables(docs, [1, 2])
check("两页两张表都带上", len(m) == 2, str(len(m)))
check("标了来源页", [x.get("page") for x in m] == [1, 2], str([x.get("page") for x in m]))
check("内容没丢", m[0]["entries"][0]["range"] == "11~30", str(m[0]["entries"])[:60])

print("[19] 某页无表 / 空输入")
m2 = rt.merge_tol_tables([{"extra": {"tol_tables": [t1]}}, {"extra": {}}], [1, 2])
check("无表页不产生条目", len(m2) == 1 and m2[0]["page"] == 1, str(m2))
check("空 docs -> 空", rt.merge_tol_tables([], []) == [])
check("docs 为 None -> 空", rt.merge_tol_tables(None, None) == [])

print("[20] 不修改原 docs（浅合并也不许改到源对象）")
snap = json.dumps(docs, ensure_ascii=False, sort_keys=True)
rt.merge_tol_tables(docs, [1, 2])
check("源 docs 未被写入 page 字段",
      json.dumps(docs, ensure_ascii=False, sort_keys=True) == snap, "docs 被改了")

# ---------------------------------------------------------------- 列间距较宽（轮次 9 全批实测）
# H67A 实测：range 列 x2426，公差列 x2669/x2774 → 间距 243/105，字高 ~25。
# 旧阈值 min(2×中位间距, 8×字高) = min(348, 204) = 204 < 243 → **公差列被误排除，整表 0 列**。
print("[21] 列间距较宽的表不许被误排除（H67A 实测 243px）")
h67 = []
for i, (y, rng) in enumerate(zip((2152, 2194, 2234, 2273),
                                 (">0~6", ">6~30", "> 30~120", ">120~250"))):
    h67.append(cell(rng, 2426, y, h=25))
    h67.append(cell("±0.05" if i == 0 else "±0.1", 2669, y, h=25))
    h67.append(cell("±0.1" if i == 0 else "±0.2", 2774, y, h=25))
r21 = rt.parse_from_items(h67)
check("公差列没被当'不相邻'排除（3 列都在）", len(r21["columns"]) == 3,
      str([(c["name"], c["x"]) for c in r21.get("columns") or []]))
check("4 档都配上 2 个公差",
      all(len([t for t in e["tolerances"] if t]) == 2 for e in r21["entries"]),
      str([[t["raw"] if t else None for t in e["tolerances"]] for e in r21["entries"]]))

print("[22] 放宽阈值后，真·远处的假列仍要排除")
far2 = h67 + [cell("0.2", 115, 2152, h=25), cell("0.3", 115, 2194, h=25),
              cell("0.4", 115, 2234, h=25), cell("0.5", 115, 2273, h=25)]
r22 = rt.parse_from_items(far2)
check("x=115 的假列被排除（距 range 2311px）", len(r22["columns"]) == 3,
      str([(c["name"], c["x"]) for c in r22.get("columns") or []]))

print("[23] 全空列被剔除（不污染 columns）")
empty_col = h67 + [cell("0.9", 2320, y + 20, h=25) for y in (2152, 2194, 2234, 2273)]
r23 = rt.parse_from_items(empty_col)
check("全空列不输出（只剩 RANGE + 2 有效列）", len(r23["columns"]) == 3,
      str([(c["name"], c["x"]) for c in r23.get("columns") or []]))
check("有效列内容不受影响",
      [t["raw"] if t else None for t in r23["entries"][0]["tolerances"]] ==
      ["±0.05", "±0.1"],
      str([t["raw"] if t else None for t in r23["entries"][0]["tolerances"]]))
check("剔除记进 conflicts", any("全空列" in c for c in (r23.get("conflicts") or [])),
      str(r23.get("conflicts")))

# ---------------------------------------------------------------- 表头是 datum 单字母（轮次 10）
# 全批实测：M50 表头是 `A`@2133 / `B`@2133 / `C`@2133，761 是 `A`@2131 / `B`@2130 / `C`@2130
# —— 都在 **datum 域**。我的约束只允许 label/text/kv/other，把 datum 排掉了 → 列名全空。
print("[24] 表头是 datum 域单字母（M50/761 实测 A/B/C）")
hdr = []
for i, (y, rng) in enumerate(zip((2170, 2212, 2252, 2292),
                                 ("5>", "6~15", "16~60", "61~250"))):
    hdr.append(cell(rng, 1983, y, h=30))
    hdr.append(cell("±0.05" if i == 0 else "±0.1", 2123, y, h=30))
    hdr.append(cell("±0.1" if i == 0 else "±0.2", 2252, y, h=30))
hdr.append(cell("A", 2123, 2133, h=30, dom="datum"))
hdr.append(cell("B", 2252, 2133, h=30, dom="datum"))
r24 = rt.parse_from_items(hdr)
names24 = [c["name"] for c in r24["columns"]]
check("datum 单字母被当表头", names24[1:3] == ["A", "B"], str(names24))
check("RANGE 列名仍正确", names24[0] == "RANGE", str(names24))

print("[25] 表头窗口外的 datum 不被当表头（防误取基准标注）")
hdr2 = [dict(x) for x in hdr]
hdr2.append(cell("D", 2123, 1800, h=30, dom="datum"))   # 远离表首行的基准标注
r25 = rt.parse_from_items(hdr2)
check("远处 datum 不抢表头", [c["name"] for c in r25["columns"]][1] == "A",
      str([c["name"] for c in r25["columns"]]))

# ---------------------------------------------------------------- range 列被远处同 x 干扰（轮次 10）
# L97 实测：页面顶部还有个 `7-8`@cy496，与真表 range 列 x=1981 同 x，
# 被聚成同一列 → 首行算成 cy496 → 表头窗口整体错位，列名全空。
print("[26] 同 x 但 y 相距很远的 range token 不许拼成同一列")
split_col = []
for y, rng in zip((2186, 2230, 2274, 2318), ("6~15", "16~60", "61~250", "251~1000")):
    split_col.append(cell(rng, 1981, y, h=30))
    split_col.append(cell("±0.07" if y == 2186 else "±0.1", 2118, y, h=30))
split_col.append(cell("7-8", 1983, 496, h=30))          # 页面顶部的干扰项
split_col.append(cell("A", 2118, 2150, h=30, dom="datum"))
r26 = rt.parse_from_items(split_col)
check("配出 4 档（不被顶部 7-8 撑成 5 档）", len(r26["entries"]) == 4,
      str([e["range"] for e in (r26.get("entries") or [])]))
check("首档是 6~15（不是 7-8）", (r26["entries"][0]["range"] if r26.get("entries") else "") == "6~15",
      str([e["range"] for e in (r26.get("entries") or [])]))
check("表头仍能取到 A", [c["name"] for c in r26["columns"]][1] == "A",
      str([c["name"] for c in r26["columns"]]))

# ---------------------------------------------------------------- 裸整数不是公差（轮次 10）
# M50/761 实测：x≈1870 那列是 `0`/`1`/`2`（另一张表的序号），被 parse_tol 的
# 「无符号且 <5 就算公差」规则收进来，导致 columns 里多一个无名列。
# 判据：**裸整数不当公差** —— 公差必须能表明是公差（带 ±/+/- 或带小数点）。
print("[27] 裸整数不算公差（序号列不许冒充公差列）")
seq_col = hdr[:8] + [cell("0", 1983, 2170, h=30), cell("1", 1983, 2212, h=30),
                     cell("2", 1983, 2252, h=30)]
# 上面是 range 列本身带序号——不该影响；真正要测的是公差列位置的裸整数
seq_tol = hdr + [cell("0", 2123, 2292, h=30), cell("1", 2123, 2332, h=30)]
r27 = rt.parse_from_items(seq_tol)
check("裸整数不进公差格",
      all((t is None or "." in t["raw"] or t["sign"]) for e in r27["entries"]
          for t in e["tolerances"]),
      str([[t["raw"] if t else None for t in e["tolerances"]] for e in r27["entries"]]))
check("无符号小数仍算公差（`0.2` 是 ±0.2 的简写）",
      rt._tol_any("0.2") is not None, str(rt._tol_any("0.2")))
check("带符号的仍算公差", rt._tol_any("±0.1") is not None and rt._tol_any("+0.2") is not None)
check("裸整数直接判 None", rt._tol_any("2") is None and rt._tol_any("0") is None,
      str(rt._tol_any("2")))

print("[28] 序号列不会让整表多出一列")
# 在 range 左侧造一列 0/1/2（间距在阈值内、y 对齐）
left_seq = hdr + [cell("0", 1900, 2170, h=30), cell("1", 1900, 2212, h=30),
                  cell("2", 1900, 2252, h=30), cell("3", 1900, 2292, h=30)]
r28 = rt.parse_from_items(left_seq)
check("序号列被剔除（columns 只剩 RANGE + 2）", len(r28["columns"]) == 3,
      str([(c["name"] or "(空)", c["x"]) for c in r28.get("columns") or []]))

# ---------------------------------------------------------------- 表头与列中心不对齐（轮次 11）
# H66A二排实测：公差列中心 x=2684（公差值的中位），表头 `B` 实际在 cx=2712.5
# —— 差 28.5px，而 x 容差只有 0.8×24.5=19.6 → 不命中，第二列无名。
# 表头居中于列宽、公差值左对齐，两者本来就不对齐，所以表头搜索要独立容差。
print("[29] 表头相对列中心偏 28px 仍要命中（H66A 实测）")
offset_hdr = []
for i, (y, rng) in enumerate(zip((2124, 2160, 2194, 2230),
                                 ("0~6", "6~30", ">30~120", ">120~250"))):
    offset_hdr.append(cell(rng, 2440, y, h=25))
    offset_hdr.append(cell("±0.14" if i == 0 else "±0.2", 2576, y, h=25))
    offset_hdr.append(cell("±0.14" if i == 0 else "±0.2", 2684, y, h=25))
offset_hdr.append(cell("A", 2583, 2098, h=27, dom="datum"))     # 差 7（本来就能命中）
offset_hdr.append(cell("B", 2712, 2099, h=23, dom="datum"))     # 差 28（新增能命中）
r29 = rt.parse_from_items(offset_hdr)
names29 = [c["name"] for c in r29["columns"]]
check("偏 28px 的 B 也能当表头", names29[1:3] == ["A", "B"], str(names29))

print("[30] 但偏太远（跨到邻列）不许抢")
offset_hdr.append(cell("C", 2760, 2099, h=23, dom="datum"))     # 距 2684 差 76
r30 = rt.parse_from_items(offset_hdr)
check("偏 76px 的不抢（仍是 B）",
      [c["name"] for c in r30["columns"]][2] == "B",
      str([c["name"] for c in r30["columns"]]))

# ---------------------------------------------------------------- 汇总
bad = [x for x in results if not x[1]]
for name, ok, detail in results:
    if not ok:
        print("FAIL %s  %s" % (name, detail))
print("RANGE_TABLE_GEOM TEST %d/%d" % (len(results) - len(bad), len(results)))
sys.exit(1 if bad else 0)
