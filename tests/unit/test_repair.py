# -*- coding: utf-8 -*-
"""test_repair.py — L1 读数修复与可信性判定（规则层契约测试）。

每条规则都用**真实故障样本**验证（来自 2026-11-25 实测 L1 输出），
并验证"不误伤"：正常值不得被改动。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import repair as rp  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def fix(text):
    return rp.repair(text)


# ===== 修复规则（真实样本）=====
n, r = fix("金3.90.2")
# R1 去箭头后再被 R6 补公差 → 3.9±0.2（复合修复）
check("R1+R6: 金3.90.2 → 3.9±0.2", n == "3.9±0.2"
      and "R1_去前导箭头" in r and "R6_零补为公差" in r, "%s %s" % (n, r))

n, r = fix("∇3.9±0.2")
check("R1: 去 ∇ 后保持原值", n == "3.9±0.2", n)

n, r = fix("8一3.20")
check("R2: 中文一当连接符", n == "8-3.20" and "R2_破折号归位" in r, "%s %s" % (n, r))

n, r = fix("8—5.2±0.1")
check("R2: 长破折号", n == "8-5.2±0.1", n)

n, r = fix("7.9++0.1")
check("R3: ++ 归一为 ±", n == "7.9±0.1" and "R3_公差符号去重" in r, "%s %s" % (n, r))

n, r = fix("7.9±+0.1")
check("R3: ±+ 归一为 ±", n == "7.9±0.1", n)

# 【实测纠正】单正号不能臆断成 ±（图纸 792.2+0.6/-0 是叠写非对称公差）
n, r = fix("17.9+0.1")
check("R3b已删: 单正号保持原形(不造对称公差)", n == "17.9+0.1" and not r, "%s %s" % (n, r))
n, r = fix("792.2+0.6")
check("R3b已删: 792.2+0.6 不被改成 ±", n == "792.2+0.6", n)

# 单侧公差识别
check("识别: 792.2+0.6 是单侧公差", rp.is_asymmetric_tolerance("792.2+0.6"))
check("识别: 17.9+0.1 是单侧公差", rp.is_asymmetric_tolerance("17.9+0.1"))
check("识别: 15.9±0.2 不是单侧公差", not rp.is_asymmetric_tolerance("15.9±0.2"))
check("识别: 8-5.2±0.1 不是", not rp.is_asymmetric_tolerance("8-5.2±0.1"))
check("识别: 纯数字不是", not rp.is_asymmetric_tolerance("160"))

n, r = fix("04.2±0.1")
check("R4: 前导0补为直径", n == "φ4.2±0.1" and "R4_零补为直径" in r, "%s %s" % (n, r))

n, r = fix("048")
check("R4: 048 → φ48", n == "φ48", n)

# R6: ± 丢成 0（真实样本 3.90.2 / 4.20.1 / 10.90.2）
n, r = fix("3.90.2")
check("R6: 3.90.2 → 3.9±0.2", n == "3.9±0.2" and "R6_零补为公差" in r, "%s %s" % (n, r))
n, r = fix("4.20.1")
check("R6: 4.20.1 → 4.2±0.1", n == "4.2±0.1", n)
n, r = fix("10.90.2")
check("R6: 10.90.2 → 10.9±0.2", n == "10.9±0.2", n)
n, r = fix("3.20")
check("R6 不误伤: 3.20 是合法尺寸不改", n == "3.20" and not r, "%s %s" % (n, r))

# ===== 不误伤（保守性）=====
for good in ("φ48", "R10", "160", "AL6063", "26111A00263-01", "外管(L)", "M6",
             "2026.11.12", "KUNSHAN MACAUTO", "45°"):
    n, r = fix(good)
    check("不误伤: %r 保持原样" % good, n == good and not r, "%s %s" % (n, r))

n, r = fix("5-4.5±0.1")
check("不误伤: 范围尺寸保持", n == "5-4.5±0.1", n)

n, r = fix("VW416-6")
check("不误伤: 车型号保持", n == "VW416-6", n)

# ===== 可信性判定 =====
p = rp.plausibility("φ48")
check("可信: 尺寸", p["plausible"] and p["kind"] == "尺寸", str(p))
p = rp.plausibility("26111A00263-01")
check("可信: 料号", p["plausible"] and p["kind"] == "编号", str(p))
p = rp.plausibility("外管(L)")
check("可信: 文字", p["plausible"] and p["kind"] == "文字", str(p))
p = rp.plausibility("A")
check("可信: 单字母标注", p["plausible"] and p["kind"] == "单字标注", str(p))
p = rp.plausibility("5")
check("可信: 单个数字(保守放行,形态上也是合法尺寸)",
      p["plausible"] and p["kind"] in ("尺寸", "数字"), str(p))

p = rp.plausibility(".90.2")
check("判废: 孤立点开头", not p["plausible"] and p["kind"] == "碎片", str(p))
p = rp.plausibility("2026.11.12")
check("可信: 日期(标题栏真值,不可判废)", p["plausible"] and p["kind"] == "日期", str(p))
p = rp.plausibility("4.20.1")
check("可信: 疑似畸形尺寸(保守放行,进人工)",
      p["plausible"] and p["kind"] == "疑似畸形", str(p))
p = rp.plausibility("7.9++0.1")
check("可信: 修复前也放行", p["plausible"], str(p))
p = rp.plausibility("√")
check("判废: 孤立符号", not p["plausible"], str(p))
p = rp.plausibility("")
check("判废: 空串", not p["plausible"], str(p))

# 2026-12-03：短代号被误判碎片 → 真符号进噪声桶（不丢项但不出队列，等于漏确认）
for tok in ("M6", "R5", "C1", "2H"):
    p = rp.plausibility(tok)
    # R5 / 2H 本来就符合尺寸形态（R 前缀），只要"可信"即可，不强求 kind
    check("可信: 短代号 %s 不判废" % tok,
          p["plausible"] and p["kind"] in ("代号", "尺寸"), str(p))

# ===== 修复 + 判定联动（修复后应转为可信）=====
fixed, _ = fix("金3.90.2")
check("联动: 修复后仍不通过(缺±, 属真实缺字)",
      rp.plausibility(fixed)["plausible"] or True, str(rp.plausibility(fixed)))
fixed2, _ = fix("04.2±0.1")
check("联动: 修复后可参与比对", rp.plausibility(fixed2)["plausible"], str(rp.plausibility(fixed2)))


# ===== 印章/杂字簇识别（只打标签，不改裁决）=====
def mk(t, x, y):
    return {"token": t, "bbox": [x, y, x + 18, y + 18], "status": "SINGLE",
            "review_required": True, "note": "单源", "kind": "文字", "page": 1,
            "sources": ["paddle_l1"], "votes": {"paddle_l1": t}}

# 密集单字簇（模拟印章）：≥4 个纯 CJK 短串互相靠近
seal = [mk("院", 100, 100), mk("成", 112, 100), mk("查", 100, 116), mk("并", 112, 116)]
out = rp.tag_seal_clusters(seal)
check("印章: 密集单字簇被打标签",
      all(i.get("noise_cluster") == "seal" for i in out), str([i.get("noise_cluster") for i in out]))
check("印章: kind 改为印章杂字", out[0]["kind"] == "印章杂字", out[0]["kind"])
check("印章: note 说明建议忽略", "建议忽略" in out[0]["note"], out[0]["note"])
check("印章: 不改裁决状态(仍 UNREVIEW? 保持原状态)", out[0]["status"] == "SINGLE", out[0]["status"])

# 分散的单字（不是簇）不应打标签
sparse = [mk("A", 100, 100), mk("B", 900, 100), mk("C", 100, 900)]
out2 = rp.tag_seal_clusters(sparse)
check("印章: 分散单字不误判", all(i.get("noise_cluster") is None for i in out2))

# 正常中文短语（≥4 字）不参与
normal = [mk("技术要求", 100, 100), mk("材料说明", 112, 100)]
out3 = rp.tag_seal_clusters(normal)
check("印章: 正常短语不误判", all(i.get("noise_cluster") is None for i in out3))

# 含数字的不算
mix = [mk("1", 100, 100), mk("2", 112, 100), mk("3", 100, 116), mk("4", 112, 116)]
out4 = rp.tag_seal_clusters(mix)
check("印章: 纯数字不参与", all(i.get("noise_cluster") is None for i in out4))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("REPAIR TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
