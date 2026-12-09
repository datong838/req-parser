# -*- coding: utf-8 -*-
"""field_projection.py — 从 items 投影出图纸的**标准字段**（图号/版本/材料/比例/日期/页次…）。

为什么要单独一层（2026-12-03 实测）
------------------------------------
契约里现在只有"读到了哪些 token"，没有"这张图的图号是什么"。人要看图号得在
300 多条 items 里找一个长得像 `DP26111A00262-0101A` 的串。真实标题栏里现成有：

  kv   Item Code:DP26111A00262-0101A   Material:AL6063-T5   Date:2026.09.10
  scale Scale: 1:4 / SCALE 2:1          other Sheet 4 of 4
  drawing_no 13201-0176-A

本模块把这些**只做映射，不做推断**：键名靠别名表命中、值原样带出、每条留 evidence。
三个纪律：
  1. **不猜**：命中不到就是 `missing`，不拿语料猜"这大概是什么"；
  2. **冲突不选边**：同一字段读到两个不同值 → `conflict` + 全部 candidates，
     静默取一个会让"图号读错"这种错在下游无声发生；
  3. **文件名只作 inferred**：文件名里的图号/版本是弱证据，单独标 `inferred`，
     与"图上读到的"（`confirmed`）永不混为一谈。

值域与字段名对齐 `docs/03-契约/共享语义/字段映射表_v0.2.md` 里的本仓侧叫法。
"""
import os
import re

# 字段 → 键名别名（小写；中英文都收）。顺序 = 提示优先级，不影响判定。
KEY_ALIASES = {
    "item_code": ("item code", "drawing no", "dwg no", "part no", "part number",
                  "图号", "图样代号", "料号", "零件号", "图号/料号"),
    "doc_no": ("文件编号", "file no", "document no", "doc no"),
    "material": ("material", "材质", "材料", "материал"),
    "scale": ("scale", "比例"),
    "date": ("date", "日期"),
    "name": ("name", "名称", "品名", "产品名称", "零件名称"),
    # 图纸版次（A/B/C）与**文件版本**（1.1）是两件事，混在一个字段里天天报冲突
    "revision": ("revision", "rev", "版次", "图次"),
    "doc_revision": ("版本", "文件版本"),
    "sheet": ("sheet", "页次", "页码"),
    "drawn_by": ("drawn by", "制图", "绘图", "制图人"),
    "designed_by": ("designed by", "设计", "设计人"),
    "approved_by": ("approved", "approve", "审核", "批准", "审定"),
}

_KEY_LINE = re.compile(r"^\s*([A-Za-z][A-Za-z /&\.]{0,22}|[\u4e00-\u9fff]{2,8})\s*[:：]\s*(.+?)\s*$")
_SHEET = re.compile(r"^\s*Sheet\s*(\d+)\s*of\s*(\d+)\s*$", re.I)
_SCALE = re.compile(r"^\s*(?:SCALE\s*[:：]?\s*)?(\d+\s*[:：]\s*\d+)\s*$", re.I)
_DATE = re.compile(r"^\s*(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})\s*$")


def _norm_scale(v):
    m = _SCALE.match(v or "")
    if not m:
        return None
    return re.sub(r"\s+", "", m.group(1)).replace("：", ":")


def _norm_date(v):
    m = _DATE.match(v or "")
    if not m:
        return None
    return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))


def filename_hint(path):
    """文件名 → (图号, 版本)。**只作推断证据**，返回 None 表示文件名里没有。"""
    if not path:
        return None, None
    stem = os.path.splitext(os.path.basename(path))[0]
    # 工程图文件名惯例：`<图号> <版本> <名称>`，分隔符可能是空格/NBSP/下划线
    head = re.split(r"[\s\u00a0_]+", stem.strip())[0]
    # 很多件名是"图号+中文名"连写（DP36111A00935-0101A外管组-L-2），没有分隔符；
    # 取前导 ASCII 段即可，不要把中文当图号的一部分。
    m0 = re.match(r"^([A-Za-z0-9][A-Za-z0-9\-–]*)", head)
    head = m0.group(1) if m0 else head
    head = re.sub(r"[A-Z]版$", "", head) or head
    no = head if re.match(r"^[A-Za-z]{0,3}\d{5,}[A-Za-z]?\d*([-–][A-Za-z0-9]+)*$", head) else None
    rev = None
    m = re.search(r"[-–]([A-Z])$", head or "")
    if m:
        rev = m.group(1)
    return no, rev


