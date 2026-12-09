# -*- coding: utf-8 -*-
"""ParsedRequirement 契约 v1.1.0 的校验器（方案 §8）。

两层校验
--------
1. **结构**：JSON Schema（`schema/parsed_requirement.schema.json`），
   `additionalProperties:false` 贯穿到底——多一个字段就非法，防止"展示数据混进机器契约"。
2. **语义**：Schema 管不住的东西（方案 §7.5 第四层 semantic_lint）：
   - `status=confirmed` 但 `value=null` → 自相矛盾（"确认了但没有值"）
   - `tol.kind=asymmetric` 且 `up == -low` → 疑似被对称化（治 C①：`+0.6/-0` 被改写成 `±0.6`）
   - `feature.anchor.view_id` 不在 `views[].view_id` 里 → 悬空引用
   - `relations.src/dst` 指向不存在的 fid → 悬空边
   - **零件维度（v1.1.0）**：part_id 悬空 / part_id 重复 / 一个图框被两个零件占用 /
     空零件 / 同一零件内条款编号重复 / 顶层材料与零件级材料各说一套
   - **缺口④（v1.1.0）**：`view.role=geometric` 在本版本直接判红

为什么语义层必须单独写
----------------------
`up == -low` 在 JSON Schema 里完全合法（两个数，一个是另一个的相反数），
但它的**含义**可能是错的：图纸写的是 `+0.6/-0`，被某处"顺手补齐"成了 `±0.6`。
这条只能靠语义检查发现，Schema 永远抓不到。

v1.1.0 的零件维度同理：`part_id` 是字符串，Schema 只能查"是不是非空串"，
查不了"这个零件在 parts 里存不存在"、"这个图框是不是被两个零件同时认领"。
这些是"跨记录的一致性"，只能写代码。
"""

import io
import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCHEMA_PATH = os.path.join(ROOT, "schema", "parsed_requirement.schema.json")

_schema = None
_validator = None


def load_schema(path=None):
    global _schema
    if _schema is None or path is not None:
        p = path or SCHEMA_PATH
        with io.open(p, encoding="utf-8") as f:
            _schema = json.load(f)
    return _schema


def _get_validator():
    global _validator
    if _validator is None:
        import jsonschema
        _validator = jsonschema.Draft202012Validator(
            load_schema(), format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)
    return _validator


def validate_structure(doc):
    """→ [(路径, 消息)]，按路径排序（确定性，治 C⑨）。"""
    out = []
    for e in _get_validator().iter_errors(doc):
        path = "/".join(str(x) for x in e.absolute_path) or "$"
        out.append((path, e.message))
    out.sort()
    return out


def validate_semantics(doc):
    """Schema 管不住的语义矛盾。→ [(路径, 消息)]"""
    out = []

    def walk_fields(node, path):
        """递归找形如 {value,status} 的字段。"""
        if isinstance(node, dict):
            if "status" in node and "value" in node:
                if node.get("status") == "confirmed" and node.get("value") in (None, ""):
                    out.append((path, "status=confirmed 但 value 为空——"
                                      "『确认了却没有值』是自相矛盾，应改 unknown"))
            for k, v in node.items():
                walk_fields(v, "%s/%s" % (path, k))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk_fields(v, "%s/%d" % (path, i))

    walk_fields(doc, "")

    # 公差被对称化：asymmetric 却 up == -low
    for i, ft in enumerate(doc.get("features") or []):
        tol = (ft or {}).get("tolerance") or {}
        if tol.get("kind") == "asymmetric":
            up, low = tol.get("up"), tol.get("low")
            if isinstance(up, (int, float)) and isinstance(low, (int, float)):
                if abs(up + low) < 1e-9:
                    out.append(("features/%d/tolerance" % i,
                                "kind=asymmetric 但 up==-low（%s/%s）——疑似把 "
                                "+0.6/-0 对称化成了 ±0.6；非对称公差必须原样保留"
                                % (up, low)))

    # 悬空引用
    view_ids = {v.get("view_id") for v in (doc.get("views") or []) if isinstance(v, dict)}
    for i, ft in enumerate(doc.get("features") or []):
        anchor = (ft or {}).get("anchor") or {}
        vid = anchor.get("view_id")
        if vid and vid not in view_ids:
            out.append(("features/%d/anchor/view_id" % i,
                        "引用了不存在的视图 %r（views 里只有 %s）"
                        % (vid, sorted(x for x in view_ids if x))))

    fids = {f.get("fid") for f in (doc.get("features") or []) if isinstance(f, dict)}
    for i, rel in enumerate(doc.get("relations") or []):
        for side in ("src", "dst"):
            v = (rel or {}).get(side)
            if v and v not in fids:
                out.append(("relations/%d/%s" % (i, side),
                            "指向不存在的 fid %r" % v))

    out.extend(_lint_parts(doc))
    out.extend(_lint_field_status(doc))
    out.sort()
    return out


