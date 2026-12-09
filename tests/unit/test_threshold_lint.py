# -*- coding: utf-8 -*-
"""阈值来源与生命周期检查（方案 §6.3 / 表15 R01）。

R01 原话：把 `thresholds.json` 里 `line_merge_ratio` 改成 0.75（真图量出值）
→ 阈值 lint 必须红，报"measured 过期/无 derived_from"。
没触发就说明"配置外置是摆设，A① 会复发"。

这里把 R01 换成本项目真实的键（`VIEW_GAP`，同为 measured），注入同样的错，
看 lint 叫不叫。另测四条边界：过期、裸数字 expr、假标准号、fallback=ignore。
"""

import copy
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import threshold_lint as tl  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


CONF = json.load(io.open(os.path.join(ROOT, "config", "thresholds.json"),
                         encoding="utf-8"))


def pick(r, key):
    return [v["why"] for v in r["violations"] if v["key"] == key]


# ============ 1. 真实配置合规 ============
base = tl.lint(copy.deepcopy(CONF))
check("真实配置：36 条阈值零违规", base["violations"] == [],
      str(base["violations"][:3]))
check("真实配置：每条都有 meta（不是只有 values）",
      base["n_meta"] == base["n_values"] == 36, str((base["n_meta"], base["n_values"])))
check("来源分布合理（geom/measured/assumed/project/gb 都有）",
      set(base["by_source"]) >= {"geom", "measured", "assumed", "project", "gb"},
      str(base["by_source"]))

# ============ 2. R01 反例：measured 缺出处 ============
def mut(fn):
    d = copy.deepcopy(CONF)
    fn(d)
    return tl.lint(d)


def _measured_without_on(d):
    d["meta"]["VIEW_GAP"].update({"source": "measured"})
    d["meta"]["VIEW_GAP"].pop("measured_on", None)   # 真实场景：改了来源却没写出处


_r = mut(_measured_without_on)
check("R01: 改成 measured 但无 measured_on → 红",
      any("measured_on" in w for w in pick(_r, "VIEW_GAP")), str(pick(_r, "VIEW_GAP")))

_r = mut(lambda d: d["meta"]["VIEW_GAP"].pop("derived_from"))
check("R01: 删掉 derived_from → 红（凭什么取 8.0）",
      any("derived_from" in w for w in pick(_r, "VIEW_GAP")))

_r = mut(lambda d: d["meta"]["VIEW_GAP"].pop("expires"))
check("R01: measured 缺 expires → 红",
      any("expires" in w for w in pick(_r, "VIEW_GAP")))

_r = mut(lambda d: d["meta"]["VIEW_GAP"].update({"expires": "2020-01-01"}))
check("R01: expires 已过期 → 红（用去年的尺子量今年的活）",
      any("已过期" in w for w in pick(_r, "VIEW_GAP")), str(pick(_r, "VIEW_GAP")))

# ============ 3. 其余四条边界 ============
_r = mut(lambda d: d["meta"]["REL_PAIR_TOL_H"].pop("expr"))
check("geom 缺 expr → 红", any("缺 expr" in w for w in pick(_r, "REL_PAIR_TOL_H")))

_r = mut(lambda d: d["meta"]["REL_PAIR_TOL_H"].update({"expr": "21.0"}))
check("geom 的 expr 是裸数字 → 红（不是推导链）",
      any("裸数字" in w for w in pick(_r, "REL_PAIR_TOL_H")), str(pick(_r, "REL_PAIR_TOL_H")))

_r = mut(lambda d: d["meta"]["THREAD_SWEEP_MIN"].update({"gb": "随便写的"}))
check("gb 标准号非法 → 红", any("标准号" in w for w in pick(_r, "THREAD_SWEEP_MIN")))

_r = mut(lambda d: d["meta"]["CONF_LOW"].update({"fallback": "ignore"}))
check("fallback=ignore → 红（禁止静默兜底）",
      any("fallback" in w for w in pick(_r, "CONF_LOW")))

_r = mut(lambda d: d["meta"].pop("POS_TOL"))
check("整条缺 meta → 红", any("缺 meta" in w for w in pick(_r, "POS_TOL")))

# ============ 4. 回显：assumed 必须进契约 ============
import settings  # noqa: E402
need = sorted(settings.assumed_or_measured())
check("需要回显的阈值 11 条（assumed 4 + measured 7）", len(need) == 11, str(len(need)))
check("assumed 类全部在回显名单里",
      all(k in need for k in ("CONF_LOW", "IOU_MATCH", "SYMBOL_MIN_SAMPLES",
                              "VIEW_MIN_ENTITIES")))

import feature_extract as fe  # noqa: E402
SAMPLE = os.path.join(ROOT, "external-refs", "ocr", "testdata",
                      "_codex_dwg_audit_20261014", "ascii_dxf", "CAD图纸集_T01-T05.dxf")
if os.path.exists(SAMPLE):
    doc = fe.build_contract(SAMPLE, only_confirmed=True, check_coverage=False)["doc"]
    used = doc["quality"]["thresholds_used"]
    check("契约 thresholds_used 回显了全部 assumed/measured",
          all(k in used for k in need), str(sorted(set(need) - set(used))))
    check("回显里带 source 与 expires（客户能看出哪些是拍的）",
          all(("source" in v and "expires" in v) for v in used.values()),
          str(list(used.items())[:1]))

# ============ 5. 确定性 ============
check("同一输入两次违规列表逐字相同",
      json.dumps(tl.lint(copy.deepcopy(CONF)), sort_keys=True, ensure_ascii=False)
      == json.dumps(tl.lint(copy.deepcopy(CONF)), sort_keys=True, ensure_ascii=False))

print("THRESHOLD_LINT TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
