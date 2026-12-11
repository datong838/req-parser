# -*- coding: utf-8 -*-
"""BOM 序号识别（seq_marks）单元回归。

样本全部取自 2026-12-10 批次2 契约的**真实 bbox**（H67A / H66A二排 / 761），
不是构造值。每条注明来源 id，便于回查。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import seq_marks as S  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def it(tok, bbox, page=1, dom="dimension", rev=True, **kw):
    d = {"token": tok, "bbox": bbox, "page": page, "domain": dom,
         "status": "SINGLE", "review_required": rev, "l4": {}}
    d.update(kw)
    return d


# ---------------------------------------------------------------- 正例：真实序号带
# H67A I0152/I0156/I0158/I0160：右侧竖排 4→3→2→1
H67A = [
    it("4", [2767.0, 1882.5, 2779.8, 1897.7]),
    it("3", [2769.1, 1910.5, 2779.8, 1927.9]),
    it("2", [2769.1, 1944.1, 2779.8, 1961.5]),
    it("1", [2769.1, 1978.2, 2778.2, 1993.9]),
]
runs = S.find_runs(H67A)
check("H67A 4/3/2/1 竖排识别", len(runs) == 1 and runs[0]["values"] == [4, 3, 2, 1],
      str(runs))
n = S.sweep(H67A)
check("H67A sweep 改 4 条", n == 4, str(n))
check("H67A domain 全变 seq_mark",
      all(x["domain"] == "seq_mark" for x in H67A))
check("H67A review_required 保持 True（零丢弃）",
      all(x["review_required"] for x in H67A))
check("H67A 原因码 C024", all(x["l4"].get("reason_code") == S.REASON_CODE for x in H67A))
check("H67A 保留原 domain", all(x["superseded_domain"] == "dimension" for x in H67A))
check("H67A token 未被改写", [x["token"] for x in H67A] == ["4", "3", "2", "1"])
check("H67A 带序列元信息", all(x["seq_run"]["n"] == 4 for x in H67A))

# H66A二排 I0204/I0206/I0208/I0211：4→3→2→1，数字 1 只有 6.9px 宽（旧短边判据会漏）
H66A2 = [
    it("4", [2780.8, 1887.0, 2793.6, 1902.1]),
    it("3", [2781.9, 1916.1, 2793.6, 1934.6]),
    it("2", [2782.4, 1943.5, 2793.6, 1961.5]),
    it("1", [2784.0, 1983.8, 2790.9, 1998.4]),
]
runs2 = S.find_runs(H66A2)
check("H66A二排 4/3/2/1（窄 1）识别", len(runs2) == 1 and runs2[0]["values"] == [4, 3, 2, 1],
      str(runs2))

# H66A三排 I0228/I0229/I0230：4→3→2
H66A3 = [
    it("4", [2759.0, 1927.3, 2771.2, 1943.5]),
    it("3", [2759.0, 1957.5, 2771.2, 1975.5]),
    it("2", [2759.0, 1988.3, 2771.2, 2006.2]),
]
runs3 = S.find_runs(H66A3)
check("H66A三排 4/3/2 识别", len(runs3) == 1 and runs3[0]["values"] == [4, 3, 2], str(runs3))

# ---------------------------------------------------------------- 反例：不许误伤
# 两个散落单数字（不足 3 个）
check("不足 3 个不判", S.find_runs([
    it("2", [100, 100, 112, 115]), it("8", [900, 900, 912, 915])]) == [])

# 3 个同列但值不连续（2/8/4）—— 真尺寸也可能这样，不许动
check("同列不连续不判", S.find_runs([
    it("2", [100, 100, 112, 118]),
    it("8", [100, 300, 112, 318]),
    it("4", [100, 500, 112, 518]),
    it("2", [100, 700, 112, 718])]) == [])

# 连续但只有 2 个（1/2）—— 巧合太多
check("连续 2 个不判", S.find_runs([
    it("1", [100, 100, 112, 118]), it("2", [100, 300, 112, 318])]) == [])

# 方向反复（4/3/4/3）不是序列
check("方向反复不判", S.find_runs([
    it("4", [100, 100, 112, 118]), it("3", [100, 300, 112, 318]),
    it("4", [100, 500, 112, 518]), it("3", [100, 700, 112, 718])]) == [])

# 字高差太大（两个视图里的同 x 巧合）：12px vs 34px
check("字高不一致不判", S.find_runs([
    it("1", [100, 100, 112, 112]), it("2", [100, 300, 112, 312]),
    it("3", [100, 500, 112, 512]), it("4", [100, 700, 146, 734])]) == [])

# 间距突然拉大 20 倍（跨视图）：不许聚成一列
check("间距突变不判", S.find_runs([
    it("1", [100, 100, 112, 118]), it("2", [100, 130, 112, 148]),
    it("3", [100, 160, 112, 178]), it("4", [100, 4000, 112, 4018])]) == [])

# 已放行（review_required=False）的不动
relaxed = [it("1", [100, 100, 112, 118], rev=False),
           it("2", [100, 130, 112, 148], rev=False),
           it("3", [100, 160, 112, 178], rev=False)]
check("已放行项不动", S.sweep(relaxed) == 0 and all(x["domain"] == "dimension" for x in relaxed))

# 非尺寸域不动（形位/公差里的数字不是序号）
other = [it("1", [100, 100, 112, 118], dom="form_tol"),
         it("2", [100, 130, 112, 148], dom="form_tol"),
         it("3", [100, 160, 112, 178], dom="form_tol")]
check("非 dimension 域不动", S.sweep(other) == 0)

# 多位数（10/11/12）不是单数字序号 —— 留给尺寸判定
multi = [it("10", [100, 100, 120, 118]), it("11", [100, 130, 120, 148]),
         it("12", [100, 160, 120, 178])]
check("多位数不判", S.sweep(multi) == 0)

# 裸零不参与序号（0 更可能是尺寸线端点碎片），但旁边 1/2/3 仍要识别
zero = [it("0", [100, 100, 112, 118]), it("1", [100, 130, 112, 148]),
        it("2", [100, 160, 112, 178]), it("3", [100, 190, 112, 208])]
nz = S.sweep(zero)
check("裸零自身不被改", zero[0]["domain"] == "dimension")
check("裸零旁的 1/2/3 仍识别", nz == 3 and all(x["domain"] == "seq_mark" for x in zero[1:]),
      str(nz))

# 同行（横排）序号：同一 y，x 递增
row = [it("1", [100, 200, 112, 218]), it("2", [140, 200, 152, 218]),
       it("3", [180, 200, 192, 218])]
runsr = S.find_runs(row)
check("同行 1/2/3 识别", len(runsr) == 1 and runsr[0]["axis"] == "row", str(runsr))

# page 隔离：两页各自只有 2 个，不跨页拼成 4 个
cross = [it("1", [100, 100, 112, 118], page=1), it("2", [100, 130, 112, 148], page=1),
         it("3", [100, 100, 112, 118], page=2), it("4", [100, 130, 112, 148], page=2)]
check("不跨页拼接", S.sweep(cross) == 0)

# ---------------------------------------------------------------- 归因文案（轮次 5 修正）
# 2026-12-10 探针实测 12 条 seq_mark（H67A/H66A二排/H66A三排）全部落在
# 页面右下标题栏（rx≈0.79, ry≈0.76~0.82），紧邻 `10、表面处理` / `11` /
# `12、测试要求` / `切面垂直度0.1mm以内` —— **技术要求条目旁，不是零件引线标号**。
# 旧文案写死 "BOM 序号（引线标号）" 属归因错：处置对、解释错，比不写更糟。
print("[归因] 文案不得断言未经验证的'BOM/零件标号'")
_b = [it("4", [2767, 1882, 2780, 1898]), it("3", [2769, 1910, 2780, 1928]),
      it("2", [2769, 1944, 2780, 1961]), it("1", [2769, 1978, 2778, 1994])]
S.sweep(_b)
check("note 不出现 'BOM 序号'", all("BOM 序号" not in (x.get("note") or "") for x in _b),
      str([x.get("note") for x in _b]))
check("note 用中性描述 '连续单数字带'",
      all("连续单数字带" in (x.get("note") or "") for x in _b),
      str([x.get("note") for x in _b]))
check("l4.note 不出现 'BOM 序号'",
      all("BOM 序号" not in str((x.get("l4") or {}).get("note") or "") for x in _b),
      str([(x.get("l4") or {}).get("note") for x in _b]))
check("seq_run 记下轴/值/页（可回查）",
      all((x.get("seq_run") or {}).get("values") == [4, 3, 2, 1] for x in _b),
      str([x.get("seq_run") for x in _b]))
check("seq_run 带归属未知标记（不猜是 BOM 还是行号）",
      all((x.get("seq_run") or {}).get("kind") == "unknown_sequence" for x in _b),
      str([(x.get("seq_run") or {}).get("kind") for x in _b]))
check("domain 仍是 seq_mark（处置不变）",
      all(x["domain"] == "seq_mark" for x in _b))

# ---------------------------------------------------------------- 对角连续编号（轮次 18）

# 真实事故：G68 L-2 有 6 条单源 `12`~`17`，x、y 同时递增（沿约 22° 斜线），
# 值步长 1 连续、间距 140~191px（cv=0.12）。**尺寸链不会正好是 12,13,14,15,16,17**
# —— 这是编号（检验项/尺寸链序号）。而原有判据只认「同列/同行」，抓不到对角。
# bbox 是契约里的真实值（page_px@300）。
_DIAG = [
    it("12", [1501, 220, 1531, 242]),
    it("13", [1678, 295, 1705, 318]),
    it("14", [1846, 358, 1871, 380]),
    it("15", [1989, 415, 2014, 437]),
    it("16", [2117, 471, 2144, 493]),
    it("17", [2277, 581, 2296, 602]),
]
_runs = S.find_runs(_DIAG)
check("对角连续编号被抓到（1 组）", len(_runs) == 1,
      str([(g["axis"], g["values"]) for g in _runs]))
if _runs:
    check("值序列 12→17", _runs[0]["values"] == [12, 13, 14, 15, 16, 17],
          str(_runs[0]["values"]))
    check("axis 标为 diag（不冒充行/列）", _runs[0]["axis"] == "diag", str(_runs[0]["axis"]))

# 反例 1：值不连续（12,13,15）—— 尺寸链可能真的这样，不该抓
_bad1 = [_DIAG[0], _DIAG[1],
         it("15", [1989, 415, 2014, 437])]
check("值不连续 → 不抓", S.find_runs(_bad1) == [], str(S.find_runs(_bad1)))

# 反例 2：方向乱（第 3 个点往回折，角度差 > 15°）
_bad2 = [
    it("1", [1000, 1000, 1030, 1022]),
    it("2", [1200, 1080, 1230, 1102]),
    it("3", [1150, 900, 1180, 922]),      # 折回去
    it("4", [1350, 1250, 1380, 1272]),
]
check("方向折返 → 不抓", S.find_runs(_bad2) == [], str(S.find_runs(_bad2)))

# 反例 3：间距极不均（cv > 0.5）
_bad3 = [
    it("1", [1000, 1000, 1030, 1022]),
    it("2", [1050, 1030, 1080, 1052]),    # 很近
    it("3", [1600, 1400, 1630, 1422]),    # 很远
]
check("间距不均 → 不抓", S.find_runs(_bad3) == [], str(S.find_runs(_bad3)))

# 反例 4：只有 2 个
check("不足 3 个 → 不抓", S.find_runs(_DIAG[:2]) == [], str(S.find_runs(_DIAG[:2])))

# 反例 5：不占队列的（review=False）不参与
_norev = [it(t, b, rev=False) for t, b in
          [("1", [1000, 1000, 1030, 1022]), ("2", [1200, 1080, 1230, 1102]),
           ("3", [1400, 1160, 1430, 1182])]]
check("review=False 不参与", S.find_runs(_norev) == [], str(S.find_runs(_norev)))


# ---------------------------------------------------------------- 汇总
ok = sum(1 for _, c, _ in results if c)
for name, cond, detail in results:
    if not cond:
        print("FAIL %s  %s" % (name, detail))
print("SEQ_MARKS TEST %d/%d" % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)
