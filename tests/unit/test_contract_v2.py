# -*- coding: utf-8 -*-
"""ParsedRequirement 契约校验测试（方案 §8）。

重点仍是"拦截侧"：缺字段、多字段、悬空引用、公差被对称化——
每一条都必须是**报错**，而不是"宽容通过"。

v1.1.0 起样例必须带零件维度（parts / part_id / deferred），
零件自身的跨记录一致性另见 test_contract_parts.py。
"""

import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
import contract_v2 as cv  # noqa: E402

n_ok = n_all = 0


def check(name, cond, info=""):
    global n_ok, n_all
    n_all += 1
    if cond:
        n_ok += 1
        print("  ✅ %s" % name)
    else:
        print("  ❌ %s  %s" % (name, info))


def prov(ref="dxf:2F3"):
    return [{"channel": "dxf", "ref": ref, "activity": "normalize",
             "agent": "parser-0.9+9f92d020"}]


def fs(value, status="confirmed"):
    return {"value": value, "status": status, "provenance": prov()}


def make_valid():
    return {
        "schema_version": "1.1.0",
        "doc_id": "a1b2c3d4e5f60718-p1",
        "unit": "mm",
        "frame_policy": "WCS",
        "parts": [{
            "part_id": "T01",
            "drawing_no": fs("T01"),
            "name": fs("矩形花键套"),
            "frames": [1],
            "bbox": [0, 0, 420, 297],
            "material": fs("AL6063"),
        }],
        "deferred": ["projection_inference", "shape_semantics"],
        "features": [{
            "fid": "F001",
            "part_id": "T01",
            "kind": "hole",
            # 2026-11-26：字段级证据等级（schema 必填）。三个叶子分别记可信度，
            # 不再用整条 status 一票决定（数值来自 measurement，类型要几何佐证）。
            "field_status": {"dia": "confirmed", "kind": "confirmed", "tol": "confirmed"},
            "params": {"dia": 20.0, "depth": 30.0, "through": True},
            "tolerance": {"kind": "letter", "code": "H7", "up": None, "low": None,
                          "status": "confirmed", "provenance": prov()},
            "fit": {"value": "H7", "status": "confirmed", "provenance": prov()},
            "anchor": {"view_id": "V1", "page": 1, "bbox": [10, 20, 30, 40]},
            "status": "confirmed",
            "provenance": prov(),
        }],
        "material": {"value": "AL6063", "status": "confirmed", "provenance": prov()},
        "tech_reqs": [],
        "views": [{"view_id": "V1", "type": "front", "page": 1,
                   "bbox": [0, 0, 420, 297], "role": "display_only"}],
        "provenance_meta": {"parser_version": "0.9.0", "cfg_hash": "9f92d0208cbc483c",
                            "ts": "2026-11-26T20:00:00+08:00"},
        "quality": {"blocked": False, "cgr": 0.995,
                    "channels": ["dxf"],
                    "decode": {"parser_version": "0.9.0", "cfg_hash": "9f92d0208cbc483c",
                               "ts": "2026-11-26T20:00:00+08:00"}},
    }


# ============ 1. 合法样例 ============
ok = make_valid()
errs = cv.validate(ok)
check("合法契约: 零错误", errs == [], str(errs[:3]))
check("合法契约: assert_valid 不抛", cv.assert_valid(ok) is True)


def mutated(fn):
    d = make_valid()
    fn(d)
    return cv.validate(d)


# ============ 2. 结构拦截 ============
def drop_features(d):
    del d["features"]


check("结构: 缺 features → 报错", mutated(drop_features))

check("结构: 多一个字段（展示数据混进契约）→ 报错",
      any("Additional properties" in m or "additional" in m.lower()
          for _, m in mutated(lambda d: d.update({"display": {"x": 1}}))))

check("结构: feature 缺 provenance → 报错",
      bool(mutated(lambda d: d["features"][0].pop("provenance"))))

check("结构: fid 不符合 ^F[0-9]{3}$ → 报错",
      bool(mutated(lambda d: d["features"][0].update({"fid": "H1"}))))

check("结构: unit 非 mm → 报错",
      bool(mutated(lambda d: d.update({"unit": "inch"}))))

check("结构: quality.blocked=true → 报错（契约层即拦截交付）",
      bool(mutated(lambda d: d["quality"].update({"blocked": True}))))

check("结构: cgr 低于 0.99 → 报错（方案硬要求）",
      bool(mutated(lambda d: d["quality"].update({"cgr": 0.5}))))

check("结构: views 为空数组 → 报错（minItems=1）",
      bool(mutated(lambda d: d.update({"views": []}))))

