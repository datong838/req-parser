# -*- coding: utf-8 -*-
"""zoom_verify.py — 高倍局部重读裁决（M7 的可执行仲裁器）。

为什么有效（实测依据，2026-11-25）：
  全页 3509px 输入时，模型内部会降采样 → 小字丢符号、读错数字。
  把争议区域裁出来放大 3~5 倍单读，**同一模型就能读对**：
    '4.2'（全页读错） → 放大后正确读出 '6.2±0.1'
    '0.4'（L1 丢 ∅）  → 放大后正确读出 '∅0.4'
    '8-3.20'          → 放大后正确读出 '8-3.2±0.1'
  这不是"换个模型碰运气"，而是**提高有效分辨率**这一有依据的证据源。

裁决规则（保守）：
  - 只对争议项（CONFLICT / SYMBOL_SUSPECT / LOW_CONF）做
  - 高倍读数归一化后，**必须与某一方完全一致**才采纳（采纳为 2 票多数）
  - 与任何一方都不一致 → 保持原裁决，仅记录第三方读数（不猜）

一切裁剪/归一都是确定性的；只有一次 VLM 调用是外部依赖（可注入以便测试）。
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import normalize  # noqa: E402
import repair as rp  # noqa: E402

PROMPT = "读出图中文字，只输出文字内容"
DISPUTED = {"CONFLICT", "SYMBOL_SUSPECT", "LOW_CONF"}


def crop_box(bbox, img_w, img_h, pad=20):
    """裁剪框（含留白，防切字）。返回 (x0,y0,x1,y1) 且保证在页内。"""
    x0, y0, x1, y1 = [float(v) for v in bbox]
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    return (max(0, int(x0 - pad)), max(0, int(y0 - pad)),
            min(img_w, int(x1 + pad) + 1), min(img_h, int(y1 + pad) + 1))


def make_crops(png, items, outdir, pad=20, scale=4):
    """为每个争议项生成放大裁剪图。返回 [(item, path)]（顺序与 items 一致）。"""
    from PIL import Image
    os.makedirs(outdir, exist_ok=True)
    im = Image.open(png)
    out = []
    for i, it in enumerate(items):
        box = crop_box(it["bbox"], im.width, im.height, pad)
        crop = im.crop(box)
        if scale != 1:
            crop = crop.resize((max(1, int(crop.width * scale)),
                                max(1, int(crop.height * scale))), Image.LANCZOS)
        fp = os.path.join(outdir, "zoom_%03d.png" % i)
        crop.save(fp)
        out.append((it, fp))
    return out


def clean_zoom_text(text):
    """清洗放大重读结果：去寒暄、去前缀说明，取第一个像尺寸/文字的片段。"""
    if not text:
        return ""
    t = text.strip()
    # 去掉"图中文字为："这类前缀
    for sep in ("：", ":", "是", "为"):
        if sep in t[:12]:
            cand = t.split(sep, 1)[1]
            if cand.strip():
                t = cand
            break
    t = t.replace("\n", " ").strip()
    t = t.strip("：: 。.,，")
    # **保留全串**：放大读数常混入其它数值（"10 6.2±0.1"、"∇19 7.9±0.1"），
    # 截成第一个词会把真值丢掉（实测 bug）。候选键由 candidate_keys 拆。
    return " ".join(t.split())


def _key(text):
    cleaned, _ = rp.repair(text)
    return normalize.compare_key(cleaned)


def candidate_keys(text):
    """把高倍读数拆成多个候选键（整串 + 每个空白分隔片段）。

    实测必要性：放大读数可能是 "10 6.2±0.1"（混入粗糙度值 10），
    只取第一个词会把真值 6.2±0.1 丢掉。
    """
    keys = []
    t = (text or "").strip()
    if not t:
        return keys
    for tok in t.split():
        k = _key(tok)
        if k:
            keys.append(k)
    k_all = _key(t)
    if k_all and k_all not in keys:
        keys.append(k_all)
    return keys


def decide(item, zoom_text, require_strong_for_single=True):
    """裁决单个争议项。返回 {verdict, adopt, zoom_key, note}。

    verdict: "confirm_a"/"confirm_b"/"unknown"/"skip"
      confirm_* : 高倍读数与某一方一致 → 可采纳（该方 + 高倍 = 2 票）
      unknown   : 与谁都不一致 → 保持原裁决
    """
    votes = item.get("votes") or {}
    zk = _key(zoom_text)
    if not zoom_text or not zk:
        return {"verdict": "skip", "adopt": None, "zoom_key": zk,
                "note": "高倍读数不可用"}
    # 非对称公差铁证：一方 ±x、另一方 +x，数字相同、同位置
    # 实测样本：图纸 `792.2 +0.6/-0`（上下叠写），L1 压平成 ±0.6，zoom 读成 +0.6
    # 触发条件（覆盖两种实测形态）：
    #   a) 簇里同时有 ±x 与 +x
    #   b) 簇里只有 ±x，但高倍读成 +x 且数字相同（叠写公差被压平）
    if rp.is_asymmetric_tolerance(zoom_text):
        zk_loose = normalize.loose_key(zoom_text)
        same_num_sym = [v for v in votes.values()
                        if "±" in (v or "") and normalize.loose_key(v) == zk_loose]
        if same_num_sym:
            return {"verdict": "asym_suspect", "adopt": None, "zoom_key": zk,
                    "note": "高倍读作单侧公差、原读作对称 ±，数字相同 → "
                            "疑为上下叠写的非对称公差（下偏差可能丢失）"}

    cands = set(candidate_keys(zoom_text))
    # 保险：优先用"多片段"候选（如 ('6.2','±0.1')），避免放大图里的无关数字
    # （粗糙度 10 / 视图号 12）与某一方的裸数字误撞。
    strong = {c for c in cands if isinstance(c, tuple) and len(c) >= 2}
    matched = []
    if strong:
        matched = [eng for eng, val in votes.items() if _key(val) in strong]
    if not matched:
        # 退化：只有一个裸数字候选时，仅当双方也都只有单片段才允许匹配
        simple = {c for c in cands if isinstance(c, tuple) and len(c) == 1}
        if simple:
            matched = [eng for eng, val in votes.items()
                       if _key(val) in simple and len(_key(val)) == 1]
    # 单源项升格门槛（求稳）。证据强度分级：
    #   强：文字/单字**精确一致**（('TXT','m') 与 ('TXT','m')）——字符串相等，无歧义
    #   强：多片段数值（('9.7','±0.1')）——数值+公差结构都吻合
    #   弱：裸数字（('3',)）——可能是序号/数量/尺寸，同一个 3 指向不唯一 → 留人工
    # 实测依据：'M' 在另一处被 zoom 读成 'T'（不一致→unknown，正确拦下）；
    #           双方都读 'M' 时才是真·两引擎一致。
    if (require_strong_for_single and str(item.get("status")) == "SINGLE"
            and matched):
        mk = _key(votes[matched[0]])
        if not (isinstance(mk, tuple) and len(mk) >= 2):
            return {"verdict": "weak", "adopt": None, "zoom_key": zk,
                    "note": "高倍读数与 %s 一致，但仅单片段（%s），证据不足" % (matched[0], mk)}

    if len(matched) == 1:
        return {"verdict": "confirm", "adopt": matched[0], "zoom_key": zk,
                "candidates": [str(c) for c in cands],
                "note": "高倍放大重读与本项 %s 一致" % matched[0]}
    if len(matched) > 1:
        return {"verdict": "confirm", "adopt": matched[0], "zoom_key": zk,
                "note": "高倍读数与多方一致"}
    return {"verdict": "unknown", "adopt": None, "zoom_key": zk,
            "note": "高倍读数 %r 与各方均不一致（记为第三方读数）" % zoom_text}


def verify(png, items, engine="hunyuan_l2", outdir=None, pad=20, scale=4,
           batch_runner=None, keep=False):
    """对争议项批量高倍重读并裁决。

    batch_runner: 可注入（默认用 gpu_lease.run_batch），便于单测
    返回 [(item, decision, zoom_text)]，顺序与 items 一致
    """
    if not items:
        return []
    outdir = outdir or os.path.join(ROOT, "tests", "artifacts", "_zoom")
    pairs = make_crops(png, items, outdir, pad=pad, scale=scale)
    reqs = [{"image": p, "prompt": PROMPT, "max_tokens": 128} for _, p in pairs]

    if batch_runner is None:
        from gpu_lease import run_batch
        batch_runner = run_batch
    outs = batch_runner(engine, reqs, keep=keep)

    result = []
    for (it, _fp), o in zip(pairs, outs):
        zt = clean_zoom_text(o.get("text", ""))
        result.append((it, decide(it, zt), zt))
    return result


def apply(results, items):
    """把裁决写回 items（返回新列表）。确认项升为 ACCEPT_ZOOM，未知项保留争议。"""
    by_id = {id(it): (d, zt) for it, d, zt in results}
    out = []
    for it in items:
        got = by_id.get(id(it))
        if not got:
            out.append(it)
            continue
        d, zt = got
        nt = dict(it)
        if d["verdict"] == "asym_suspect":
            nt["status"] = "ASYM_TOLERANCE"
            nt["review_required"] = True
            nt["zoom_text"] = zt
            nt["note"] = d["note"] + "；原分歧: " + it.get("note", "")
        elif d["verdict"] == "weak":
            nt["zoom_text"] = zt
            nt["note"] = "%s；%s" % (it.get("note", ""), d["note"])
        elif d["verdict"] == "confirm":
            nt["status"] = "ACCEPT_ZOOM"
            nt["review_required"] = False
            nt["note"] = "%s；原分歧: %s" % (d["note"], it.get("note", ""))
            nt["zoom_text"] = zt
            nt["adopted_from"] = d["adopt"]
            # 采用被确认一方的读法
            if d["adopt"] in (it.get("votes") or {}):
                nt["token"] = it["votes"][d["adopt"]]
        else:
            nt["zoom_text"] = zt
            nt["note"] = "%s；%s" % (it.get("note", ""), d["note"])
        out.append(nt)
    return out