_CODE_OK = re.compile(r"^[A-Za-z]{0,4}\s?\d{4,}")

# 值形态闸：表格"标签+相邻格"配对容易配错（网格错位时右边那格是别的字段），
# 所以每个字段给一个**可接受值形态**，形态不符就不收（宁缺勿错）。
_VALUE_OK = {
    "item_code": re.compile(r"^[A-Za-z0-9\-–]{8,}$"),
    "doc_no": re.compile(r"^[A-Za-z]{1,4}[-–][A-Za-z0-9]{2,}([-–][A-Za-z0-9]+)*$"),
    "sheet": re.compile(r"^\d+\s*(/|of|页)\s*\d+$", re.I),
    "revision": re.compile(r"^[A-Za-z0-9]{1,4}(\.\d{1,2})?$"),
    "material": re.compile(r"^[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff \-\.\+\*]{1,40}$"),
    "name": re.compile(r"^[^:：]{2,60}$"),
    # 人名：中文 2~6 字，或单个英文词（不允许空格——实测 `Dimensions mm inch` 会被误收）
    "drawn_by": re.compile(r"^([\u4e00-\u9fff]{2,6}|[A-Za-z]{2,20})$"),
    "designed_by": re.compile(r"^([\u4e00-\u9fff]{2,6}|[A-Za-z]{2,20})$"),
    "approved_by": re.compile(r"^([\u4e00-\u9fff]{2,6}|[A-Za-z]{2,20})$"),
}
# 明显是"另一个字段标签"的值，不能当值用
_LABEL_WORDS = ("sheet", "dimensions", "scale", "date", "page", "sign", "revisions",
                "range", "standard", "材料", "比例", "日期", "页次")


def _norm_code(v):
    """图号/料号归一：去空白、去全角；形态不像图号就返回 None（不硬塞）。

    实测反例：某契约里 `Item Code:DP36111A00935-01 Scale:1:4` 被 OCR 拼成一行，
    直接取值会把比例当图号的一部分（`DP36111A00935-01 Scale:1:4`）。
    """
    t = re.sub(r"\s+", "", (v or "").replace("\\", ""))
    if len(t) < 8 or not _CODE_OK.match(t):
        return None
    if re.search(r"[:：]", t):        # 还带键名/比例的，说明没切干净
        return None
    return t


def _add(out, field, value, status, source, evidence=None):
    """同字段多来源：一致 → 合并证据；不一致 → conflict（保留全部候选）。"""
    cur = out.get(field)
    if cur is None:
        out[field] = {"value": value, "status": status, "source": source,
                      "evidence": list(evidence or []), "candidates": [value]}
        return
    if value in cur["candidates"]:
        cur["evidence"] += [e for e in (evidence or []) if e not in cur["evidence"]]
        # 只有 inferred（文件名）允许被图上读数升级；**已 conflict 的绝不能被"重复出现"
        # 降级成 confirmed**——那等于用第三条相同票把真冲突抹掉（2026-12-03 实测踩过）。
        if status == "confirmed" and cur["status"] == "inferred":
            cur["status"] = "confirmed"
            cur["value"] = value
            cur["source"] = cur["source"] + "+" + source
        return
    cur["candidates"].append(value)
    if status == "confirmed":
        cur["status"] = "conflict"
        cur["evidence"] += [e for e in (evidence or []) if e not in cur["evidence"]]


def _plausible(field, value):
    """值形态是否像这个字段（见 _VALUE_OK / _LABEL_WORDS 注释）。"""
    v = (value or "").strip()
    if not v or len(v) > 80 or ":" in v or "：" in v:
        return False
    if v.lower() in _LABEL_WORDS:
        return False
    ok = _VALUE_OK.get(field)
    return bool(ok.match(v)) if ok else True


