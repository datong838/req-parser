# -*- coding: utf-8 -*-
"""原因码注册表单测（reason-codes/1.0，v2 §十 #6 / §6.2 三处合流）。

为什么必须有这组用例
------------------
建档前盘点过：代码里**一个原因码都没有**（`grep reason_code` 零命中），
只有自由文本的 `DeliverRefused(reasons)` 和只计数的 `manifest.skipped`。
这意味着「failed 率为什么高」永远答不出来。本组用例守四条纪律：

1. 编号不重复、段位一致、字段完整 → 防止手改 JSON 时打错字
2. 未知码必须 fail-closed（抛错），不许"用了没登记的码还能跑"
3. primary 挑选规则固定（终态优先 → A>B>C>D → 编号小），
   否则「失败原因分布」不可聚合
4. **文档与注册表必须一致**（文档是生成的，手改即失败）——
   这是防止"代码改了文档没改"的唯一机械保障

运行：python tests/unit/test_reason_codes.py
"""
import os
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
sys.path.insert(0, os.path.join(ROOT, "src"))
import reason_codes as rc  # noqa: E402

n_ok = n_all = 0


def check(name, got, want, extra=""):
    global n_ok, n_all
    n_all += 1
    if got == want:
        n_ok += 1
    else:
        print("FAIL  %s\n       got=%r\n      want=%r %s" % (name, got, want, extra))


def raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    except Exception:
        return False
    return False


# ---------- 1. 注册表自身一致性 ----------
probs = rc.validate()
check("1.1 注册表校验无问题", probs, [], extra=str(probs))

reg = rc.load()
total = sum(len(v) for v in reg["by_segment"].values())
check("1.2 段齐全 A/B/C/D", sorted(reg["by_segment"].keys()), ["A", "B", "C", "D"])
check("1.3 总条数 58（建档次冻结，新增需同步改此断言；+C028 2026-12-14）", total, 58)
check("1.4 每段 13/12/28/5（2026-12-07 C013~C016；2026-12-08 C018~C022；2026-12-09 C023；2026-12-10 C024~C027；2026-12-14 C028 整体读确认）",
      [len(reg["by_segment"][s]) for s in "ABCD"], [13, 12, 28, 5])

# 方案里明文点名的 6 个码必须存在且拼写一字不差
for must in ("TEXT_LAYER_PSEUDO", "OOM_BATCH_REDUCE", "OOM_HARD",
             "VRAM_HEADROOM_LOW", "TILE_REMAP_DRIFT"):
    hit = [c for c in reg["by_code"] if c.endswith(must)]
    check("1.5 方案点名的 %s 已登记" % must, len(hit), 1, extra=str(hit))

# ---------- 2. fail-closed ----------
check("2.1 未知码 get() 抛 KeyError",
      raises(lambda: rc.get("A999_NOT_EXIST"), KeyError), True)
check("2.2 空 reasons 抛 ValueError",
      raises(lambda: rc.pick_primary([]), ValueError), True)
check("2.3 含未知码的 reasons 抛 KeyError",
      raises(lambda: rc.pick_primary(["A006_DUP_EXACT", "ZZZ_BOGUS"]), KeyError), True)

# ---------- 3. primary 挑选规则 ----------
# 终态优先：B004_OOM_HARD(终态) 应压过 A007_DUP_NEAR(非终态)
p, sec = rc.pick_primary(["A007_DUP_NEAR", "B004_OOM_HARD"])
check("3.1 终态优先（B004 压 A007）", p, "B004_OOM_HARD", extra="secondary=%s" % sec)
# 同为非终态时按段位：A 段压 C 段
p2, _ = rc.pick_primary(["C001_SINGLE_SOURCE", "A008_TEXT_LAYER_PSEUDO"])
check("3.2 段位优先（A008 压 C001）", p2, "A008_TEXT_LAYER_PSEUDO")
# 同段同终态按编号
p3, _ = rc.pick_primary(["C004_CONTRADICT", "C001_SINGLE_SOURCE"])
check("3.3 同段按编号（C001 压 C004）", p3, "C001_SINGLE_SOURCE")
# secondary 必须完整保留剩余
p4, s4 = rc.pick_primary(["A009_AUTHORITY_SUPPLEMENTARY", "C005_OCR_GAP_VALUE", "B011_IMAGE_DECODE_FAIL"])
check("3.4 secondary 保留全部剩余", sorted(s4),
      sorted(["C005_OCR_GAP_VALUE", "B011_IMAGE_DECODE_FAIL"]))
check("3.5 primary 非终态时选段位最小的", p4, "A009_AUTHORITY_SUPPLEMENTARY")

# ---------- 4. 语义一致性 ----------
check("4.1 A006 完全重复是终态", rc.is_terminal("A006_DUP_EXACT"), True)
check("4.2 A007 疑似重复不是终态（不删件，终闸在 KB）",
      rc.is_terminal("A007_DUP_NEAR"), False)
check("4.3 B003 缩批重试不是终态", rc.is_terminal("B003_OOM_BATCH_REDUCE"), False)
check("4.4 C001 单源不是终态（可经复核转 extracted）",
      rc.is_terminal("C001_SINGLE_SOURCE"), False)
# 纪律：need_confirm 类的码全部非终态（否则复核无路可走）
need_confirm_codes = [c for c, e in reg["by_code"].items() if "need_confirm" in e["disposition"]]
bad = [c for c in need_confirm_codes if rc.is_terminal(c)]
check("4.5 所有 need_confirm 类码均非终态", bad, [], extra=str(bad))
check("4.6 need_confirm 类码数量合理（≥6）", len(need_confirm_codes) >= 6, True,
      extra="n=%d %s" % (len(need_confirm_codes), need_confirm_codes))

# ---------- 5. 文档与注册表一致（防手改） ----------
gen = os.path.join(ROOT, "scripts", "gen_reason_codes_doc.py")
if os.path.exists(gen):
    r = subprocess.run([sys.executable, gen, "--check"],
                       capture_output=True, text=True, cwd=ROOT)
    check("5.1 生成文档与注册表一致", r.returncode, 0,
          extra=(r.stdout + r.stderr).strip()[:200])
else:
    check("5.1 生成脚本存在", False, True)

print()
print("REASON_CODES TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
