# -*- coding: utf-8 -*-
"""ground.py — 把无坐标的 VLM 文本"落地"到 L1 的 bbox 上（位置锚继承）。

为什么必须有这一步（盲区 6）：
  L2/L3 是纯文本输出，**没有坐标**；crosscheck 靠位置 IoU 聚类。
  不落地 → VLM token 全是零框 → 全落 SINGLE，三票制形同废纸。

落地策略（2026-12-07 换代：坐标是独立维度，绝不因无坐标改值/丢值）：
  0. **VLM 自带原生 bbox（如 L2-a spot=true）→ 原样保留，绝不覆盖、绝不清零。
     这是"实事求是反映看到的东西"：引擎自己看到了坐标，就用自己的坐标。**
  1. 无原生 bbox 时，用 normalize.loose_key 归一后做**精确文本匹配**（φ48 == Ø48）
  2. 一对一贪心：每个 L1 token 最多被一个 VLM token 占用（避免重复文字全挤一处）
  3. 匹配成功 → 继承该 L1 token 的 bbox（标记 grounded=True, coord_source="inherited"）
  4. 匹配失败 → 保留零框，但**值原样保留**，并标 coord_source="unlocated"、
     grounded=False（→ crosscheck 以 UNKNOWN 坐标进 items，必复核）
     —— 零框只表达"这个读数没有位置信息"，**不再作为拒绝该读数的理由**。

历史问题（用户 2026-12-07 定调要根治）：旧版把 L2-a 原生 bbox 清空后按
"文本同形贴 L1 锚"，L1 错读 704.2 时 VLM 正确值 792.2±0.6 贴不上 → 零框
→ crosscheck 聚合进 unverified 阴影区 → 不进票。现改为原生坐标优先。

绝不做"模糊位置推断"（例如按顺序排队赋坐标）——那会造假锚点。
"""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import normalize  # noqa: E402


# 只剥"尺寸符号前缀"，不剥字母——`文件编号 FM-RD-049` 里的字母是正文，不是符号
_SYM_PREFIX = "φ∅⌀øØrRmM"


def _key(text):
    """落地键：**纯数值才走数值键**，其余一律按整串文本比。

    2026-12-07 取证修：旧实现只调 `normalize.loose_key`，而它会把任何含数字的串
    压成数字元组 —— `文件编号 FM-RD-049` 被压成 `('NUM','049')`，
    于是精确匹配把它贴到了 L1 的 `FM-RD-049` 锚上：**配错位置**，
    比配不上更危险（值会挂在错误的坐标上投票）。
    现在：剥掉尺寸符号后若仍是纯数字/公差形态 → 数值键（保留 φ48 == 48 的符号补全语义）；
    否则按整串文本比。
    """
    t = normalize.normalize_symbols(text or "").strip()
    if not t:
        return None
    core = t.lstrip(_SYM_PREFIX).strip()
    if re.fullmatch(r"[0-9.+\-*/×xX±° ]+", core or ""):
        k = normalize.loose_key(t)
        return ("NUM",) + k if k else None
    return ("TXT", re.sub(r"\s+", "", t).lower())


# ---------------- 近似匹配（2026-12-07 批次2 取证后新增） ----------------
# 为什么必须加：L2-a 的 ocr 模式**读到了**大部分内容，但没坐标，只能贴 L1 锚。
# 实测 H66A二排 109 条 SINGLE 里 104 条是"配不上"而非"没读到"：
#   85 条粒度不同（L1 词框 `文件编号` / L2 行框 `文件编号 FM-RD-049`）
#   18 条一字之差（`昆山誉球模型有限公司` vs L1 `模塑`）
#    1 条本该精确匹配（重复文本被一对一贪心占位吃掉）
# 只认"完全相等"等于把这 104 条读数作废——这是"引擎数据用不好"的主因。

_FUZZY_STRIP = re.compile(r"[\s\W_]+", re.UNICODE)


def _fuzzy_text(text):
    """模糊键：去空白与标点、统一符号、转小写。只用于**中文/文本类**读数。"""
    t = normalize.normalize_symbols(text or "").lower()
    return _FUZZY_STRIP.sub("", t)


def _is_textish(s):
    """够不够格走模糊匹配：≥2 个汉字，或 ≥5 个字符。

    数值不走模糊（`1` 与 `12`、`8.7` 与 `8.7±0.1` 的包含关系会误配）。
    """
    han = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    return han >= 2 or len(s) >= 5


def _edit1(a, b):
    """编辑距离 ≤1（长度差 >1 直接 False）。只用来救一字之差。"""
    if abs(len(a) - len(b)) > 1:
        return False
    if a == b:
        return True
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    for i in range(len(long_)):
        if long_[:i] + long_[i + 1:] == short:
            return True
    return False


