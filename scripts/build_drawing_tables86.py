# -*- coding: utf-8 -*-
"""build_drawing_tables86.py — 把「表格/标题栏」类非标注条目的表格转成结构化文字表。

输出：docs/04-国标知识库/tables/drawing_tables_86.json
  tables[]: {req, id, title, columns, rows, source, evidence, note}
  说明.md 的「KB 语义描述（describe，表格原文）」直接渲染此 JSON 为 Markdown 表。

数据来源（如实记录，不冒充矢量）：
  1) vector_dxf：源 DXG/内部加工图 DXF 里该表是真实 TEXT + 网格 → src/vector_table.py
     按锚点解析（H67A I0188、H66A二排 I0236 的 STANDARD TOLERANCE LIMITS 表）；
     解析值与图像/双通道读数逐格核对一致。
  2) vlm_read：客户 PDF 是单层位图（无 PDF 文本层），或源 DWG 文字已转曲线（无 TEXT），
     表格只能按系统 VLM 读数（hunyuan OCR 表 + qwen 照抄/描述）交叉重建，并逐格记录
     读数覆盖度；有 OCR 误读的（如 M50 的 CASS 全称）按图面校正并写明。
"""
import glob
import json
import os
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from vector_table import tolerance_limit_table  # noqa: E402

RES = os.path.join(ROOT, "out", "exp_review86_v2.json")
OUT = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "drawing_tables_86.json")
DXF_DIR = os.path.join(ROOT, "tmp", "_res_dxf")

# ---------------------------------------------------------------- 表格定义
TOL_COLS = ["RANGE", "TOLERANCE (mm) A", "TOLERANCE (mm) B"]
TOL_ROWS = [
    [">0~6", "±0.08", "±0.14"],
    [">6~30", "±0.1", "±0.2"],
    [">30~120", "±0.2", "±0.3"],
    [">120~300", "±0.3", "±0.4"],
    [">300~600", "±0.4", "±0.5"],
    [">600~1200", "±0.5", "±0.6"],
]
M50_REQ = ("不应出现明显腐蚀，镀层基体露出，镀层气泡，膨胀；母体金属没有腐蚀现象，"
           "外观上也见不到腐蚀损伤（外观的观察距离为50 cm，观察时间为5 min/400 mm²）等缺陷")

