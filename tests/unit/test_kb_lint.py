# -*- coding: utf-8 -*-
"""依据卡机制测试（docs/kb + kb_lint）。

守的是**判定纪律**，不是"有没有写文档"：
- `lead`（LLM 说的）永远不能升成 anchored —— 否则就是用一个会幻觉的 oracle 换掉经验
- 缺页码 / 缺原文 / 没人核 → 只能 partial，不许说"有国标依据"
- 卡片格式错 → invalid，且**不计入统计**（否则坏卡也能凑覆盖率）
"""

import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import kb_lint as kl  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


CARD = """---
id: KB-901
claim: 测试用断言
tier: %(tier)s
source: %(source)s
locator: %(locator)s
quote: %(quote)s
verified_by: %(ver)s
used_by:
  - config/thresholds.json::THREAD_SWEEP_MIN
---

正文。
"""


def mk(tmp, **kw):
    # source 必须也参数化：第一版把它硬编码在模板里，mk(source="网上查的") 完全不生效，
    # 于是"source 写不出真出处"这条用例一直假绿（卡片仍是 GB/T 0000 → anchored）。
    d = dict(source="GB/T 0000《测试标准》",
             tier="primary", locator="第 3 章 / 3.2（p.17）",
             quote="牙底线画约四分之三圈，约为整圆的四分之三。",
             ver="自审 2026-11-26")
    d.update(kw)
    p = os.path.join(tmp, "KB-901-测试.md")
    io.open(p, "w", encoding="utf-8").write(CARD % d)
    return p


# ============ 1. 三档判定 ============
tmp = tempfile.mkdtemp(prefix="kb_")
try:
    mk(tmp)
    meta, body = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("完整卡 → anchored", st == "anchored", (st, why))

    mk(tmp, locator="第 3 章 螺纹画法（页码待补）")
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("locator 写『页码待补』→ partial（有出处 ≠ 依据落实）",
          st == "partial" and any("页码" in w for w in why), (st, why))

    mk(tmp, quote="（待补原文）")
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("quote 是占位符 → partial", st == "partial", (st, why))

    mk(tmp, ver="UNVERIFIED")
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("verified_by=UNVERIFIED → partial（没人核过不算锚定）",
          st == "partial", (st, why))

    mk(tmp, tier="lead")
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("tier=lead 即使三件齐 → 仍 partial（LLM 说的只是线索）",
          st == "partial" and any("lead" in w for w in why), (st, why))

    mk(tmp, tier="secondary")
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("tier=secondary → partial（二手资料要追到原文）", st == "partial", (st, why))

    mk(tmp, source="网上查的")
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("source 写不出真出处 → invalid（坏卡不许凑覆盖率）", st == "invalid", (st, why))

    mk(tmp, tier="随便")
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-901-测试.md"))
    st, why = kl.classify(meta, "KB-901-测试.md")
    check("tier 不在三档内 → invalid", st == "invalid", (st, why))

    # 文件名与 id 不一致
    mk(tmp)
    os.rename(os.path.join(tmp, "KB-901-测试.md"), os.path.join(tmp, "KB-902-错名.md"))
    meta, _ = kl.parse_card(os.path.join(tmp, "KB-902-错名.md"))
    st, why = kl.classify(meta, "KB-902-错名.md")
    check("文件名与 id 不一致 → invalid", st == "invalid", (st, why))

    # 缺 front-matter
    io.open(os.path.join(tmp, "KB-903-无头.md"), "w", encoding="utf-8").write("# 只有正文\n")
    meta, why = kl.parse_card(os.path.join(tmp, "KB-903-无头.md"))
    check("缺 front-matter → 记错误而不是静默跳过", meta is None and "front-matter" in why, why)
finally:
    shutil.rmtree(tmp, ignore_errors=True)


# ============ 2. front-matter 解析 ============
_fm = kl._parse_yaml("""id: KB-777
tier: primary
quote: >
  第一行原文
  第二行原文
used_by:
  - a::b
  - c::d
""")
check("折叠块 > 会拼成一行", "第一行原文 第二行原文" in _fm["quote"], _fm.get("quote"))
check("列表解析成 list", _fm["used_by"] == ["a::b", "c::d"], _fm.get("used_by"))


# ============ 3. 真实仓库状态 ============
rep = kl.run()
check("真实仓库：17 条语义判据被识别（8 条阈值 + 4 组词表 + 5 条 measured/assumed）",
      rep["total"] == 17, rep["total"])
check("真实仓库：KB-001 让 THREAD_SWEEP_MIN/MAX 至少到 partial",
      all(r["state"] != "none" for r in rep["rows"]
          if r["key"] in ("THREAD_SWEEP_MIN", "THREAD_SWEEP_MAX")),
      [r for r in rep["rows"] if r["key"].startswith("THREAD")])
check("真实仓库：anchored ≥ 3（KB-001/002 已落原文）",
      rep["counts"]["anchored"] >= 3, rep["counts"])
check("none 的判据被点名（不许静默当有依据）",
      all(r["cards"] == [] for r in rep["rows"] if r["state"] == "none")
      and rep["counts"]["none"] > 0, rep["counts"])

print("KB_LINT TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