def _fuzzy_match(vt_text, l1, used):
    """在未占用的 L1 锚里找近似匹配。返回 (idx, kind) 或 (None, None)。

    优先级：包含（合并/拆分）> 一字之差。
    包含方向不限：L2 行框包含 L1 词、或 L1 合并行包含 L2 片段，都算同一处。
    """
    vf = _fuzzy_text(vt_text)
    if not vf or not _is_textish(vf):
        return None, None
    best, best_kind, best_len = None, None, 10 ** 9
    for idx, lt in enumerate(l1):
        if idx in used:
            continue
        lf = _fuzzy_text(lt.get("text", ""))
        if not lf or not _is_textish(lf):
            continue
        if vf in lf or lf in vf:
            # 取长度最接近的锚，避免"短串配到超长行"
            if len(lf) < best_len:
                best, best_kind, best_len = idx, "contain", len(lf)
            continue
        if _edit1(vf, lf) and len(lf) < best_len:
            best, best_kind, best_len = idx, "edit1", len(lf)
    return best, best_kind


def ground(vlm_tokens, l1_tokens, page=None):
    """把 vlm_tokens 落到 l1_tokens 的位置上。返回新的 token 列表（不改入参）。

    page: 若指定，只在该页内匹配。
    """
    l1 = [t for t in l1_tokens
          if (page is None or t.get("page") == page) and _key(t.get("text", ""))]
    used = set()
    out = []
    support = []
    for vt in vlm_tokens:
        k = _key(vt.get("text", ""))
        best = None
        if k:
            for idx, lt in enumerate(l1):
                if idx in used:
                    continue
                if _key(lt.get("text", "")) == k:
                    best = idx
                    break
        nt = dict(vt)
        native = nt.get("bbox")
        has_native = (native is not None and len(native) == 4
                      and [float(x) for x in native] != [0.0, 0.0, 0.0, 0.0])
        if not has_native and best is None:
            best, _kind = _fuzzy_match(vt.get("text", ""), l1, used)
            if best is not None:
                nt["match_kind"] = _kind
        if has_native:
            # 引擎自带坐标：原样保留，不继承、不覆盖、不清零
            nt["bbox"] = [float(x) for x in native]
            nt["grounded"] = True
            nt["coord_source"] = "native"
        elif best is not None:
            used.add(best)
            nt["bbox"] = list(l1[best]["bbox"])
            nt["grounded"] = True
            nt["coord_source"] = ("inherited_fuzzy" if nt.get("match_kind")
                                  else "inherited")
            nt["grounded_from"] = l1[best].get("engine", "paddle_l1")
            # ---- 子串支持（2026-12-07 实测 46/112 条 SINGLE 属于此类）----
            # 一条行读数 `文件编号 FM-RD-049` 里含多个 L1 词，
            # 一对一配对只能贴一个，其余词就成了"单源孤证"——但引擎**确实读到了它们**。
            # 这里为每个被整串包含、且尚未被占用的 L1 词，派生一条**支持票**：
            # 位置用它自己的锚，值用它自己的文本，引擎仍是这家（等价于"这家也读到了这个值"）。
            if nt["coord_source"] == "inherited_fuzzy":
                vf = _fuzzy_text(nt.get("text", ""))
                for j, lt in enumerate(l1):
                    if j in used:
                        continue
                    lf = _fuzzy_text(lt.get("text", ""))
                    if len(lf) < 2 or lf == vf or lf not in vf:
                        continue
                    if _is_textish(lf):
                        support.append({
                            "text": lt.get("text", ""),
                            "bbox": list(lt["bbox"]),
                            "page": lt.get("page", page),
                            "engine": vt.get("engine"),
                            "support": "substring",
                            "support_from": nt.get("text", ""),
                            "grounded": True,
                            "coord_source": "inherited_fuzzy",
                        })
        else:
            # 无坐标：值原样保留，只标坐标状态为 unlocated（不是 unknown 值）
            nt["bbox"] = [0.0, 0.0, 0.0, 0.0]
            nt["grounded"] = False
            nt["coord_source"] = "unlocated"
        out.append(nt)
    return out + support


def ground_stats(tokens):
    n = len(tokens)
    g = sum(1 for t in tokens if t.get("grounded"))
    return {"n": n, "grounded": g,
            "ground_rate": round(g / n, 4) if n else 0.0,
            "ungrounded": n - g}


def ground_batch(vlm_by_engine, l1_tokens):
    """对多个引擎的 VLM token 批量落地。返回 {engine: grounded_tokens}。"""
    return {eng: ground(toks, l1_tokens) for eng, toks in vlm_by_engine.items()}