SPECS = [
    {
        "req": "5 H67A", "id": "I0188", "source": "vector_dxf",
        "dxf_key": "5_H67A__H67A侧窗 内部加工图",
        "title": "STANDARD TOLERANCE LIMITS · UNLESS OTHER SPECIFIED.",
        "columns": TOL_COLS, "rows": TOL_ROWS,
        "note": ("DXF 矢量 TEXT 直读（锚点 STANDARD TOLERANCE LIMITS，单副本）；末档 DXF 原文只写 "
                 "`600~`，上界 1200 未写入 TEXT，按图面与双通道读数（hunyuan/qwen 均读出 "
                 ">600~1200）补全为 `>600~1200`；其余 17 格逐字一致。"),
    },
    {
        "req": "6 H66A二排", "id": "I0236", "source": "vector_dxf",
        "dxf_key": "6_H66A二排__H66A内部加工图",
        "title": "STANDARD TOLERANCE LIMITS · UNLESS OTHER SPECIFIED.",
        "columns": TOL_COLS, "rows": TOL_ROWS,
        "note": ("DXF 矢量 TEXT 直读（锚点 STANDARD TOLERANCE LIMITS，2 份副本内容逐格一致）；"
                 "末档 DXF 原文 `600~` 按图面/双通道读数补全为 `>600~1200`，其余 17 格逐字一致。"),
    },
    {
        "req": "7 H66A三排", "id": "I0070", "source": "vlm_read",
        "title": "基准（页眉「版本 1.1」；表下编号 (52)）",
        "columns": ["基准", "页码", "描述", "方向"],
        "rows": [["A", "1", "方孔", "X、Y"],
                 ["B", "1", "腰孔B1-B7", "Z"],
                 ["C", "1", "方孔", "X、Z"],
                 ["D", "1", "腰孔D1-D7", "Y"]],
        "note": ("客户 PDF 为单层位图（1 张嵌入图，无 PDF 文本/矢量层）；源 DWG 文字已转曲线"
                 "（DXF 无 TEXT/MTEXT，仅剩网格/字形 POLYLINE）。本表由系统 hunyuan OCR "
                 "Markdown 表 + qwen 照抄读数逐格一致重建：仅将「腰孔B1 - B7」归一为「B1-B7」。"),
    },
    {
        "req": "3 G68", "id": "I0159", "source": "vlm_read",
        "title": "STANDARD TOLERANCE UNLESS OTHERWISE SPECIFIED. · Plastic",
        "columns": ["RANGE", "一般 general", "孔 hole", "轴 axis"],
        "rows": [["10>", "±0.1", "+0.15/-0", "+0/-0.2"],
                 ["11~30", "±0.15", "+0.2/-0", "+0/-0.25"],
                 ["31~50", "±0.2", "+0.3/-0", "+0/-0.3"],
                 ["51~80", "±0.3", "+0.5/-0", "+0/-0.5"],
                 ["81~120", "±0.4", "+0.5/-0", "+0/-0.5"]],
        "note": ("客户 PDF 为位图；本表由系统 hunyuan OCR（Markdown 表）+ qwen 照抄读数 + 图面一致"
                 "重建；图面上下偏差分两行排，表内合并为 `+上偏差/-下偏差`。"),
    },
    {
        "req": "2 M50", "id": "I0284", "source": "vlm_read",
        "title": "表2 耐候性要求",
        "columns": ["表面处理", "基材", "中性盐雾试验（NSS试验）区域",
                    "中性盐雾试验（NSS试验）时间", "铜加速乙酸盐雾试验（CASS试验）", "要求"],
        "rows": [["电镀", "塑料", "/", "/", "24（h）", "按技术要求内容执行"],
                 ["电镀", "金属", "非可见区域", "96（h）", "/", M50_REQ],
                 ["电镀", "金属", "可见区域", "144（h）", "/", M50_REQ],
                 ["喷涂", "金属", "非可见区域", "96（h）", "/", M50_REQ],
                 ["喷涂", "金属", "可见区域", "144（h）", "/", M50_REQ]],
        "note": ("客户 PDF 为位图；hunyuan HTML 表（被截断）+ qwen 照抄覆盖全部取值 + 图面核对。"
                 "原表合并单元格（电镀/金属与喷涂/金属各跨 2 行、要求列跨 4 行）在文字表中展开重复；"
                 "CASS 全称按图面「铜加速乙酸盐雾试验」写（两通道 OCR 分别误作「调加速/硝酸」）；"
                 "塑料行 NSS 记为 `/`、CASS 记为 `24（h）`。"),
    },
    {
        "req": "9 761外管", "id": "I0430", "source": "vlm_read",
        "title": "Table 6 Test Cycle",
        "columns": ["Step", "High temperature", "Room temperature", "Low temperature",
                    "Room temperature", "Humidity and heat", "Room temperature",
                    "Low temperature", "Room temperature"],
        "rows": [["Time(h)", "15.5", "0.5", "7.5", "0.5", "15.5", "0.5", "7.5", "0.5"]],
        "note": ("客户 PDF 为位图；本表由系统 hunyuan OCR Markdown 表 + qwen 照抄读数一致重建"
                 "（15.5h/0.5h/7.5h 交替 8 列；表题 Table 6 Test Cycle 见图）。"),
    },
]


