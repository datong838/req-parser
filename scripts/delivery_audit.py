# -*- coding: utf-8 -*-
"""delivery_audit.py — 交付对账：拿"车间接受的结果图"当验收基准，反查解析覆盖。

## 为什么要这个脚本

前面的验收一直用 `text_recall`（拿 PDF 文本层 token 当真值）。这个口径有两个坑：

1. **它不是交付物**：文本层里有大量"图纸上有、交付不需要"的东西
   （客户公司印章、发行章、通用技术要求、焊接符号内的数字）。
   把这些算进召回，等于要求解析去"读全图纸"，而车间要的是另一套东西。
2. **它没有取舍标准**：不知道该解析哪些、可以忽略哪些。

`结果内部图纸/` 里的 DWG 是**车间实际生产用的图**，且是矢量（可 100% 解析）：
它就是"需求被正确理解之后应该长这样"的答案。所以用它反查：

  - 交付图里有、解析里没有 → **真缺口**（要修解析）
  - 交付图里有、但值不同 → **表达差异**（名义值 vs 几何实测值，通常是公差内的同一特征）
  - 交付图里没有、解析里有 → **多解析**（不算错，但要知道为什么）

## 输出

每个需求：尺寸覆盖率、文字覆盖率、未命中清单（尺寸带原值，便于人判）。
不加权、不折算成"分数"——覆盖率就是覆盖率，缺哪条要能一眼看到。

用法：
  python scripts/delivery_audit.py --src "D:/.../结果内部图纸" \
      --parse "D:/.../需求客户图纸" --out out/delivery_audit.json
"""
import argparse
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

DXF_CACHE = os.path.join(ROOT, "tmp", "_res_dxf")

# MTEXT 格式码：{\fNSimSun|b0|i0|c134|p49;文字} → 文字
_RE_MTEXT_FMT = re.compile(r"\\[A-Za-z][^;]*;")
_RE_MTEXT_CTRL = re.compile(r"\\[PpNn~]|[\{\}]")


# DXF 控制码：%%P=±、%%D=°、%%C=∅（不还原就永远对不上解析里的 ±0.5）
_DXF_CTRL = {"%%P": "±", "%%p": "±", "%%D": "°", "%%d": "°",
             "%%C": "∅", "%%c": "∅", "%%%": "%"}


def clean_mtext(s):
    s = s or ""
    s = _RE_MTEXT_FMT.sub("", s)
    s = _RE_MTEXT_CTRL.sub(" ", s)
    for k, v in _DXF_CTRL.items():
        s = s.replace(k, v)
    return re.sub(r"\s+", " ", s).strip()


# 交付图**模板自带**的文字：图框标题、视图标注、标题栏字段、公差表表头。
# 这些不是"从需求解析来的"，拿它们算覆盖率会永远偏低（L97 42 条里有 29 条属于这类）。
_DELIVERY_TEMPLATE = (
    "内部机加工图", "Projection", "Third Angle", "RANGE", "STANDARD TOLERANCE",
    "UNLESS OTHER SPECIFIED", "TOLERANCE(mm)", "名称:", "标 记", "设 计",
    "校 对", "批 准", "审 核", "数 量", "重 量", "比 例", "共 张", "第 张",
    "材 质", "材质：", "零件号", "日 期", "签 名", "更改文件号", "处 数",
    "旭德铝制品", "有限公司", "侧窗", "外管",
)


def is_template_text(s):
    return any(k in s for k in _DELIVERY_TEMPLATE)


def _norm(s):
    """写法归一：～/－/— → ~，全角数字/字母转半角，去空白。"""
    s = s or ""
    for a, b in (("～", "~"), ("－", "-"), ("—", "-"), ("–", "-"), ("　", "")):
        s = s.replace(a, b)
    s = "".join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E else c for c in s)
    return re.sub(r"\s+", "", s)


def _num_forms(v):
    """一个数值在图纸上可能的写法（几何值 50.947 → 名义值 51）。"""
    forms = set()
    for p in (0, 1, 2, 3):
        s = ("%%.%df" % p) % v
        if p == 0:
            s = "%d" % round(v)
        forms.add(s)
        forms.add(s.rstrip("0").rstrip("."))
    return {f for f in forms if f}