check("结构: provenance.channel 不在枚举 → 报错",
      bool(mutated(lambda d: d["features"][0]["provenance"][0].update(
          {"channel": "screenshot"}))))

check("结构: provenance 多字段 → 报错（additionalProperties=false）",
      bool(mutated(lambda d: d["features"][0]["provenance"][0].update({"note": "x"}))))

# ============ 3. 语义拦截 ============
def asym_symmetrized(d):
    d["features"][0]["tolerance"] = {"kind": "asymmetric", "up": 0.6, "low": -0.6,
                                     "status": "confirmed", "provenance": prov()}


_m = mutated(asym_symmetrized)
check("语义: asymmetric 但 up==-low（疑似把 +0.6/-0 改写成 ±0.6）→ 报错",
      any("对称化" in msg for _, msg in _m), str(_m[:2]))

check("语义: 合法非对称（+0.6/-0.0）不报",
      not any("对称化" in msg for _, msg in mutated(
          lambda d: d["features"][0].update(
              {"tolerance": {"kind": "asymmetric", "up": 0.6, "low": 0.0,
                             "status": "confirmed", "provenance": prov()}}))))


def confirmed_null(d):
    d["material"] = {"value": None, "status": "confirmed", "provenance": prov()}


check("语义: status=confirmed 但 value=null → 报错",
      any("自相矛盾" in msg for _, msg in mutated(confirmed_null)))

check("语义: status=unknown 且 value=null → 允许（未知是一等公民）",
      not mutated(lambda d: d.update(
          {"material": {"value": None, "status": "unknown", "provenance": prov()}})))

check("语义: anchor.view_id 悬空 → 报错",
      any("不存在的视图" in msg for _, msg in mutated(
          lambda d: d["features"][0]["anchor"].update({"view_id": "V9"}))))

check("语义: relations 指向不存在的 fid → 报错",
      any("不存在的 fid" in msg for _, msg in mutated(
          lambda d: d.update({"relations": [{"type": "dimension_of", "src": "F001",
                                             "dst": "F999", "status": "confirmed",
                                             "provenance": prov()}]}))))

# ============ 4. 确定性 ============
check("确定性: 同一输入两次错误列表逐字相同",
      cv.validate(make_valid()) == cv.validate(make_valid()))
_d = make_valid()
_d["unit"] = "inch"
_d["features"][0]["fid"] = "X"
check("确定性: 多错误时按路径排序", cv.validate(_d) == sorted(cv.validate(_d)))


# ============ 5. params 子 Schema（kind 决定形状） ============
def _hole(params):
    d = make_valid()
    d["features"][0]["kind"] = "hole"
    d["features"][0]["params"] = params
    return cv.validate(d)


check("params: hole 有 dia → 通过", _hole({"dia": 20.0}) == [])
check("params: hole 缺 dia → 报错", bool(_hole({"depth": 10})))
check("params: hole dia<=0 → 报错", bool(_hole({"dia": 0})))
check("params: hole 有未知字段 → 报错（additionalProperties=false）",
      bool(_hole({"dia": 20.0, "note": "x"})))
check("params: hole 的 depth 可为 null（未标注≠0）",
      _hole({"dia": 20.0, "depth": None, "through": None}) == [])


def _thread(params):
    d = make_valid()
    f = d["features"][0]
    f["kind"] = "thread"
    f["params"] = params
    # thread 的 params 是 spec（M20×1.5），没有 dia 叶子——
    # 所以 field_status.dia 不能还是 confirmed（新 lint 会抓这个矛盾，抓得对）
    f["field_status"]["dia"] = "unknown"
    f["status"] = "unknown"
    return cv.validate(d)


check("params: thread spec=M20×1.5 → 通过", _thread({"spec": "M20×1.5"}) == [])
check("params: thread 缺 spec → 报错", bool(_thread({})))
check("params: thread spec 乱写（HELLO）→ 报错", bool(_thread({"spec": "HELLO"})))

# kind=hole 但 params 是 thread 形状 → 应报错
_d = make_valid()
_d["features"][0]["kind"] = "hole"
_d["features"][0]["params"] = {"spec": "M20"}
check("params: kind 与 params 形状不匹配 → 报错", bool(cv.validate(_d)))

# ============ 6. GBNF 资产 ============
import subprocess  # noqa: E402
_root = os.path.join(os.path.dirname(__file__), "..", "..")
_r = subprocess.run([sys.executable, os.path.join(_root, "scripts", "lint_gbnf.py")],
                    capture_output=True, text=True, encoding="utf-8")
check("GBNF: 文法文件存在且静态检查通过", _r.returncode == 0, _r.stdout[-160:])

print("CONTRACT_V2 TEST %d/%d" % (n_ok, n_all))
sys.exit(0 if n_ok == n_all else 1)