def project(items, path=None, tables=None):
    """items → 标准字段。返回 {fields, missing, conflicts, source_counts}。"""
    out = {}
    for it in items:
        tok = (it.get("token") or "").strip()
        dom = it.get("domain")
        iid = it.get("id")
        if not tok:
            continue

        if dom == "drawing_no":
            v = _norm_code(tok)
            if v:
                _add(out, "item_code", v, "confirmed", "domain", [iid])
            continue
        if dom == "date":
            v = _norm_date(tok)
            if v:
                # 图纸上常有两个日期：标题栏 `Date:`（出图）与发行章日期。它们不是冲突，
                # 是不同字段——一律标 confirmed 会互相打成 conflict（实测 6/10 件都这样）。
                out.setdefault("date_others", {"value": None, "status": "confirmed",
                                               "source": "domain", "evidence": [],
                                               "candidates": []})
                d = out["date_others"]
                if v not in d["candidates"]:
                    d["candidates"].append(v)
                d["evidence"].append(iid)
            continue
        if dom == "scale":
            v = _norm_scale(tok)
            if v:
                # 带标签（`Scale:1:4` / `比例 1:2`）= 图幅比例，是主字段；
                # 裸 `2:1`（视图上方标注）= 视图比例，单独收，不参与主字段判定。
                if re.match(r"^\s*(SCALE|比例)\s*[:：]", tok, re.I):
                    _add(out, "scale", v, "confirmed", "domain", [iid])
                else:
                    out.setdefault("view_scales", {"value": None, "status": "confirmed",
                                                   "source": "domain", "evidence": [],
                                                   "candidates": []})
                    d = out["view_scales"]
                    if v not in d["candidates"]:
                        d["candidates"].append(v)
                    d["evidence"].append(iid)
            continue

        m = _SHEET.match(tok)
        if m:
            _add(out, "sheet", "%s/%s" % (m.group(1), m.group(2)), "confirmed", "pattern", [iid])
            continue

        m = _KEY_LINE.match(tok)
        if not m:
            continue
        _hit(out, m.group(1), m.group(2), iid, "kv")

    # 表格单元格：标题栏是"表"，键和值常分在相邻两格（`版本` | `1.1`），
    # 只扫 items 会漏（实测 Blanc 页1 的比例/日期/文件编号都在网格里）。
    for ti, tb in enumerate(tables or []):
        for ri, row in enumerate(tb.get("rows") or []):
            cells = [(c or "").strip() for c in row]
            for ci, c in enumerate(cells):
                if not c:
                    continue
                ev = "tbl:%s:r%d" % (tb.get("zone") or ti, ri)
                m = _KEY_LINE.match(c)
                if m:
                    _hit(out, m.group(1), m.group(2), ev, "table")
                    continue
                if ci + 1 < len(cells) and cells[ci + 1]:
                    _hit(out, c, cells[ci + 1], ev, "table")

    # 文件名弱证据：只补**缺的**字段，且状态只能是 inferred
    no, rev = filename_hint(path)
    if no and "item_code" not in out:
        _add(out, "item_code", no, "inferred", "filename")
    if rev and "revision" not in out:
        _add(out, "revision", rev, "inferred", "filename")

    for k in ("date_others", "view_scales"):
        if k in out and out[k]["value"] is None and out[k]["candidates"]:
            out[k]["value"] = out[k]["candidates"][0]

    missing = [f for f in KEY_ALIASES if f not in out]
    conflicts = [f for f, v in out.items()
                 if v["status"] == "conflict" and f in KEY_ALIASES]
    counts = {}
    for v in out.values():
        counts[v["status"]] = counts.get(v["status"], 0) + 1
    return {"fields": out, "missing": missing, "conflicts": conflicts,
            "source_counts": counts}


def _hit(out, key_raw, val_raw, ev, source):
    """一条"键:值"（或相邻两格）落到字段上。别名命中即收，不做语义推断。"""
    key, val = (key_raw or "").strip().lower().rstrip(":："), (val_raw or "").strip()
    if not key or not val:
        return
    for field, aliases in KEY_ALIASES.items():
        # 中文键常带前后缀（`图6版次` / `产品名称`）→ 允许后缀命中；英文只认整词，
        # 否则 "Date" 会把 "Update" 之类也吸进来。
        cjk_hit = any(a for a in aliases
                      if any("\u4e00" <= ch <= "\u9fff" for ch in a) and key.endswith(a))
        if cjk_hit or key in aliases or any(key == a or key.startswith(a + " ") for a in aliases):
            v = val
            if field == "item_code":
                v = _norm_code(val)
                if not v:
                    return
            elif field == "scale":
                # 归一失败 = 形态不是比例（`1:4/1:2` 这种拼接），不能拿原串凑数
                v = _norm_scale(val)
                if not v:
                    return
            elif field == "date":
                v = _norm_date(val)
                if not v:
                    return
            elif field == "material":
                # 牌号里的空格是排版产物（`AL 6063-T5`），去掉字母与数字间的空白
                v = re.sub(r"(?<=[A-Za-z])\s+(?=\d)", "", val)
            if not _plausible(field, v):
                return
            _add(out, field, v, "confirmed", source, [ev])
            return
