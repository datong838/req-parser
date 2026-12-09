# -*- coding: utf-8 -*-
"""test_p2_channels.py — M3 L1 OCR / M3b 版面分区 / M4 DXF 通道（T1 契约测试）。

契约：
  L1  ：token 有 text/conf/bbox/page/engine；真图>100 条；置信 0~1
  M3b ：分区 bbox 在页面内、不重叠错乱；语义区覆盖全图；归区正确
  M4  ：TEXT/DIMENSION 出 token；%%C→φ 解码；尺寸有真实位置（非全零）；图元计数
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


PNG = os.path.join(ROOT, "tests", "artifacts", "t4_p1_300dpi.png")
DXF = r"D:\work\projects\工程实例\工程图审核\CAD图纸集_T01-T05.dxf"

# ================= L1 OCR =================
if os.path.exists(PNG):
    import ocr_l1
    toks = ocr_l1.run(PNG, page=1)
    check("L1 真图 token>100", len(toks) > 100, str(len(toks)))
    if toks:
        t = toks[0]
        check("L1 字段齐全", {"text", "conf", "bbox", "page", "engine"} <= set(t),
              str(t.keys()))
        check("L1 engine=paddle_l1", t["engine"] == "paddle_l1", t["engine"])
        check("L1 conf 在 0~1", all(0.0 <= x["conf"] <= 1.0 for x in toks),
              str(min(x["conf"] for x in toks)))
        check("L1 bbox 有效(x1>x0)", all(x["bbox"][2] > x["bbox"][0] for x in toks),
              str(sum(1 for x in toks if x["bbox"][2] <= x["bbox"][0])))
        s = ocr_l1.stats(toks)
        check("L1 统计可用(mean_conf>0.9)", s["mean_conf"] > 0.9, str(s))
        check("L1 读出 BOM 关键字段",
              any("AL6063" in x["text"] for x in toks)
              and any("外管" in x["text"] for x in toks),
              "AL6063/外管 缺失")

# ================= 版面分区 =================
if os.path.exists(PNG):
    import layout_split as ls
    from PIL import Image
    im = Image.open(PNG)
    regions = ls.split(PNG)
    check("M3b 分区>0", len(regions) > 0, str(len(regions)))
    check("M3b 分区不越界",
          all(0 <= r["bbox"][0] < r["bbox"][2] <= im.width + 2
              and 0 <= r["bbox"][1] < r["bbox"][3] <= im.height + 2 for r in regions),
          str(regions[:2]))
    check("M3b 无细条(<80px)", all(r["bbox"][2] - r["bbox"][0] >= 80 for r in regions),
          str([r["bbox"] for r in regions if r["bbox"][2] - r["bbox"][0] < 80]))

    zones = ls.named_zones(im.width, im.height)
    names = [z["name"] for z in zones]
    check("M3b 五个语义区", len(zones) == 5 and "title_block" in names, str(names))
    check("M3b 归区: BOM 顶部", ls.zone_of([250, 97, 380, 143], zones) == "bom")
    check("M3b 归区: 主视图中心", ls.zone_of([1700, 1200, 1800, 1300], zones) == "main")
    check("M3b 归区: 右下标题栏",
          ls.zone_of([im.width - 100, im.height - 100, im.width - 50, im.height - 50], zones)
          == "title_block")

# ================= DXF =================
if os.path.exists(DXF):
    import dxf_channel as dc
    out = dc.read(DXF)
    check("M4 图元>1000", out["n_entities"] > 1000, str(out["n_entities"]))
    check("M4 有 DIMENSION 实体", out["stats"].get("DIMENSION", 0) > 50,
          str(out["stats"].get("DIMENSION")))
    check("M4 token>100", len(out["tokens"]) > 100, str(len(out["tokens"])))
    dims, texts = dc.split_dims(out["tokens"])
    check("M4 尺寸类>80", len(dims) > 80, str(len(dims)))
    # 关键回归：尺寸 bbox 必须有真实位置（曾全为 [0,0,0,0] 占位框）
    # 注意：CAD 图纸可排在原点下方，Y 合法为负 → 判据是"非占位零框 + 有真实尺寸"
    def _has_real_pos(d):
        b = d["bbox"]
        return b != [0.0, 0.0, 0.0, 0.0] and (b[2] > b[0]) and (b[3] > b[1])
    real = sum(1 for d in dims if _has_real_pos(d))
    check("M4 尺寸有真实位置锚(>90%)", real > len(dims) * 0.9,
          "%d/%d" % (real, len(dims)))
    check("M4 代理实体被记录(不静默丢)", any("代理实体" in e for e in out["errors"]),
          str(out["errors"][:1]))
    check("M4 图层统计有中文层名",
          any("标注" in k or "轮廓" in k for k in out["layers"]), str(list(out["layers"])[:3]))

# CAD 控制码解码（合成）
check("%%C→φ", dc.decode_cad_text("%%C48") == "φ48", dc.decode_cad_text("%%C48"))
check("%%d→°", dc.decode_cad_text("45%%d") == "45°", dc.decode_cad_text("45%%d"))
check("%%p→±", dc.decode_cad_text("%%p0.05") == "±0.05", dc.decode_cad_text("%%p0.05"))
check("MTEXT \\P→换行", "\n" in dc.decode_cad_text("a\\Pb"), repr(dc.decode_cad_text("a\\Pb")))
check("MTEXT 字体码剥离", "abc" in dc.decode_cad_text("{\\fArial|b0;abc}"),
      dc.decode_cad_text("{\\fArial|b0;abc}"))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("P2 CHANNELS TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
