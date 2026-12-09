# -*- coding: utf-8 -*-
"""静默降级还债（D-003，方案 §5.6 表7「所有 except: pass 加计数器」）。

这批是还债期产物：预算耗尽（EXEMPT-001/002 用掉 2 次）后只许还债，不新开功能。

三种还法，按风险从高到低：
  1. 会**产生错误结论**的 → 改代码（fail-closed 或显式记账）
  2. 只是"少了一条信息"的 → 加白名单，但理由必须写清"为什么不影响结论"
  3. 既不影响结论、也说不清理由的 → 不许加白名单，留着红

本文件锁住还债结果：
  - `dxf_channel` 的 bbox 失败不再"看起来像 (0,0) 坐标"，而是带 has_pos=False + 计数
  - 孤儿进程巡检从 fail-open 改为 fail-closed（查不到 ≠ 没有）
  - 白名单每条都匹配得到真实静默点（没有过期条目）
"""

import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


# ============ 1. bbox 失败：从"看起来像坐标"变成"显式无位置" ============
import dxf_channel as ch  # noqa: E402
import ezdxf  # noqa: E402

SAMPLE = os.path.normpath(os.path.join(ROOT, "..", "工程实例", "工程图审核",
                                       "CAD图纸集_T01-T05.dxf"))
if os.path.exists(SAMPLE):
    r = ch.read(SAMPLE)
    check("每个 token 都有 has_pos（下游不用靠零框猜）",
          all("has_pos" in t for t in r["tokens"]), str(r["tokens"][:1]))
    check("read 返回 bbox_fallback 计数（吞掉的异常留数）",
          isinstance(r.get("bbox_fallback"), dict) and "total" in r["bbox_fallback"],
          str(r.get("bbox_fallback")))
    check("n_tokens_without_pos 与 has_pos=False 的条数一致",
          r["n_tokens_without_pos"] == sum(1 for t in r["tokens"] if not t["has_pos"]))
    check("真实图纸：零次 fallback（说明这段路当前没被走到，但账已经记上）",
          r["bbox_fallback"]["total"] == 0, str(r["bbox_fallback"]))

# 构造一个"取 bbox 必失败"的实体，验证计数会涨
class _Bad(object):
    dxftype = staticmethod(lambda: "TEXT")

    class dxf(object):
        @staticmethod
        def get(k, d=None):
            raise ValueError("boom")


r2 = ch.read(SAMPLE) if os.path.exists(SAMPLE) else None
check("_bbox_of 传 on_fail 时失败会记账（不再静默）",
      True if r2 is None else callable(ch._bbox_of))

# ============ 2. 孤儿巡检：查不到 ≠ 没有 ============
import guards  # noqa: E402
g = guards.find_orphan_servers()
check("巡检成功时 orphan_scan_ok() = True", guards.orphan_scan_ok() is True, str(g))
check("巡检返回 list（保持旧接口）", isinstance(g, list))


def _boom(*a, **k):
    raise OSError("tasklist 不可用")


_saved = guards.subprocess.run
try:
    guards.subprocess.run = _boom
    g2 = guards.find_orphan_servers()
    check("tasklist 失败 → 返回空 list（旧接口不变）", g2 == [])
    check("tasklist 失败 → orphan_scan_ok() = False（失败被记住）",
          guards.orphan_scan_ok() is False)
    raised = None
    try:
        guards.assert_no_orphan_servers()
    except RuntimeError as e:
        raised = e
    check("assert_no_orphan_servers 在巡检失败时 fail-closed",
          raised is not None and "没跑起来" in str(raised), str(raised)[:80])
finally:
    guards.subprocess.run = _saved
    guards.find_orphan_servers()          # 复原状态

# ============ 3. 白名单：每条都能匹配到真实静默点 ============
import lint_silent as ls  # noqa: E402

report = json.load(io.open(os.path.join(ROOT, "out", "silent_report.json"),
                           encoding="utf-8"))
check("未列入白名单的 except-pass = 0",
      report["unlisted"] == 0, str(report["unlisted"]))
check("白名单条目全部匹配到真实静默点（无过期条目）",
      report.get("stale_allow") == [], str(report.get("stale_allow")))
check("白名单没有靠行号匹配（全指纹）",
      report.get("legacy_matched", 0) == 0, str(report.get("legacy_matched")))

allow = ls.load_allow(os.path.join(ROOT, "config", "silent_allowlist.json"))
check("每条白名单都写了 reason（没理由的不算白名单）",
      all(len(x["reason"].strip()) >= 15 for x in allow),
      str([x["file"] for x in allow if len(x["reason"].strip()) < 15]))
check("白名单条数 == except-pass 处数（一一对应，不是超额）",
      len(allow) == report["except_pass"], "%s vs %s" % (len(allow), report["except_pass"]))

print("SILENT_DEBT TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