def _norm(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    for ch in " \t\r\n":
        s = s.replace(ch, "")
    return s.replace("~", "~").replace("－", "-").replace("–", "-").replace("—", "-")


def _cell_covered(cell, hay):
    """单元格是否能在某通道读数里找到（数字/短词按去空白子串；长句按数字覆盖）。"""
    c = _norm(cell)
    if not c or c in ("/", "-"):
        return True
    if c in hay:
        return True
    # 合并形式 +0.15/-0 → 两个数都出现即可
    if "/" in c and all(_norm(p) in hay for p in c.split("/") if p):
        return True
    # 长句：按数字覆盖（文字表述各通道会有 OCR 偏差，记录覆盖度即可）
    import re
    nums = re.findall(r"\d+(?:\.\d+)?", c)
    return bool(nums) and all(n in hay for n in nums)


def _coverage(row, channels):
    cov = {}
    for k, v in channels.items():
        if not v:
            continue
        hay = _norm(v)
        hit = 0
        tot = 0
        for cell in row["columns"] + [c for r in row["rows"] for c in r]:
            if not str(cell).strip():
                continue
            tot += 1
            if _cell_covered(cell, hay):
                hit += 1
        cov[k] = "%d/%d" % (hit, tot)
    return cov


def main():
    rows = json.load(open(RES, encoding="utf-8"))["rows"]
    by = {(r["req"], r["id"]): r for r in rows}
    tables = []
    for sp in SPECS:
        r = by.get((sp["req"], sp["id"]))
        if not r:
            raise SystemExit("缺读数行: %s %s" % (sp["req"], sp["id"]))
        spec = dict(sp)
        channels = {k: r.get(k) or "" for k in ("hunyuan_read", "copy_read", "qwen_read", "rot_read")}
        spec["evidence"] = {"channels": _coverage(sp, channels)}
        if sp["source"] == "vector_dxf":
            cand = [p for p in glob.glob(os.path.join(DXF_DIR, "*.dxf"))
                    if sp["dxf_key"] in os.path.basename(p)]
            if not cand:
                raise SystemExit("缺 DXF: %s" % sp["dxf_key"])
            dpath = cand[0]
            vt = tolerance_limit_table(dpath)
            if not vt:
                raise SystemExit("矢量解析失败: %s" % dpath)
            # 逐格核对：期望值允许补全末档上界
            if len(vt["rows"]) != len(sp["rows"]):
                raise SystemExit("矢量行数不符 %s" % dpath)
            for i, (vrow, erow) in enumerate(zip(vt["rows"], sp["rows"])):
                for j, (vc, ec) in enumerate(zip(vrow, erow)):
                    if vc == ec:
                        continue
                    # 仅允许 `>600~` → `>600~1200`（DXF 未写末档上界）
                    if j == 0 and ec.startswith(vc) and vc.endswith("~") and ec[len(vc):].isdigit():
                        continue
                    raise SystemExit("矢量值与终值不符 %s 行%d 列%d: %r vs %r"
                                     % (os.path.basename(dpath), i, j, vc, ec))
            spec["evidence"]["vector"] = {
                "dxf": os.path.basename(dpath),
                "anchor": "STANDARD TOLERANCE LIMITS",
                "copies": vt["copies"],
                "text_entities": "TEXT/MTEXT 逐格直读，17/18 格逐字一致，1 格（末档上界 1200）按图面补全",
            }
        tables.append(spec)
    doc = {
        "schema": "drawing_tables_86/v1",
        "generated_by": "scripts/build_drawing_tables86.py",
        "note": ("表格/标题栏类非标注条目的表格原文（结构化）。KB describe 直接渲染为 Markdown 表；"
                 "source=vector_dxf 为 DXF 真实 TEXT 解析，source=vlm_read 为系统双通道读数重建"
                 "（客户 PDF 为单层位图，部分源 DWG 文字已转曲线）。"),
        "tables": tables,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print("wrote", OUT, len(tables), "tables")
    for t in tables:
        print(" -", t["req"], t["id"], t["source"], t["evidence"])


if __name__ == "__main__":
    main()
