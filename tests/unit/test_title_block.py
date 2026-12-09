# -*- coding: utf-8 -*-
"""标题栏属性读取与"材料-工艺一致性"检查的单元测试。

实测依据（2026-11-26，`CAD图纸集_T01-T05.dxf`）：
- 标题栏块定义含 **14 个 ATTDEF**：图样代号 / 图样名称 / 企业名称 /
  `产品名称或材料标记` / 工艺 / 比例 / 日期 / 设计 / 审核 / 标准化 ...
- 9 个图框的属性**都有值**（7/14 非空），例如：
    T04 顶尖 一版材料 `45`（碳钢）、另一版材料 `PLA`（塑料），
    而技术要求写"1. 顶尖头部渗碳淬火，硬度为40~45HRC"
  → 塑料不可能渗碳淬火 = T04-5「标题栏材料与工艺要求不符」，可确定性检出。

关键设计约束：
1. **用「图样代号」配对，而不是靠文本相似度猜**（实测 9 个图框的代号明确）
2. 材料→工艺规则放**表**里（可按企业标准替换），逻辑只写通用判据
3. 只在"明确矛盾"时报，拿不准一律**不报**（宁可漏报不误报——误报会消耗信任）
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402

import title_block as tb  # noqa: E402

_n = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


# ============ 1. 材料分类（表驱动，可替换）============
check("材料: 45 是碳钢", tb.classify_material("45") == "carbon_steel",
      tb.classify_material("45"))
check("材料: 45# 也识别", tb.classify_material("45#") == "carbon_steel",
      tb.classify_material("45#"))
check("材料: HT150 是灰铸铁", tb.classify_material("HT150") == "cast_iron",
      tb.classify_material("HT150"))
check("材料: HT200 是灰铸铁", tb.classify_material("HT200") == "cast_iron")
check("材料: QT450-10 是球墨铸铁", tb.classify_material("QT450-10") == "ductile_iron",
      tb.classify_material("QT450-10"))
check("材料: PLA 是塑料", tb.classify_material("PLA") == "plastic",
      tb.classify_material("PLA"))
check("材料: ABS 是塑料", tb.classify_material("ABS") == "plastic")
check("材料: 40Cr 是合金钢", tb.classify_material("40Cr") == "alloy_steel",
      tb.classify_material("40Cr"))
check("材料: 空值 → unknown（不猜）", tb.classify_material("") == "unknown")
check("材料: 未知牌号 → unknown（不猜）", tb.classify_material("XYZ999") == "unknown",
      tb.classify_material("XYZ999"))

# ============ 2. 工艺词提取 ============
check("工艺: 提取淬火", "quench" in tb.extract_processes("顶尖头部渗碳淬火，硬度40~45HRC"))
check("工艺: 提取渗碳", "carburize" in tb.extract_processes("渗碳淬火"))
check("工艺: 提取调质", "temper" in tb.extract_processes("调制处理后硬度190~230HBW"))
check("工艺: 提取注塑", "injection" in tb.extract_processes("塑料制件注塑成型"))
check("工艺: 无工艺词 → 空集", not tb.extract_processes("未注倒角为C1"))

# ============ 3. 材料-工艺冲突（核心判据）============
# 塑料 + 渗碳淬火/HRC → 冲突（T04-5 真实场景）
r = tb.check_material_process("PLA", "1. 顶尖头部渗碳淬火，硬度为40~45HRC")
check("冲突: PLA + 渗碳淬火 → 报冲突", len(r) >= 1, str(r))
check("冲突: 说明里点明材料与工艺",
      "PLA" in r[0]["reason"] and ("渗碳" in r[0]["reason"] or "淬火" in r[0]["reason"]),
      str(r[0]["reason"]) if r else "")
check("冲突: 严重度为 high（材料学上不可能）", r[0]["severity"] == "high", str(r[0]))

# 碳钢 + 渗碳淬火 → 合理，不报
r = tb.check_material_process("45", "1. 顶尖头部渗碳淬火，硬度为40~45HRC")
check("合理: 45钢 + 渗碳淬火 → 不报", r == [], str(r))

# 铸铁 + 渗碳 → 冲突（渗碳只适用于低碳钢）
r = tb.check_material_process("HT150", "1. 渗碳淬火，硬度40~45HRC")
check("冲突: 铸铁 + 渗碳 → 报冲突", len(r) >= 1, str(r))

# 铸铁 + 时效 → 合理
r = tb.check_material_process("HT200", "1. 铸件时效处理，消除内应力")
check("合理: 铸铁 + 时效 → 不报", r == [], str(r))

# 金属材料 + 技术要求提到"塑料" → 冲突（T03-4 真实场景）
r = tb.check_material_process("HT150", "1. 塑料制件注塑成型，脱模斜度1°")
check("冲突: 金属材料 + 塑料工艺 → 报冲突", len(r) >= 1, str(r))

# 材料缺失 → 不报（不猜）
r = tb.check_material_process("", "1. 渗碳淬火")
check("不猜: 材料为空 → 不报", r == [], str(r))
# 材料未知牌号 → 不报
r = tb.check_material_process("XYZ999", "1. 渗碳淬火")
check("不猜: 未知材料 → 不报", r == [], str(r))
# 无工艺描述 → 不报
r = tb.check_material_process("PLA", "1. 未注倒角为C1")
check("不猜: 无工艺词 → 不报", r == [], str(r))

# ============ 4. 读 ATTRIB ============
doc = ezdxf.new("R2010")
blk = doc.blocks.new(name="标题栏")
blk.add_attdef("图样代号", (0, 0), dxfattribs={"height": 3})
blk.add_attdef("图样名称", (0, 5), dxfattribs={"height": 3})
blk.add_attdef("产品名称或材料标记", (0, 10), dxfattribs={"height": 3})
msp = doc.modelspace()
ins = msp.add_blockref("标题栏", (0, 0), dxfattribs={"layer": "图框层"})
ins.add_auto_attribs({"图样代号": "T01", "图样名称": "矩形花键套",
                      "产品名称或材料标记": "45"})
atts = tb.read_attribs(ins)
check("ATTRIB: 读出图样代号", atts.get("图样代号") == "T01", str(atts))
check("ATTRIB: 读出材料", atts.get("产品名称或材料标记") == "45", str(atts))
check("ATTRIB: 空属性不出现在非空结果里", "工艺" not in atts, str(atts))

# ============ 5. 用图样代号配对 ============
blocks = [
    {"frame": "F1", "attribs": {"图样代号": "T01", "产品名称或材料标记": "45"}},
    {"frame": "F2", "attribs": {"图样代号": "T01", "产品名称或材料标记": "45"}},
    {"frame": "F3", "attribs": {"图样代号": "T03", "产品名称或材料标记": "HT150"}},
    {"frame": "F4", "attribs": {"图样代号": "T04", "产品名称或材料标记": "45"}},
    {"frame": "F5", "attribs": {"图样代号": "T04", "产品名称或材料标记": "PLA"}},
]
pairs = tb.pair_by_drawing_no(blocks)
check("配对: T01 有一对", any(p["drawing_no"] == "T01" and len(p["frames"]) == 2
                             for p in pairs), str(pairs))
check("配对: T03 单版（frames=1，标记 single）",
      any(p["drawing_no"] == "T03" and len(p["frames"]) == 1 for p in pairs), str(pairs))
check("配对: T04 一对且材料不同被标出",
      any(p["drawing_no"] == "T04" and p.get("material_conflict") for p in pairs),
      str([p for p in pairs if p["drawing_no"] == "T04"]))

# 缺代号的图框不应硬塞进配对
blocks2 = blocks + [{"frame": "F9", "attribs": {}}]
pairs2 = tb.pair_by_drawing_no(blocks2)
check("配对: 无代号图框单独归入 unknown",
      any(p["drawing_no"] == "" for p in pairs2), str([p["drawing_no"] for p in pairs2]))

# ============ 5b. 剖面线图案 × 材料（T05-3 真实场景）============
# 金属 HT200 用了 ANSI37（非金属交叉网格）→ 报；用 ANSI31（金属斜线）→ 不报
r = tb.check_hatch_material("HT200", {"ANSI37"})
check("剖面样式: 金属 + ANSI37 → 报", len(r) == 1, str(r))
check("剖面样式: 说明点明金属/非金属", "非金属" in r[0]["reason"], r[0]["reason"])
check("剖面样式: 严重度 medium（需确认，非绝对）", r[0]["severity"] == "medium", str(r[0]))
check("剖面样式: 金属 + ANSI31 → 不报", tb.check_hatch_material("HT200", {"ANSI31"}) == [])
check("剖面样式: 塑料 + ANSI31 → 报", len(tb.check_hatch_material("PLA", {"ANSI31"})) == 1)
check("剖面样式: 塑料 + ANSI37 → 不报", tb.check_hatch_material("PLA", {"ANSI37"}) == [])
check("剖面样式: 材料未知 → 不报", tb.check_hatch_material("", {"ANSI37"}) == [])
check("剖面样式: 无剖面 → 不报", tb.check_hatch_material("HT200", set()) == [])
check("剖面样式: 未登记图案（如 SOLID）→ 不报",
      tb.check_hatch_material("HT200", {"SOLID"}) == [])

# ============ 6. 两版标题栏的字段差异 ============
r = tb.diff_attribs({"图样代号": "T04", "产品名称或材料标记": "45", "比例": "1:1"},
                    {"图样代号": "T04", "产品名称或材料标记": "PLA", "比例": "1:1"})
check("字段差异: 只报变化字段",
      len(r) == 1 and r[0]["field"] == "产品名称或材料标记", str(r))
check("字段差异: 带 ok/ng 值", r[0]["ok"] == "45" and r[0]["ng"] == "PLA", str(r))

r = tb.diff_attribs({"图样代号": "T01"}, {"图样代号": "T01"})
check("字段差异: 完全相同 → 空", r == [], str(r))

# 一方缺字段也算差异（缺失字段不能悄悄忽略）
r = tb.diff_attribs({"图样代号": "T01", "比例": "1:1"}, {"图样代号": "T01"})
check("字段差异: 一方缺字段 → 报出", len(r) == 1 and r[0]["field"] == "比例", str(r))

print("-" * 56)
print("TITLE_BLOCK TEST %d/%d" % (_n[0] - len(_fail), _n[0]))
if _fail:
    print("FAILED:", _fail)
    sys.exit(1)