def extract_delivery(dxf_path):
    """从结果图提取"交付信息清单"：尺寸 + 文字 + 图层。"""
    import ezdxf
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    dims, texts, layers = [], [], {}
    for e in msp:
        t = e.dxftype()
        lay = e.dxf.get("layer", "0")
        layers[lay] = layers.get(lay, 0) + 1
        if t == "DIMENSION":
            try:
                m = float(e.get_measurement())
            except Exception:
                continue
            ov = (e.dxf.get("text", "") or "").strip()
            disp = ov.replace("<>", "%.2f" % m) if ov else "%.2f" % m
            dims.append({"measure": round(m, 3), "display": disp,
                         "override": ov, "layer": lay})
        elif t == "TEXT":
            s = (e.dxf.text or "").strip()
            for _k, _v in _DXF_CTRL.items():
                s = s.replace(_k, _v)
            if s:
                texts.append({"text": s, "layer": lay, "h": round(e.dxf.height, 2)})
        elif t == "MTEXT":
            s = clean_mtext(e.text)
            if s:
                texts.append({"text": s, "layer": lay,
                              "h": round(e.dxf.char_height, 2)})
    return {"dims": dims, "texts": texts, "layers": layers}


def load_contract_tokens(parse_dir):
    """把解析产物里所有 token 拼成检索用的大字符串 + 集合。"""
    toks = []
    for dirpath, _dirs, files in os.walk(parse_dir):
        for fn in files:
            if fn != "contract.json":
                continue
            try:
                d = json.load(io.open(os.path.join(dirpath, fn), encoding="utf-8"))
            except Exception:
                continue
            for it in d.get("items") or []:
                tk = (it.get("token") or "").strip()
                if tk:
                    toks.append({"token": tk,
                                 "nominal": (it.get("dimension") or {}).get("nominal"),
                                 "status": it.get("status"),
                                 "page": it.get("page")})
    return toks


_IND_NUM = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])")


def contract_numbers(ctoks):
    """契约里的**尺寸数值**（一对一消费用）。

    三个必须的过滤（2026-12-08 实测，不加就会虚高）：
    1. 只取尺寸域 token —— `Name: 外管(L) AL6063-T6` 里的 `6` 是材料牌号，
       曾把交付真值 `5.985/6.000` 全"命中"掉；
    2. 取**独立数字**（前后不紧邻数字/小数点）—— 原来用子串匹配，
       `5.000` 会匹配到 `5±0.15` 里的 5、`31.024` 会匹配到 `3102` 里；
    3. 调用方**一对一消费**（见下），否则一条 `6-5±0.15` 能同时"命中"
       5.000 / 5.001 / 5.002 三个不同特征。
    """
    import crosscheck
    out = []
    for t in ctoks:
        s = (t.get("token") or "").strip()
        if not s:
            continue
        if crosscheck.domain_of(s) != "dimension" and not any(c in s for c in "φΦØø∅±"):
            continue
        for m in _IND_NUM.finditer(s):
            try:
                out.append(float(m.group(1)))
            except ValueError:
                pass
    return out


