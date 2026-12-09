# -*- coding: utf-8 -*-
"""原因码注册表加载与校验（reason-codes/1.0）。

设计纪律（见 docs/03-契约/原因码注册表_v1.md）：
- 原因是**审计凭据**，不是日志文本。禁止自由文本进 `reason_code` 字段。
- 一个对象可有多个原因码（`reasons`），但必须**有且仅有一个 primary**。
- 编号一旦分配**永不复用**；废弃用 `deprecated: true` 保留，不删行。
- 改语义必须升 minor 版本，不允许原地改含义。
"""
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY_PATH = os.path.join(ROOT, "schema", "reason_codes.json")

_CODE_RE = re.compile(r"^([ABCD])(\d{3})_([A-Z][A-Z0-9_]*)$")

_cache = None


def load(path=None):
    """加载注册表，返回 {"version": str, "by_code": {code: entry}, "by_segment": {seg: [...]}}"""
    global _cache
    p = path or REGISTRY_PATH
    if _cache is not None and path is None:
        return _cache
    with open(p, encoding="utf-8") as f:
        raw = json.load(f)
    by_code = {}
    by_segment = {}
    for seg, body in raw["segments"].items():
        by_segment[seg] = []
        for e in body["codes"]:
            item = dict(e)
            item["segment"] = seg
            item["segment_name"] = body["name"]
            by_code[e["code"]] = item
            by_segment[seg].append(item)
    out = {"version": raw["registry_version"], "frozen_at": raw.get("frozen_at"),
           "by_code": by_code, "by_segment": by_segment, "raw": raw}
    if path is None:
        _cache = out
    return out


def validate(path=None):
    """校验注册表自身一致性。返回问题列表（空 = 通过）。"""
    problems = []
    reg = load(path)
    raw = reg["raw"]

    seen = {}
    for seg, body in raw["segments"].items():
        if seg not in ("A", "B", "C", "D"):
            problems.append("段名不在 A/B/C/D: %r" % seg)
        for e in body["codes"]:
            code = e.get("code", "")
            m = _CODE_RE.match(code)
            if not m:
                problems.append("编号格式不合规: %r" % code)
                continue
            if m.group(1) != seg:
                problems.append("编号段位与所在段不符: %s 在段 %s" % (code, seg))
            if code in seen:
                problems.append("编号重复: %s（段 %s 与 %s）" % (code, seen[code], seg))
            seen[code] = seg
            for k in ("zh", "cause", "disposition"):
                if not e.get(k):
                    problems.append("%s 缺字段 %s" % (code, k))
            if not isinstance(e.get("terminal"), bool):
                problems.append("%s 缺 terminal 布尔值" % code)
            # deprecated 与 terminal 不应同时为真（废弃码不再产生新终止态）
            if e.get("deprecated") and e.get("terminal"):
                problems.append("%s 同时 deprecated 与 terminal（语义冲突）" % code)
            # 注意：terminal 与 retryable **可以共存** —— 语义是"可先重试，重试耗尽后终态"
            # （如 B001_RENDER_FAIL 瞬时失败可重试，3 次仍败才进 failed/）。
            # 两者不是互斥关系，不要当成冲突。

    # 段内编号连续性（允许缺口，但记录）
    for seg, items in reg["by_segment"].items():
        nums = sorted(int(_CODE_RE.match(i["code"]).group(2))
                      for i in items if _CODE_RE.match(i["code"]))
        if nums:
            gaps = [n for n in range(nums[0], nums[-1] + 1) if n not in nums]
            if gaps:
                problems.append("段 %s 编号有缺口 %s（可能是废弃未保留，需确认）" % (seg, gaps))
    return problems


def get(code):
    """取单个原因码定义。未知码抛 KeyError（fail-closed：不许用没登记的码）。"""
    e = load()["by_code"].get(code)
    if e is None:
        raise KeyError("未登记的原因码: %r（新增原因码必须先进 schema/reason_codes.json）" % code)
    return e


def is_terminal(code):
    return bool(get(code).get("terminal"))


def pick_primary(reasons):
    """从 reasons 列表中挑 primary：终态优先，其次按段位 A>B>C>D，再按编号。

    一个对象可能同时命中多个原因（如 A008 假文本层 + B011 图像解码失败），
    但上报只能有一个 primary，其余放 secondary —— 这是审计可聚合的前提。
    """
    if not reasons:
        raise ValueError("reasons 为空：每个失败对象必须至少有一个原因码")
    valid = [r for r in reasons if r in load()["by_code"]]
    unknown = [r for r in reasons if r not in load()["by_code"]]
    if unknown:
        raise KeyError("含未登记原因码: %s" % unknown)
    order = {"A": 0, "B": 1, "C": 2, "D": 3}
    valid.sort(key=lambda c: (0 if is_terminal(c) else 1,
                              order.get(_CODE_RE.match(c).group(1), 9),
                              int(_CODE_RE.match(c).group(2))))
    return valid[0], valid[1:]


def as_table():
    """人读表（供文档生成/CLI 打印）。"""
    reg = load()
    lines = []
    for seg in ("A", "B", "C", "D"):
        body = reg["by_segment"][seg]
        lines.append("### %s 段 · %s（%d 条）" % (seg, reg["raw"]["segments"][seg]["name"], len(body)))
        lines.append("")
        lines.append("| 编号 | 含义 | 触发原因 | 处置 | 终态 |")
        lines.append("|---|---|---|---|---|")
        for e in body:
            lines.append("| `%s` | %s | %s | %s | %s |" % (
                e["code"], e["zh"], e["cause"], e["disposition"],
                "是" if e["terminal"] else ("可重试" if e.get("retryable") else "否")))
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    probs = validate()
    if probs:
        print("校验失败 %d 项：" % len(probs))
        for p in probs:
            print("  -", p)
        sys.exit(1)
    reg = load()
    n = sum(len(v) for v in reg["by_segment"].values())
    print("OK  %s  共 %d 条（A=%d B=%d C=%d D=%d）" % (
        reg["version"], n,
        len(reg["by_segment"]["A"]), len(reg["by_segment"]["B"]),
        len(reg["by_segment"]["C"]), len(reg["by_segment"]["D"])))
    if "--table" in sys.argv:
        print()
        print(as_table())