def _lint_field_status(doc):
    """field_status 与 status / 实际字段的三方自洽（Schema 管不住的部分）。

    为什么必须单独 lint
    ------------------
    `status` 和 `field_status` 是两个独立字段，JSON Schema 只能各自校验类型，
    管不住"整条说 confirmed、字段里却有 unknown"这类矛盾。

    而这类矛盾正是本项目最容易犯的错：统计走 `status`、判据走 `field_status`，
    两边各算一套（D③）。所以要么一致，要么红。

    2026-11-26 实测踩到：测试把 `status` 改成 unknown 想让覆盖度判红，
    但 `field_status` 没改，于是判据认为"字段都确认"→ 结论翻成 PASS。
    **判据不看的字段，改它等于没改。**
    """
    out = []
    for i, f in enumerate(doc.get("features") or []):
        if not isinstance(f, dict):
            continue
        fs = f.get("field_status")
        if not isinstance(fs, dict):
            out.append(("features/%d/field_status" % i, "缺字段级证据等级"))
            continue
        vals = [fs.get(k) for k in ("dia", "kind", "tol")]
        all_ok = all(v == "confirmed" for v in vals)
        st = f.get("status")
        if st == "confirmed" and not all_ok:
            out.append(("features/%d/status" % i,
                        "整条标 confirmed，但字段里还有非 confirmed：%s"
                        % dict((k, fs.get(k)) for k in ("dia", "kind", "tol")
                               if fs.get(k) != "confirmed")))
        if all_ok and st != "confirmed":
            out.append(("features/%d/status" % i,
                        "三个字段都 confirmed，整条却是 %r——要么改字段，要么改 status" % st))
        if fs.get("dia") == "confirmed":
            v = (f.get("params") or {}).get("dia")
            if not isinstance(v, (int, float)):
                out.append(("features/%d/field_status/dia" % i,
                            "标了 dia=confirmed 但 params.dia 不是数字（%r）" % (v,)))
        if fs.get("tol") == "confirmed":
            tol = f.get("tolerance") or {}
            if tol.get("status") != "confirmed":
                out.append(("features/%d/field_status/tol" % i,
                            "标了 tol=confirmed 但 tolerance.status=%r"
                            % tol.get("status")))
    return out


def _lint_parts(doc):
    """零件维度的跨记录一致性（v1.1.0）。Schema 只查得到单条记录。"""
    out = []
    parts = [p for p in (doc.get("parts") or []) if isinstance(p, dict)]
    part_ids, seen = [], set()
    for i, p in enumerate(parts):
        pid = p.get("part_id")
        if not pid:
            continue                      # 空/缺由 Schema 拦
        if pid in seen:
            out.append(("parts/%d/part_id" % i,
                        "part_id 重复 %r——同一零件的多张图请合并为一个 part，"
                        "用 frames 记录它占了哪些图框，不要产出两个同 id 的零件"
                        % (pid,)))
        seen.add(pid)
        part_ids.append(pid)

    # 一个图框只能属于一个零件
    owner = {}
    for i, p in enumerate(parts):
        for fr in (p.get("frames") or []):
            if fr in owner and owner[fr] != i:
                out.append(("parts/%d/frames" % i,
                            "图框 %s 已被 parts/%d 占用——一个图框只能属于一个零件"
                            % (fr, owner[fr])))
            else:
                owner[fr] = i

    # part_id 悬空 + 空零件
    used = {}
    for coll in ("features", "tech_reqs"):
        for i, x in enumerate(doc.get(coll) or []):
            if not isinstance(x, dict):
                continue
            pid = x.get("part_id")
            if pid and pid not in seen:
                out.append(("%s/%d/part_id" % (coll, i),
                            "指向不存在的零件 %r（parts 里只有 %s）"
                            % (pid, sorted(seen))))
            if pid:
                used[pid] = used.get(pid, 0) + 1
    for i, pid in enumerate(part_ids):
        if not used.get(pid):
            out.append(("parts/%d" % i,
                        "零件 %r 没有任何 feature 或 tech_req——空零件是解析失败，"
                        "不是合法产出；没读到的零件应进 needs_review，不进交付契约"
                        % (pid,)))

    # 条款编号唯一性键是 (零件, 图框, 编号)：同一零件的两张图各有『第 1 条』是图纸事实
    seen_idx = set()
    for i, t in enumerate(doc.get("tech_reqs") or []):
        if not isinstance(t, dict):
            continue
        key = (t.get("part_id"), t.get("frame"), t.get("idx"))
        if key in seen_idx:
            out.append(("tech_reqs/%d/idx" % i,
                        "零件 %r 的图框 %s 内条款编号 %s 重复——同一张图上不会有两个第 %s 条；"
                        "编号必须原样保留，不许为去重而重排"
                        % (key[0], key[1], key[2], key[2])))
        seen_idx.add(key)

    # 缺口④：本版本 view.role 恒 display_only
    for i, v in enumerate(doc.get("views") or []):
        if isinstance(v, dict) and v.get("role") == "geometric":
            out.append(("views/%d/role" % i,
                        "role=geometric 在本版本被禁用（方案 §8.4：待 holdout-v2 验证"
                        "投影关系后才开放）；几何一律按 fid 在 WCS 全局求解，不按视图分组"))

    # 顶层材料与零件级材料不许各说一套（治 D③ 同类：统计与明细两个口径）
    top = doc.get("material") or {}
    if top.get("status") == "confirmed" and isinstance(top.get("value"), str):
        for i, p in enumerate(parts):
            m = p.get("material") or {}
            if (m.get("status") == "confirmed" and isinstance(m.get("value"), str)
                    and m["value"] != top["value"]):
                out.append(("parts/%d/material" % i,
                            "零件材料 %r 与顶层 material %r 不一致——顶层是图样级口径，"
                            "要么改成对应值，要么把顶层降为 unknown/conflict，不许两个口径并存"
                            % (m["value"], top["value"])))
    return out


def validate(doc):
    """结构 + 语义。→ [(路径, 消息)]，空列表表示通过。"""
    return validate_structure(doc) + validate_semantics(doc)


def assert_valid(doc):
    """不通过就抛，附前 5 条错误。"""
    errs = validate(doc)
    if errs:
        raise ValueError("契约校验未通过（%d 项）：\n  - %s"
                         % (len(errs), "\n  - ".join("%s: %s" % e for e in errs[:5])))
    return True
