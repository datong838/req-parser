"""cell_assembly 单元测试：按格组装的规则（不依赖 cv2 / GPU）。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import cell_assembly as ca  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def tok(text, bbox, engine="e"):
    return {"text": text, "bbox": bbox, "page": 1, "engine": engine}


# 一格：x 100-300, y 50-100
CELL = [(100, 50, 200, 50)]

# 1) 同一格内、同一引擎的碎片 → 拼成一条（按 x 顺序）
reads = {
    "paddle_l1": [tok("B", [110, 55, 130, 95], "paddle_l1"),
                  tok("M", [140, 55, 160, 95], "paddle_l1")],
    "hunyuan_l2": [tok("BM", [108, 56, 162, 94], "hunyuan_l2")],
}
out, stat = ca.assemble(reads, CELL, 1)
p = [t["text"] for t in out["paddle_l1"]]
h = [t["text"] for t in out["hunyuan_l2"]]
check("格内碎片按 x 拼成一条", p == ["BM"], str(p))
check("拼装次数计入 stat", stat["assembled"] == 1, str(stat))
check("另一引擎单条不动", h == ["BM"], str(h))
check("拼装后带 assembled_from 溯源",
      len(out["paddle_l1"][0].get("assembled_from") or []) == 2,
      str(out["paddle_l1"][0].get("assembled_from")))
check("拼装后坐标取本引擎碎片并集",
      out["paddle_l1"][0]["bbox"] == [110.0, 55.0, 160.0, 95.0],
      str(out["paddle_l1"][0]["bbox"]))

# 2) 不在任何格里的 token 原样保留（不猜、不并）
reads = {"paddle_l1": [tok("φ48", [900, 900, 940, 930], "paddle_l1")]}
out, stat = ca.assemble(reads, CELL, 1)
check("格外 token 原样保留",
      [t["text"] for t in out["paddle_l1"]] == ["φ48"], str(out["paddle_l1"]))
check("格外 token 不计拼装", stat["assembled"] == 0, str(stat))

# 3) 跨格不拼：两格的碎片必须各归各
CELLS = [(100, 50, 100, 50), (250, 50, 100, 50)]
reads = {
    "paddle_l1": [tok("A", [105, 55, 125, 95], "paddle_l1"),
                  tok("B", [255, 55, 275, 95], "paddle_l1")],
}
out, stat = ca.assemble(reads, CELLS, 1)
check("不同格的碎片绝不拼（跨格拼会造怪物）",
      sorted(t["text"] for t in out["paddle_l1"]) == ["A", "B"],
      str([t["text"] for t in out["paddle_l1"]]))

# 4) 只部分落在格里（<60%）→ 不归该格（格是 x 100~300，token 从 20 起、到 400 止，
#    只有 200/380 ≈ 53% 在格内，低于 INSIDE_RATIO=0.6）
reads = {
    "paddle_l1": [tok("长文本跨出去", [20, 55, 400, 95], "paddle_l1"),
                  tok("X", [110, 55, 130, 95], "paddle_l1")],
}
out, stat = ca.assemble(reads, CELL, 1)
texts = [t["text"] for t in out["paddle_l1"]]
check("落格比例不足的 token 不被拽进格", "长文本跨出去" in texts and "X" in texts, str(texts))

# 5) 无坐标 token 不参与组装
reads = {"paddle_l1": [tok("A", [0.0, 0.0, 0.0, 0.0], "paddle_l1")]}
out, stat = ca.assemble(reads, CELL, 1)
check("无坐标 token 原样保留", out["paddle_l1"][0]["text"] == "A", str(out["paddle_l1"]))


print("=" * 60)
ok = sum(1 for _n, c, _d in results if c)
for name, c, detail in results:
    print(("  ok  " if c else "  FAIL") + " " + name + ("" if c else "  → " + str(detail)))
print("CELL_ASSEMBLY TEST %d/%d" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
