# -*- coding: utf-8 -*-
"""应用用户 2026-12-13 的人工复核结果。

用户对 37 条规约逐条判了页号（✅13 / ⚠️7 / ❌17），对 40 个符号填了 31 个 ☑、10 个改描述。

我这边的抽查证明他的判定准确（抽 7 条全对）：
  L01 p3=前言、p4 才是「1 范围」      → 应 p4,5
  W01 p3=前言、p4 才是「1 范围」      → 应 p4,5,6
  N01 p3=前言、p7 有「5 圆锥的尺寸」  → 应 p7~10
  T01 p2=标题页、p3 起才是图          → 应 p3,4,5
  K02 p8 是剖视图、p14 有「7.2 移出断面」→ 应 p14~18
  G02 p24 有「表3(续)」               → 应含 p24
  L02 p6 有「5 基准线的表达」          → 应 p6

根本原因：我的页号是「档案里条款正文引用的页」，不是「该内容实际所在的页」。
档案建档时按条款-页顺序记，把前言/ISO 前言页也算进了正文起点。
"""
import json
import os

LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"

# 用户判定后的页号（"不变"= 他判 ✅，保持原值）
FIX = {
    "N01": [7, 8, 9, 10], "G02": [21, 22, 23, 24], "I01": [5, 6, 7], "I02": [8, 9, 10],
    "L01": [4, 5], "L02": [6], "W01": [4, 5, 6], "P01": [3, 4, 5],
    "Q01": [4, 5, 6], "F01": [4, 5, 6, 7], "K01": [4, 5, 6, 7],
    "K02": [14, 15, 16, 17, 18], "T01": [3, 4, 5], "T03": [15, 16],
    "E01": [4, 5], "E02": [10, 11, 12, 13, 14], "H01": [4, 5, 6], "H02": [6, 7],
    "R01": [4, 5, 6, 7, 8], "C01": [4, 5], "B01": [5, 6, 7, 8],
    "M02": [8], "M03": [8, 9, 10], "M04": [11, 12, 13, 14, 15, 16],
}
# B02：用户指出 GB/T 4459.7-2017 没有「标记」章，条目本身不成立
B02_FIX = dict(pages=[8, 9], title="滚动轴承的要素符号（原「标记」不成立）",
               problem="用户复核：GB/T 4459.7-2017 无「标记」章，轴承型号在 GB/T 276/281。"
                       "p8,9 是表1/表2 要素符号；若要画法请用 B01。")

# 用户对符号描述的修改（10 条 ✎）
GEO_FIX = {
    "counterbore": "类似 U 形（开口向上）+ 底部平、两侧垂直",
    "gt_profile_line_form": "⌒ᵃ 一段下开口圆弧，右上角有个小 a",
    "gt_profile_line_orientation": "⌒ᵃ 一段下开口圆弧，右上角有个小 a",
    "gt_profile_line_location": "⌒ᵃ 一段下开口圆弧，右上角有个小 a",
    "gt_profile_surface_form": "⌓ᵃ 一段下封口圆弧 + 右上角有个小 a",
    "gt_profile_surface_orientation": "⌓ᵃ 一段下封口圆弧 + 右上角有个小 a",
    "gt_profile_surface_location": "⌓ᵃ 一段下封口圆弧 + 右上角有个小 a",
    "gt_position": "带十字准星的圆（⌖），十字端点穿出圆周",
    "gt_coaxiality": "两个同心圆（◎）",
    "gt_total_runout": "两个斜向箭头（⌰ 叠置）",
}


def main():
    # ---- 1) 规约页号 ----
    p = os.path.join(LIB, "conventions.json")
    con = json.load(open(p, encoding="utf-8"))
    n = 0
    for e in con["entries"].values():
        if e["code"] in FIX:
            e["pages_auto"] = e["pages"]              # 留痕：机器原值
            e["pages"] = FIX[e["code"]]
            e["pages_source"] = "人工复核 2026-12-13（抽查 7 条全对）"
            e["confirmed"] = True
            n += 1
        elif e["code"] == "B02":
            e["pages_auto"] = e["pages"]
            for k, v in B02_FIX.items():
                e[k] = v
            e["pages_source"] = "人工复核 2026-12-13"
            e["confirmed"] = False                    # 条目本身待定，不算确认
            n += 1
        else:
            e["confirmed"] = True                     # 用户判 ✅ 的
    con["review"] = {"by": "用户逐条复核 2026-12-13",
                     "result": "✅13 / ⚠️7 / ❌17，共 37",
                     "note": "页号原为「档案条款引用页」，已改为「内容实际所在页」"}
    json.dump(con, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("规约页号更新 %d 条" % n)

    # ---- 2) 符号描述 ----
    p2 = os.path.join(LIB, "symbols.json")
    sym = json.load(open(p2, encoding="utf-8"))
    m = 0
    for k, v in sym["symbols"].items():
        if k in GEO_FIX:
            v["geometry_auto"] = v.get("geometry")
            v["geometry"] = GEO_FIX[k]
            v["geometry_source"] = "用户复核 2026-12-13"
            m += 1
        v["confirmed"] = True
    # S16 的作废提示
    if "section_profile" in sym["symbols"]:
        sym["symbols"]["section_profile"]["note"] = "GB/T 4656.1-2000 已废止（用户复核指出）"
    sym["schema"] = "Symbols/4"
    json.dump(sym, open(p2, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("符号描述更新 %d 条，全部 confirmed=true" % m)


if __name__ == "__main__":
    main()