def audit_one(delivery, ctoks):
    blob = " | ".join(t["token"] for t in ctoks)
    blob_cf = blob.casefold()
    _cnum = sorted(contract_numbers(ctoks))
    # 契约里 nominal 是**字符串**（"8.7"），不是 float——按 isinstance(float) 判会全部漏掉，
    # 表现为"名义命中永远 0"（2026-12-08 实测踩过）。
    def _f(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    nom_set = {round(_f(t["nominal"]), 3) for t in ctoks if _f(t.get("nominal")) is not None}

    dim_hit, dim_near, dim_miss = [], [], []
    seen = set()
    pool = list(_cnum)                      # 一对一消费池
    for d in delivery["dims"]:
        m = d["measure"]
        if m in seen:
            continue
        seen.add(m)
        tol = max(0.05, 0.004 * abs(m))
        cand = [n for n in pool if abs(n - m) <= tol]
        if cand:
            best = min(cand, key=lambda n: abs(n - m))
            pool.remove(best)               # 消费掉，防止一条读数命中多个真值
            dim_hit.append(dict(d, matched=best))
        elif any(abs(n - m) <= 0.05 for n in nom_set):
            dim_near.append(d)
        else:
            dim_miss.append(d)

    txt_hit, txt_miss, txt_tpl = [], [], []
    seen_t = set()
    for t in delivery["texts"]:
        s = t["text"]
        if s in seen_t or len(s) < 2:
            continue                        # 单字符（视图标记 1/g）不参与文字对账
        seen_t.add(s)
        if is_template_text(s):
            txt_tpl.append(t)               # 图框模板自带，不计入分母
            continue
        core = _norm(s).casefold()
        if core and (core in _norm(blob_cf)):
            txt_hit.append(t)
        else:
            # 允许"交付文字被解析切成多段"：取前 4 字做包含判定
            if len(core) >= 4 and core[:4] in _norm(blob_cf):
                txt_hit.append(dict(t, partial=True))
            else:
                txt_miss.append(t)

    n_dim = len(dim_hit) + len(dim_near) + len(dim_miss)
    n_txt = len(txt_hit) + len(txt_miss)
    n_tpl = len(txt_tpl)
    return {
        "dims": {"total": n_dim, "hit": len(dim_hit), "near": len(dim_near),
                 "miss": len(dim_miss),
                 "hit_list": [d["display"] for d in dim_hit],
                 "near_list": [d["display"] for d in dim_near],
                 "miss_list": [d["display"] for d in dim_miss]},
        "texts": {"total": n_txt, "hit": len(txt_hit), "miss": len(txt_miss),
                  "template_excluded": n_tpl,
                  "miss_list": [t["text"][:40] for t in txt_miss]},
        "coverage": {
            "dims_strict": round(len(dim_hit) / n_dim, 4) if n_dim else None,
            "dims_with_nominal": round((len(dim_hit) + len(dim_near)) / n_dim, 4) if n_dim else None,
            "texts": round(len(txt_hit) / n_txt, 4) if n_txt else None,
        },
    }


def _match_req_dir(req, cands):
    """结果图目录名 → 需求目录名。

    两边的目录名**不是同一套拼写**：结果图里是 `4 Blamc`，需求里是 `4 Blanc`
    （实测，直接按名字相等匹配会把整个需求跳过，表现为"缺少 解析/ 目录"）。
    所以先按编号对齐，再在编号相同的候选里取名字最相似的那个。
    """
    import difflib
    num = (req.split() or [""])[0]
    same = [c for c in cands if (c.split() or [""])[0] == num]
    pool = same or list(cands)
    best, score = None, -1.0
    for c in pool:
        sc = difflib.SequenceMatcher(None, req.lower(), c.lower()).ratio()
        if sc > score:
            best, score = c, sc
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="结果内部图纸目录（每需求一个子目录）")
    ap.add_argument("--parse", required=True, help="需求客户图纸目录（下有各需求的 解析/）")
    ap.add_argument("--dxf", default=DXF_CACHE, help="DWG 转出的 DXF 缓存目录")
    ap.add_argument("--out", default=os.path.join(ROOT, "out", "delivery_audit.json"))
    args = ap.parse_args()

    report = {}
    for req in sorted(os.listdir(args.src)):
        rdir = os.path.join(args.src, req)
        if not os.path.isdir(rdir):
            continue
        # 找该需求对应的 DXF（只看"内部加工图"，铝挤图是截面图，另一套对账）
        dxfs = []
        for fn in os.listdir(args.dxf):
            if fn.startswith(req.replace(" ", "_") + "__") and "内部加工" in fn:
                dxfs.append(os.path.join(args.dxf, fn))
        if not dxfs:
            report[req] = {"skip": "缺少 DXF（先跑 dwg2dxf）"}
            print("%-12s 跳过：缺少 DXF" % req)
            continue
        delivery = {"dims": [], "texts": [], "layers": {}}
        for p in dxfs:
            d = extract_delivery(p)
            delivery["dims"] += d["dims"]
            delivery["texts"] += d["texts"]
            for k, v in d["layers"].items():
                delivery["layers"][k] = delivery["layers"].get(k, 0) + v
        # 找解析目录：取该需求的 解析/ 下所有 contract.json
        _pname = _match_req_dir(req, [d for d in os.listdir(args.parse)
                                      if os.path.isdir(os.path.join(args.parse, d))]
                                ) or req
        pdir = os.path.join(args.parse, _pname, "解析")
        if _pname != req:
            print("%-12s ↳ 对齐到需求目录 %r" % (req, _pname))
        if not os.path.isdir(pdir):
            report[req] = {"skip": "缺少 解析/ 目录"}
            print("%-12s 跳过：缺少 解析/ 目录" % req)
            continue
        ctoks = load_contract_tokens(pdir)
        if not ctoks:
            report[req] = {"skip": "解析目录为空（该需求尚未跑过解析）",
                           "n_dxf": len(dxfs)}
            print("%-12s 跳过：解析目录为空（尚未跑解析）" % req)
            continue
        a = audit_one(delivery, ctoks)
        a["n_dxf"] = len(dxfs)
        a["layers"] = delivery["layers"]
        report[req] = a
        dv = a["dims"]
        tv = a["texts"]
        print("%-12s 尺寸 %3d（严格 %3d / 名义 %3d / 缺 %3d）  文字 %3d（缺 %3d，图框模板已排除 %3d）"
              % (req, dv["total"], dv["hit"], dv["near"], dv["miss"],
                 tv["total"], tv["miss"], tv.get("template_excluded", 0)), flush=True)
        if dv["miss_list"]:
            print("    尺寸缺: %s" % dv["miss_list"][:12])
        if tv["miss_list"]:
            print("    文字缺: %s" % tv["miss_list"][:6])

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with io.open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print("\n写入 %s" % args.out)


if __name__ == "__main__":
    main()
