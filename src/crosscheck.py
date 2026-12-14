# -*- coding: utf-8 -*-
"""crosscheck.py — M6 · 三票互证（P3 核心裁决器）。

设计要点（针对自检清单盲区 5：弃权 ≠ 反对）：
  - **分母不能写死 3**。某引擎崩了/超时/返回空 = 弃权，不是反对票。
  - 票数不足时**绝不升格**：只剩 2 家时最多 ACCEPT，永远不可能 AUTO_PASS。
  - 全部引擎无输出 → no_evidence（fail-closed），绝不返回"空成功"。
  - 1 票 = SINGLE，必进复核（不丢、不直采）。
  - 数值比较走 normalize.dimension_key（φ48 与 Ø48 视为同一尺寸；φ48 与 048 不同 → 冲突）。

票型：
  AUTO_PASS  3/3 全一致（且 3 家全参与）→ 直采
  ACCEPT     2/3 一致（或有弃权但内部一致）→ 采信，留痕
  SINGLE     仅 1 家读到 → 必复核（G2 不丢弃）
  CONFLICT   参与引擎 ≥2 但读数不一致 → 必复核/仲裁
  LOW_CONF   采信但 L1 置信低于阈值 → 必复核

输出确定性：items 按 (page, y0, x0, token) 排序，同输入必同输出。
"""
import difflib
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import guards  # noqa: E402
import normalize  # noqa: E402
import repair as rp  # noqa: E402
from constants import PAGE_BASE, IOU_MATCH, CONF_LOW  # noqa: E402

# ---- 阈值来自 constants（单一事实源，禁止在此散落）----
STATUS_AUTO = "AUTO_PASS"
STATUS_ACCEPT = "ACCEPT"
STATUS_SINGLE = "SINGLE"
STATUS_CONFLICT = "CONFLICT"
STATUS_LOW_CONF = "LOW_CONF"
STATUS_SYMBOL = "SYMBOL_SUSPECT"   # 数值一致、仅直径/公差符号域不一致
STATUS_NOISE = "OCR_NOISE"         # 单源 + 形态不可信（碎片）→ 记录但不占人工队列
STATUS_ASYM = "ASYM_TOLERANCE"     # 单侧公差（+x）→ 疑为上下叠写的非对称公差，必人工
STATUS_UNKNOWN = "UNKNOWN"         # 值原样保留但坐标未知 → 必人工（坐标未知≠值未知，不拒绝数据）
STATUS_DIRECT = "DIRECT"           # L0 直读（文本层/矢量）：确定性输出，**不经互证**
STATUS_STRUCT = "STRUCT_EVIDENCE"  # L3 结构证据（技术要求/表格/标题栏）：不参与尺寸投票

VISUAL_ENGINES = {"paddle_l1", "hunyuan_l2", "teleocr_l3"}


def iou(a, b):
    """bbox 交并比。合法负坐标照常参与（图纸可排在原点下方）。"""
    ax0, ay0, ax1, ay1 = [float(v) for v in a]
    bx0, by0, bx1, by1 = [float(v) for v in b]
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
    area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _has_pos(tok):
    if isinstance(tok, (list, tuple)):
        b = tok
    else:
        b = tok.get("bbox")
    if not b or len(b) != 4:
        return False
    return [float(v) for v in b] != [0.0, 0.0, 0.0, 0.0]


def _union_bbox(boxes):
    xs0 = min(b[0] for b in boxes)
    ys0 = min(b[1] for b in boxes)
    xs1 = max(b[2] for b in boxes)
    ys1 = max(b[3] for b in boxes)
    return [round(float(xs0), 2), round(float(ys0), 2),
            round(float(xs1), 2), round(float(ys1), 2)]


def _bigrams(t):
    t = (t or "")
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _same_value(a, b):
    """两条读数是否**同一个值**（用于判定模型复读，不用于投票）。

    宽松键相同即视为同一值（`φ48`/`48` 算同值）；都有数字时按数值比。
    """
    if (a or "").strip() == (b or "").strip():
        return True
    ka, kb = normalize.loose_key(a or ""), normalize.loose_key(b or "")
    if ka and kb and ka == kb:
        return True
    ma = re.search(r"\d+(?:\.\d+)?", a or "")
    mb = re.search(r"\d+(?:\.\d+)?", b or "")
    if ma and mb:
        try:
            return abs(float(ma.group(0)) - float(mb.group(0))) < 1e-9
        except ValueError:
            return False
    return False


def _text_compatible(a, b):
    """IoU 并簇前的最小文本相容性（2026-12-07 健康度闸门暴露后新增）。

    背景：误挂嫌疑 8.1%（9/111）——多源项里两条读数**没有任何公共二字片段**，
    典型是相邻但无关的两段文字被 IoU≥0.30 强行并簇（如 `B1` 与 `方孔A`），
    结果是"假冲突"，人看了也判不了。

    判据（2026-12-07 批次2 收紧）：旧版"共享任意二字片段或任意数字"太松——
    `10±0.1` 与 `110±0.1` 共享 `10`、`0.1` 就被并簇，实测 M50 误挂 15.2%。
    新判据（满足其一才放行）：
      1. 一方是另一方的子串（截断/粒度）
      2. 二字片段 Jaccard ≥0.5（高度相似）
      3. **首个数完全相等**（不是"共享某个数"）
    """
    # 先去排版空白再比：PDF 文本层会保留栏位空格（`材     质`、`No.零 件 名 称`），
    # 与 OCR 的 `材质` / `零件名称` 是**同一处同一内容**，不归一就永远并不到一起
    # （M50 p1 实测：这类因空格差异各自成单源）。
    sa = re.sub(r"\s+", "", (a or ""))
    sb = re.sub(r"\s+", "", (b or ""))
    if not sa or not sb:
        return False
    # 完全相同必然相容——单字符（`A`/`A`、`1`/`1`）没有二字片段，
    # 老实现会走到数值分支再到 bigram 分支全 False，把同一个字判成"毫无关系"
    # （M50 p2 实测 `A`/`A` 因此各自成单源）。
    if sa == sb:
        return True
    # 1) 子串：短者**不是纯数字**就放行。
    #    `文件编号` ⊂ `文件编号 FM-RD-049`（汉字）、`C` ⊂ `CM`（形位公差基准字母）都算。
    #    数值不许走子串——`10±0.1` 是 `110±0.1` 的子串，但那是两个不同的数。
    _sh, _lg = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    if _sh in _lg and re.search(r"[A-Za-z\u4e00-\u9fff]", _sh):
        return True
    # 1b) 长公共子串 ≥6 字：同一条线被两家切在不同位置。
    #     实测：L2 吐 `3-2024进行试验。`，L1 是 `按QJ/GAC 1510.008-2024进行试验。`
    #     —— 不是子串关系（`3-` vs `...008-`），但显然是同一行；不并簇就是两条单源。
    #     长度门槛 6 保证不会把 `10±0.1`/`12±0.1`（共享 4 字公差）误并。
    try:
        m = difflib.SequenceMatcher(None, sa, sb).find_longest_match(0, len(sa), 0, len(sb))
        if m.size >= 6:
            return True
    except Exception:
        pass
    # 2) 二字片段 Jaccard ≥0.5：`10±0.1` vs `110±0.1`（共享 0±/±0/0./.1）能并簇 → 冲突可见
    ba, bb = _bigrams(sa), _bigrams(sb)
    if ba and bb and len(ba & bb) / float(len(ba | bb)) >= 0.5:
        return True
    # 3) 同长度、仅一字之差：`基材` vs `基村`、`电镀` vs `电德`、`10±0.1` vs `10±0.2`。
    #    这是**同一处被读成不同字**，必须并成一簇判冲突（两条 SINGLE 反而让人看不出分歧）。
    #    实测背景：M50 p2 表格正文 L1 错读 4 处，L2 读对 4 处，却因"无公共二字片段"
    #    各自成单源，一共占 8 个待人工位——并簇后是 4 条冲突，人一眼能判。
    if len(sa) == len(sb) >= 2:
        diff = sum(1 for x, y in zip(sa, sb) if x != y)
        if diff == 1:
            return True

    # 4) 首数按**数值**相等：`048` 与 `φ48` 是同一个数（前导零不能当无关）
    ma = re.search(r"\d+(?:\.\d+)?", sa)
    mb = re.search(r"\d+(?:\.\d+)?", sb)
    if ma and mb:
        try:
            if abs(float(ma.group(0)) - float(mb.group(0))) < 1e-9:
                return True
        except ValueError:
            pass
    # 5) 名义值（nominal）相等：同一处标注的不同质量读数（2026-12-11 轮次 14）。
    #
    #    背景：两家引擎在同一位置读到不同内容，被本函数判成"无关文本"→ 各自成 SINGLE。
    #    人工要核两遍，而且看不出这两条其实是同一个标注。全批实测三组：
    #      `4-6+0.1`   vs `7 4-6±0.1`    —— 首数 4 vs 7   （4 是处数）
    #      `2-6+.2`    vs `12/2-6±0.2`   —— 首数 2 vs 12  （12 是处数）
    #      `32.70.2`   vs `27/32.7±0.2`  —— 首数 32 vs 27 （27 是 BOM 序号）
    #    三者的真实尺寸都是同一个 → 同一处标注。**必须用 nominal 而不是首数**：
    #    首数常是处数/序号，恰好把真值挤到后面，所以第 4 条判据对它们全失效。
    #
    #    风险控制：探针扫全批 3332 个 cluster，本判据只新增上述 3 组，零额外引入。
    #    两边任一解析不出 nominal 就**不由此条放行**（B1/方孔A 这类仍 False）。
    #
    #    ⚠ 必须用**原始入参**而不是上面去空白后的 sa/sb：
    #      `7 4-6±0.1` 去空白成 `74-6±0.1` 会被解析成 74 处，nominal 就不是 6 了
    #      （探针实测：原文 nominal=6.0，去空白后算不出来）。空白在标注语法里是分隔符。
    _n1 = _nominal_of(a)
    _n2 = _nominal_of(b)
    if _n1 is not None and _n2 is not None and abs(_n1 - _n2) < 1e-9:
        return True
    return False


def _nominal_of(s):
    """取名义值（float）；解析不出/不合法返回 None。

    刻意不复用 `output_contract.parse_dimension`（它返回 `"φ5.2"` 这种带符号串），
    这里只要可比数值。异常一律吞成 None —— 拿不到名义值就退回旧行为，
    不许因为解析器抛错而改变并簇判定。
    """
    try:
        import annot_grammar as _ag
        p = _ag.parse(s)
        if not _ag.legal(p)[0]:
            return None
        n = p.get("nominal")
        return None if n is None else float(n)
    except Exception:                      # noqa: BLE001
        return None


def _center_in(inner, outer, slack=0.25):
    """inner 的中心是否落在 outer 框内（含少量余量）。

    为什么不能只看 IoU：小字号 token（`21`、`A`）框只有十几个像素，
    两个引擎框偏 3~5px，IoU 就掉到 0.3 以下 → 明明**同一处同一个字**却被拆成两条单源
    （M50 p2 实测 `21` / `21` 各自成 SINGLE）。
    """
    if not inner or not outer:
        return False
    cx = (float(inner[0]) + float(inner[2])) / 2.0
    cy = (float(inner[1]) + float(inner[3])) / 2.0
    w = abs(float(outer[2]) - float(outer[0]))
    h = abs(float(outer[3]) - float(outer[1]))
    return (float(outer[0]) - w * slack <= cx <= float(outer[2]) + w * slack
            and float(outer[1]) - h * slack <= cy <= float(outer[3]) + h * slack)


def _near(a, b):
    """两个框是否"同一处"：IoU 达阈值，或一方中心落在另一方框内。"""
    if iou(a, b) >= IOU_MATCH:
        return True
    return _center_in(a, b) or _center_in(b, a)


def _cluster(tokens_by_engine):
    """按位置 IoU 聚类。返回 [{tokens:[(engine,tok)], bbox}]。

    无位置锚的 token（零框）不参与聚类 → 各自成簇（必落 SINGLE，fail-closed）。
    """
    clusters = []
    for eng in sorted(tokens_by_engine.keys()):
        for tok in tokens_by_engine[eng]:
            placed = False
            if _has_pos(tok):
                for c in clusters:
                    if not (c.get("anchored") and _near(tok["bbox"], c["bbox"])):
                        continue
                    # 光位置重合不够：文本毫无关系时并簇＝制造假冲突（健康度闸门实测 9 例）
                    if not any(_text_compatible(tok.get("text", ""), t.get("text", ""))
                               for _e, t in c["tokens"]):
                        continue
                    # 同一引擎不能在同一簇里投两票：votes 是 {engine: 值}，同键会互相覆盖
                    # → 等于**吃掉一条读数**。裁块 spot 上线后同页多次命中同一处就会踩到
                    #（健康度闸门实测收录率跌到 97.32%）。宁可各自成簇判单源，也不许覆盖。
                    if any(e == eng for e, _t in c["tokens"]):
                        # 但"同引擎、同一处、同一个值"是**模型复读**，不是新事实：
                        # 之前它被挡在外面单独成 SINGLE → 全批次实测 37/466（7.9%）的
                        # "单源"都是这么来的假单源，白占人工队列。
                        # 处置：记为**重复读数**（保留计数，可溯源），不新增条目、不投票。
                        # 同引擎同处但**值不同**时仍各自成簇（引擎自相矛盾必须可见）。
                        if (_same_value(tok.get("text", ""), c["tokens"][0][1].get("text", ""))
                                or _text_compatible(tok.get("text", ""),
                                                    c["tokens"][0][1].get("text", ""))):
                            c.setdefault("repeats", []).append(
                                {"engine": eng, "text": tok.get("text", ""),
                                 "bbox": [float(v) for v in tok.get("bbox", [0, 0, 0, 0])]})
                            placed = True
                            break
                        continue
                    c["tokens"].append((eng, tok))
                    c["bbox"] = _union_bbox([c["bbox"], tok["bbox"]])
                    placed = True
                    break
            if not placed:
                clusters.append({
                    "tokens": [(eng, tok)],
                    "bbox": [float(v) for v in tok.get("bbox", [0, 0, 0, 0])],
                    "anchored": _has_pos(tok),
                    "repeats": [],
                })
    return clusters


def direct(tokens, engine="pdf_text", space=None):
    """L0 直读通道：确定性输出，**不进三票互证**。

    依据（方案 §五C 分层短路，2026-11-25 用户定稿）：
      | L0 矢量直读成功（文字是实体，码点精确） | 确定性输出，置信=1.0 | 直接交付，跳过 L1/L2/L3/L4 |
      | L0 有文本层的 PDF 做 OCR | 禁止（§〇C #2）：花 100 倍算力买更差结果 |

    所以 TEXT_RICH 页只读文本层，**不跑 L2-a/L3**，也不产生 SINGLE/UNKNOWN：
    那些"待人工"本来是拿概率值和精确值对账对出来的假问题（批次2 实测 Blanc 两页
    待人工 80%/87%，全是这么来的）。

    为什么单独一个入口而不是塞进 fuse()：互证的分母是"参与引擎数"，
    直读通道只有一家、且这家是**权威源**（不是概率源），
    放进去会被判 SINGLE——语义完全错（把精确值当成孤证）。
    """
    items = []
    for t in tokens:
        txt = (t.get("text") or "").strip()
        if not txt:
            continue
        items.append({
            "token": txt,
            "status": STATUS_DIRECT,
            "bbox": [float(v) for v in (t.get("bbox") or [0.0, 0.0, 0.0, 0.0])],
            "page": t.get("page", PAGE_BASE),
            "coord": t.get("coord"),
            "region": t.get("region"),
            "sources": [engine],
            "votes": {engine: txt},
            "conf": t.get("conf"),
            "review_required": False,
            "domain": domain_of(txt),
            "note": "L0 直读（文本层/矢量，确定性输出）：不经互证，置信视为 1.0",
        })
    items.sort(key=lambda it: (it["page"], round(it["bbox"][1], 1),
                               round(it["bbox"][0], 1), it["token"]))
    stats = {"n_items": len(items), "direct": len(items), "auto": 0, "accept": 0,
             "single": 0, "conflict": 0, "low_conf": 0}
    res = {"items": items, "participating": [engine] if items else [],
           "abstained": [], "no_evidence": not items, "unverified": {},
           "stats": stats, "direct": True,
           "contract": contract_view({"items": items, "stats": stats}),
           "note": "L0 直读通道：确定性输出，不经互证"}
    res["contract"]["direct"] = True
    res["contract"]["authority"] = engine
    return res


# ---------------------------------------------------------------- P1：前导噪声裁决
# 难题①：`1650.6`(L1) vs `650.6`(L2)——引线箭头/框线被读成一个前导 `1`。旧逻辑里
# "首个数按数值相等"不成立 → 假冲突，或被 C015 粒度规则挑了长的那条。
# ⚠ 风险（使用说明已声明）：若真实值本身就是 1650.6、而两家都多读了前导 1，
#   本规则会把 650.6 判对。故只在"所有长串都恰好多一个前导噪声字符"时生效，
#   且 confidence 不抬高——仍需 G68 真值抽查（见 DEBT-P1-01）。
_LEAD_NOISE_DIGITS = "17lI|"


def leading_noise_pair(a, b):
    """('1650.6','650.6') -> ('650.6','1650.6','1')；非前导噪声关系 -> None。

    保守：长串只多 1 个前导噪声字符，去掉后与短串完全相等，短串像尺寸且非孤零。
    """
    sa = re.sub(r"\s+", "", (a or ""))
    sb = re.sub(r"\s+", "", (b or ""))
    if not sa or not sb or sa == sb:
        return None
    short, long_ = (sa, sb) if len(sa) < len(sb) else (sb, sa)
    if len(long_) != len(short) + 1:
        return None
    if long_[0] not in _LEAD_NOISE_DIGITS or long_[1:] != short:
        return None
    if not re.match(r"^\d", short) or re.match(r"^0(\D|$)", short):
        return None
    return short, long_, long_[0]


def _tok_text(tok):
    """兼容 {text}/{token}/{value} 与 (engine, tok) 两种结构。"""
    if isinstance(tok, dict):
        return str(tok.get("text") or tok.get("token") or tok.get("value") or "")
    if isinstance(tok, (tuple, list)) and len(tok) == 2:
        return _tok_text(tok[1])
    return str(tok)


def pick_leading_noise(cluster):
    """簇内分歧仅是前导噪声 -> (短串token, 说明)；否则 None。

    要求每个持长串的读数都只多一个前导噪声字符（第三家读数完全不同则不判）。
    """
    ents = cluster["tokens"]
    if ents and isinstance(ents[0], dict) and ("text" in ents[0] or "token" in ents[0]
                                               or "value" in ents[0]):
        ents = [("?", t) for t in ents]          # 兼容 [{text:...}] 结构
    texts = [_tok_text(t) for _e, t in ents]
    if not texts or len(texts) < 2 or len(set(texts)) < 2:
        return None
    shortest = min(texts, key=len)
    for tx in texts:
        if tx == shortest:
            continue
        if not leading_noise_pair(shortest, tx):
            return None
    win = next(t for _e, t in ents if _tok_text(t) == shortest)
    return win, "前导引线噪声裁决（去前导1/7取短串）: %s" % (texts,)


def _prefix_noise_hint(votes_map):
    """冲突时判断是否"仅差一个前导数字"（图纸引线箭头常被读成 1/7）。

    例：'7.9±0.1' vs '17.9±0.1'、'8-5.2±0.1' vs '78-5.2±0.1'
    命中则返回提示串（供人工批量识别），不改变裁决结果（仍需复核）。
    """
    vals = [(e, normalize.normalize_symbols(t)) for e, t in votes_map.items() if t]
    if len(vals) < 2:
        return None
    short = min(vals, key=lambda kv: len(kv[1]))
    for e, v in vals:
        if e == short[0]:
            continue
        if len(v) == len(short[1]) + 1 and v[1:] == short[1] and v[0] in "17":
            return "疑似前导数字噪声（%s:%r 比 %s:%r 多一个'%s'）" % (
                e, v, short[0], short[1], v[0])
    return None


def _text_truncation_match(a, b, min_len=6, max_ratio=0.6):
    """判定两个文本读数是否**同一句、只是被截断**（OCR/VLM 输出长度限制所致）。

    实测场景：'3.未注尺寸公差按GB/' vs '3.未注尺寸公差按GB/T 1804-2000-m。'
    规则（保守）：
      - 两者都必须是纯文本键（无数字结构差异）
      - 短串至少 6 个字符
      - 短串必须是长串的**前缀**（截断通常发生在尾部）
      - 长度差不超过长串的 60%
    """
    ta = normalize.normalize_symbols(a).lower()
    tb = normalize.normalize_symbols(b).lower()
    # "文本性"判据：汉字/字母总数≥4（纯数字串不走此规则，避免 1 vs 12）
    def textish(t):
        return sum(1 for ch in t if ch.isalpha()) >= 4
    if not (textish(ta) and textish(tb)):
        return None
    if len(ta) < min_len or len(tb) < min_len:
        return None
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if not long_.startswith(short):
        return None
    if len(short) < len(long_) * (1 - max_ratio):
        return None
    return long_            # 返回完整的那句


def _decide(cluster, participating_n, expected_n):
    """对单个簇做投票裁决。返回 (status, note, win_key, votes_map)。"""
    votes_map = {}
    for eng, tok in cluster["tokens"]:
        votes_map[eng] = tok.get("text", "")

    # 按归一化尺寸键分组（φ48 与 Ø48 归一后同键；φ48 与 048 不同键）
    groups = {}
    for eng, tok in cluster["tokens"]:
        key = normalize.compare_key(tok.get("text", ""))
        groups.setdefault(key, []).append(eng)

    n_vote = len(votes_map)                      # 本簇实际投票的引擎数
    if n_vote == 1:
        return STATUS_SINGLE, "仅 1 家读到（单源，不丢弃、不直采）", None, votes_map

    # 每组票数；排序确定：票数降序 + 键的字符串序（保证确定性）
    ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), str(kv[0])))
    top_key, top_engs = ranked[0]
    c = len(top_engs)

    if c == n_vote:
        # 本簇内所有投票者一致
        if n_vote >= 3 and n_vote == expected_n and participating_n == expected_n:
            return STATUS_AUTO, "3/3 全一致（全引擎参与）", top_key, votes_map
        if participating_n < expected_n:
            return STATUS_ACCEPT, ("%d/%d 一致，但 %d 家弃权（未参与，非反对）"
                                   % (c, expected_n, expected_n - participating_n)), top_key, votes_map
        if expected_n < 3:
            return STATUS_ACCEPT, ("%d/%d 一致（配置引擎数 %d，无法达到 3 票）"
                                   % (c, expected_n, expected_n)), top_key, votes_map
        return STATUS_ACCEPT, "%d/%d 一致" % (c, n_vote), top_key, votes_map

    # 文本截断容忍：同句被截成不同长度 → 视为同一读数（取完整那句）
    if len(votes_map) >= 2:
        texts = list(votes_map.values())
        full = None
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                m = _text_truncation_match(texts[i], texts[j])
                if m:
                    full = m
        if full is not None:
            return (STATUS_ACCEPT,
                    "同句不同长度（引擎截断），取完整版本", None, votes_map)

    # 平票时先分辨：是"值不同"还是"值同、符号域不同"（方案：先格式后数字）
    loose_vals = [normalize.loose_key(t) for t in votes_map.values() if t]
    # 必须"每家都有数字且数字一致"才算符号域歧义；
    # 纯文本的 loose_key 是空元组，若不过滤会把"文字不一致"误判成符号歧义（实测 bug）
    if loose_vals and all(loose_vals) and len(set(loose_vals)) == 1 and len(votes_map) >= 2:
        # 数值完全一致，差异只在 φ/∅/V/W 或 ±/+ —— 符号域歧义，必人工确认
        return (STATUS_SYMBOL,
                "数值一致但符号域不一致（直径/公差符号需确认）: %s" % votes_map,
                top_key, votes_map)

    # 非全一致：看是否构成严格多数（方案：2/3 采信，平票才算冲突）
    if c > n_vote - c:
        dissent = {e: t for e, t in votes_map.items()
                   if normalize.compare_key(t) != top_key}
        return (STATUS_ACCEPT,
                "%d/%d 多数一致（采信），少数派: %s" % (c, n_vote, dissent),
                top_key, votes_map)

    hint = _prefix_noise_hint(votes_map)
    msg = "无多数（%d 家读数不一致）: %s" % (n_vote, votes_map)
    if hint:
        msg += " ｜ " + hint
    # P1：更严格的成对判据（要求每个长串都只多一个前导噪声字符，第三家不同则不判）。
    # **只作补充证据，不改 status**——D-04 不选边：分不清真值多一位还是噪声多一位。
    _ln = pick_leading_noise(cluster)
    if _ln is not None:
        msg += " ｜ P1成对判据成立（候选短串 %s），仍交人工/真值裁决" % (
            _tok_text(_ln[0]),)
    return (STATUS_CONFLICT, msg, top_key, votes_map)


# ---- 分域（A27 接线的一部分）----
# 为什么必须分域：φ48 与 "48 个" 在同一个簇里比对毫无意义；
# 旧实现 domain 0 命中，等于所有读数混在一个池子里投票。
_DOMAIN_PATTERNS = (
    # 顺序即优先级。2026-12-02 在真实交付物上量过一次：`other` 占 128/217，
    # 里面全是「±0.2 单独成条」「SECTION B-B」「2026.10.20」「W2-03.3±0.1」这类——
    # 说明规则只覆盖了"纯尺寸"，漏了工程图另外四类高频形态。
    ("tolerance", re.compile(r"^\s*[±+\-]\s*\d+(\.\d+)?\s*$")),          # 单独下发的公差
    ("date", re.compile(r"^\s*\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}\s*$")),   # 2026.10.20
    ("view_mark", re.compile(r"^\s*(SECTION\s+[A-Z]\s*-\s*[A-Z]|VIEW\s+[A-Z]|"
                             r"[A-Z]\s*-\s*[A-Z]|[A-Z])\s*$")),              # 剖视/向视/字母标记
    ("drawing_no", re.compile(r"^\s*[A-Z]{0,3}\d{5,}[A-Z]?\d*[-–]\d{3,}([-–][A-Z0-9]+)?\s*$",
                              re.I)),                                            # DP13201-0152-A
    # 页码碎片（轮次 25 实测）：`Sheet 2 of 4` 被切成 `of 2` / `of 4`，
    # dimension 正则允许「0~2 个字母前缀」且 re.I 让 `of` 匹配 [A-Z] → 判成尺寸并放行。
    # 必须放在 dimension **之前**。归 label（不占标注队列）。
    ("label", re.compile(r"^\s*of\s*\d+\s*$", re.I)),
    # 数量/符号必须在尺寸之前：否则 "48 个" 会被当成尺寸 48、"M6" 被当成 6。
    ("quantity", re.compile(r"^\s*\d+\s*(个|件|处|条|套|pcs)\s*$", re.I)),
    ("symbol", re.compile(r"^\s*(M\d+(\s*[×x]\s*\d+(\.\d+)?)?|Ra\d+(\.\d+)?|"
                          r"▽|⊥|∥|◎|⌖|\d+°)\s*$", re.I)),
    # 尺寸放宽：允许 1~2 位字母前缀（W2/V4）、范围（24-35）、公差（±0.2 / +0.1/-0.2）
    # 轮次 34：前缀加 `*` —— 图面用 `*` 标关键尺寸（Blanc `*9.2±0.15` 等 3 条，
    # 全是 pdf_text 直读）。旧正则不认 `*` → 落到 other 域 → 真尺寸既没进尺寸域也没名义值。
    ("dimension", re.compile(r"^\s*[A-ZφΦØø∅Rr*]{0,2}\s*\d+(\.\d+)?"
                             r"(\s*[-~]\s*\d+(\.\d+)?)?"
                             r"(\s*[±+\-]\s*\d+(\.\d+)?)?"
                             r"(\s*/?\s*[+\-]\s*\d+(\.\d+)?)?\s*$", re.I)),
    # 比例与标题栏英文字段名也是高频形态（SCALE 2:1 / NOTE: / Sign / Date / Page）
    # 坐标读数（X = 2465.37）与方括号标记（[YS]）：工程图高频，别丢进 other
    ("coord", re.compile(r"^\s*[XYZ]\s*=\s*-?\d+(\.\d+)?\s*$", re.I)),
    ("bracket_mark", re.compile(r"^\s*\[[A-Z0-9]{1,6}\]\s*$")),
    ("scale", re.compile(r"^\s*(SCALE\s*[:：]?\s*)?\d+\s*[:：]\s*\d+\s*$", re.I)),
    # 标题栏的"键:值"（Item Code: xxx / Date:2026.09.10 / Scale:1:4）
    ("kv", re.compile(r"^\s*[A-Za-z][A-Za-z ]{1,15}[:：].+$")),
    # 引号包裹的等级标记（'c' 这类：表面/公差等级）
    ("grade_mark", re.compile(r"^\s*['\"\u2018\u2019\u201c\u201d][A-Za-z0-9]{1,3}['\"\u2018\u2019\u201c\u201d]\s*$")),
    # 英文长串（公司名、英文说明），长度阈值避开 "Page"/"Sign" 这类字段名
    ("text_en", re.compile(r"^\s*[A-Za-z][A-Za-z .,&'()\-]{14,}$")),
    ("label", re.compile(r"^\s*[A-Za-z][A-Za-z .]*:?\s*$")),
    # 中文用 search 语义（"1.光泽度:2°~3°" 这类条目中文在中间，不能要求从头匹配）
    ("text", re.compile(r"^.*[\u4e00-\u9fff]{2,}.*$")),
)


# 知识库语义 → 本模块的域。**当场看懂**：token 一进来就先问知识库"这是什么"，
# 明确的直接归域；说不清的再退回形态正则。
#
# 为什么不新开域：domain 的取值被 `contract_view` 按域统计，下游（合同/汇总表）
# 已经依赖这套划分。加新域会改统计口径，收益不抵风险。所以是**映射到已有域**。
_SEM_DOMAIN = {
    "形位公差框": "symbol",
    "形位公差框（含材料条件）": "symbol",
    "形位公差标注": "symbol",
    "表面结构标注": "symbol",
    "螺纹标记": "symbol",
    "倒角标注": "dimension",
    "半径标注": "dimension",
    "带公差的尺寸": "dimension",
    "带数量前缀的尺寸": "dimension",
    # 「基准记号」**不映射** —— 实测 M50 有 12 条 `CM`/`BM`（C 基准@最大实体），
    # 它们原来经正则落 `label`（不占标注队列）。映射成 view_mark 会把这 12 条
    # 从 label 搬走，属无收益的口径漂移。语义层照样能说清它是基准，
    # 但域不动 —— 域是统计口径，不归语义层改。
    # 「孤立数字」「其他」**不映射** —— 语义层说不清，正是该让正则按形态判的
    # （`10` 可能是尺寸也可能是日期/图号；`2026.10.20` 必须走 date 正则）。
    # 「形位公差值（含材料条件）」也不映射：`0.2M` 要经 domain_fix 靠
    # 「邻近有 form_tol」判定，语义层直接判 form_tol 会绕开那条上下文证据。
}

_KB_DOMAIN_CACHE = {}


def _kb_domain(t):
    """知识库给的域；说不清返回 None（让调用方退回形态正则）。

    失败一律返回 None —— 知识库缺文件不能让互证层停摆。
    """
    if t in _KB_DOMAIN_CACHE:
        return _KB_DOMAIN_CACHE[t]
    out = None
    try:
        import os as _os
        import sys as _sys
        _src = _os.path.dirname(_os.path.abspath(__file__))
        if _src not in _sys.path:
            _sys.path.insert(0, _src)
        from kb import get_kb
        kind = (get_kb().explain(t) or {}).get("kind")
        out = _SEM_DOMAIN.get(kind or "")
        # 含汉字的 token 不走符号映射。实测 `外管(L)` 被判成「形位公差框（含材料条件）」——
        # `(L)` 是零件名的一部分（批次/左右），不是最小实体要求。中文标题里的括号
        # 和形位框的 `(L)` 字形完全一样，语义层靠字符分不开，只能用「有没有汉字」挡。
        if out == "symbol" and re.search(r"[\u4e00-\u9fff]", t):
            out = None
        # 游离公差（`±0.2` / `+0.1` 单独成条）不是尺寸 —— 它没有名义值。
        # 语义层把 `±0.2` 的 nominal 取成 0.2、叫「带公差的尺寸」，但工程上
        # 这是「单独下发的公差」，域应为 tolerance（正则里就是这条）。
        # 不拦的话 tolerance 域会整个消失，`contract_view` 的按域统计跟着变。
        if out == "dimension" and re.match(r"^\s*[±+\-]\s*\d", t):
            out = None
        # 连写的多个尺寸（`6.8±0.1*4.8±0.1` / `8.2±0.1x6.2±0.1`）不划入尺寸域。
        # 它们是**两个标注被读成一条**，按域统计时算一条会把分母搞错；
        # 归 other 让 L4/语义单元去处理（那是"合"的问题，不是"域"的问题）。
        # 这条口径是既有的（test_dim_mark 也在守），语义层不越权改它。
        if out == "dimension" and len(re.findall(r"±", t)) >= 2:
            out = None
        # 含英文单词的（`Leave test specimens for 240` / `ber conditioned to 50±1P and`）
        # 是技术要求正文，不是标注 —— 里面的 `240`、`50±1` 会被当成尺寸。
        # 注：**根子上的闸在 kb.semantic._outside_boundary**（知识库只对制图符号负责，
        # 不认识的一律不解释）。这里是双保险，防的是语义层将来改回去。
        if out and re.search(r"[A-Za-z]{3,}", t):
            out = None
        # 日期/图号片段：以连接符结尾（`2025-11-`）说明被切断了，不该定域。
        if out and re.search(r"[-–—]\s*$", t):
            out = None
        # 孤立的材料条件（`(L)` / `(M)` / `(R)`）不映射：它要跟基准一起才是形位框，
        # 单独一个多半是表格里的列值（`最小实体` 那一格）。
        if out == "symbol" and re.fullmatch(r"\s*[（(]\s*[MLRml]\s*[)）]\s*", t):
            out = None
    except Exception:
        out = None
    _KB_DOMAIN_CACHE[t] = out
    return out


def domain_of(text):
    """读数所属域：dimension / quantity / symbol / text / other。

    只按**形态**分域，不判对错（判对错是 L4 的事）。

    2026-12-14：改成**先问知识库、再走正则**。原来纯正则，实测三类漏判：
      · `⊕0.2 A B(M) C(M)` → other（形位框整个没归域）
      · `▱0.5`             → other（平面度）
      · `3-∅2.6±0.1`       → other（带数量前缀的尺寸）
    这三类正好是知识库能认的。正则保留作兜底 —— 它不是没用，
    是覆盖面不如知识库（日期/图号/图幅比例这些形态判据知识库不管）。
    """
    t = text if isinstance(text, str) else ("" if text is None else str(text))
    t = t.strip()
    if not t:
        return "other"
    # 先跑形态正则拿"旧域"。
    # **强格式不交给语义层覆盖**：日期 `2026-08-17`、图号 `13201-0137-A`、
    # 比例 `SCALE 1:4` 这些是格式判据，知识库不管（也不该管）。
    # 实测不加这道闸，`2026-08-17` 会被讲成「带公差的尺寸」（`-08` 像负偏差）→ dimension。
    _old = None
    for name, pat in _DOMAIN_PATTERNS:
        if pat.match(t):
            _old = name
            break
    if _old is None:
        _old = "other"
    if _old not in ("other", "dimension"):
        return _old
    d = _kb_domain(t)
    if d:
        return d
    return _old


def contract_view(result, abstain_reasons=None):
    """把互证结果转成契约侧的可见字段（票型/置信/弃权原因，按域汇总）。

    弃权必须**带原因**进契约：`no_output`（没给字）/ `degenerate`（复读退化）/
    `truncated`（被上限砍断）/ `error`（引擎异常）。
    "弃权 ≠ 反对票"这条纪律，只有在契约里看得见原因时才真的成立。
    """
    reasons = abstain_reasons or {}
    by_domain = {}
    for it in result.get("items") or []:
        dom = it.get("domain") or domain_of(it.get("token", ""))
        b = by_domain.setdefault(dom, {"n": 0, "status": {}, "review_required": 0})
        b["n"] += 1
        b["status"][it.get("status")] = b["status"].get(it.get("status"), 0) + 1
        if it.get("review_required"):
            b["review_required"] += 1
    abstained = [{"engine": e, "reason": reasons.get(e, "no_output")}
                 for e in (result.get("abstained") or [])]
    return {
        "participating": list(result.get("participating") or []),
        "abstained": abstained,
        "no_evidence": bool(result.get("no_evidence")),
        "fail_closed": bool(result.get("no_evidence")),
        "by_domain": by_domain,
        "stats": result.get("stats") or {},
    }


def fuse(tokens_by_engine, expected_engines=None, enforce=True,
         ungrounded_policy="faithful", abstain_reasons=None, space=None):
    """三票互证主入口。

    tokens_by_engine: {"paddle_l1":[...], "hunyuan_l2":[...], "teleocr_l3":[...]}
    expected_engines: 应参与的引擎名单（默认取 tokens_by_engine 的键）
    enforce: True 时在结尾用 guards 断言（违规抛异常）
    ungrounded_policy:
        "faithful"（2026-12-07 起主链路默认，**实事求是**）：无位置锚的读数
            **原样逐条成项**，值一字不改；标 `coord_source="unlocated"`、
            `status=UNKNOWN`（坐标未知≠值未知，值仍完整保留在 token/votes）、
            `review_required=True`。**不产生任何 unverified 阴影区**。
            坐标是独立维度：无坐标不得作为拒绝/改写引擎数据的理由。
        "aggregate"（旧默认，仅兼容）：无锚读数按数值键聚合为 unverified 声明。
        "items"（旧行为）：全部逐条成项但不带坐标来源标记。

    abstain_reasons: {engine: "degenerate"/"truncated"/"no_output"/"error"}
        —— 弃权原因随结果走，`contract_view` 会原样带进契约（弃权≠反对票）。
    返回 {"items", "participating", "abstained", "no_evidence", "unverified", "stats",
          "contract"}
    """
    if not isinstance(tokens_by_engine, dict):
        raise TypeError("tokens_by_engine 必须是 dict[engine] = tokens")

    # ---- 单一坐标系闸门（硬）----
    # 聚簇按 IoU 比较 bbox，一旦有引擎自成一套坐标，比较就没有意义。
    # 所以只要声明了 space，带了 coord 的 token 必须与之一致，否则直接报错。
    if space:
        bad = []
        for _eng, _toks in tokens_by_engine.items():
            for _t in _toks or []:
                _cm = _t.get("coord") or {}
                if _cm.get("space") and _cm["space"] != space:
                    bad.append("%s@%s" % (_eng, _cm["space"]))
                    break
        if bad:
            raise ValueError("坐标空间不一致（全体系只认 %s）：%s" % (space, ", ".join(bad)))

    expected = list(expected_engines) if expected_engines else list(tokens_by_engine.keys())
    expected_n = len(expected)

    # 弃权 = 名单内但没给任何 token
    participating = [e for e in expected if tokens_by_engine.get(e)]
    abstained = [e for e in expected if not tokens_by_engine.get(e)]
    participating_n = len(participating)

    if participating_n == 0:
        # 全军覆没：fail-closed，绝不返回"空成功"。
        # 2026-12-07：每引擎仍须表态 → 为每家生成 UNKNOWN 项（值 unknown、
        # 原因如实记录），不再返回空 items（空 items = 静默拒绝所有引擎）。
        _unk = [{
            "token": "unknown", "status": STATUS_UNKNOWN,
            "bbox": [0.0, 0.0, 0.0, 0.0],
            "page": PAGE_BASE, "sources": [e], "votes": {e: "unknown"},
            "conf": None, "review_required": True,
            "coord": ({"space": space, "src": "unlocated", "level": "unlocated",
                       "flags": ["unlocated"]} if space else None),
            "coord_source": "unlocated",
            "note": "引擎无输出（%s）→ 显性 unknown 表态，不视为有值"
                    % (abstain_reasons.get(e) if isinstance(abstain_reasons, dict) else "no_output"),
        } for e in expected]
        _stats = {"n_items": len(_unk), "auto": 0, "accept": 0, "single": 0,
                  "conflict": 0, "low_conf": 0, "unknown_items": len(_unk)}
        return {"items": _unk, "participating": [], "abstained": list(expected),
                "no_evidence": True, "unverified": {},
                "stats": _stats,
                "contract": contract_view({"items": _unk, "abstained": list(expected),
                                           "no_evidence": True, "stats": _stats},
                                          abstain_reasons),
                "note": "所有引擎均无输出 → no_evidence（每引擎显性 unknown，不留空 items）"}

    # 分离"有位置锚"与"无位置锚"（后者是 VLM 未落地的读数）
    # 另有一类不进投票：`vote_scope="structure"`（L3 的技术要求/表格/标题栏）。
    # 依据 §M6：TeleOCR 的结构输出"不参与尺寸投票，单独进 text_requirement 与 bom_hint"。
    anchored = {}
    dangling = {}
    structural = []
    for e in participating:
        for t in tokens_by_engine[e]:
            if t.get("vote_scope") == "structure":
                structural.append((e, t))
                continue
            (anchored if _has_pos(t) else dangling).setdefault(e, []).append(t)
    for e in participating:
        anchored.setdefault(e, [])
        dangling.setdefault(e, [])

    clusters = _cluster(anchored)

    # ---- 值级参与（2026-12-07 用户铁律）----
    # 引擎读数是客观事实，业务层无权让它"旁观"。无坐标读数只是**没有位置**，
    # 不等于没有内容：若全页只有**一个**簇与它同值，就投进那一簇；
    # 同值多处（>1 簇）时不猜位置，仍如实留作 UNKNOWN（不为凑票而误挂）。
    if ungrounded_policy == "faithful" and clusters:
        def _k2(t):
            kk = normalize.loose_key(t or "")
            return kk if kk else normalize.compare_key(t or "")
        ckeys = []
        for c in clusters:
            ks = {_k2(tok.get("text", "")) for _e, tok in c["tokens"]}
            ckeys.append(ks)
        for eng, toks in list(dangling.items()):
            rest = []
            for t in toks:
                k = _k2(t.get("text", ""))
                hit = [i for i, ks in enumerate(ckeys) if k and k in ks]
                # 同一引擎不能在同一簇里投两票：votes 是 {engine: 值}，同键会互相覆盖
                # → 那等于把一条读数**吃掉**（健康度闸门实测抓到过 2 条丢失）。
                # 这种情况保持原样：留作 UNKNOWN，绝不覆盖。
                if len(hit) == 1 and not any(e == eng for e, _x in clusters[hit[0]]["tokens"]):
                    clusters[hit[0]]["tokens"].append((eng, t))
                    t["match"] = "value"
                    t["match_note"] = "无坐标，按全页唯一同值投进该簇"
                else:
                    rest.append(t)
            dangling[eng] = rest

    items = []
    for c in clusters:
        status, note, win_key, votes_map = _decide(c, participating_n, expected_n)

        # 代表性文本：取票数最多的那组的首个出现（确定性）
        rep_text = None
        best = None
        for eng, tok in c["tokens"]:
            k = normalize.compare_key(tok.get("text", ""))
            if win_key is None or k == win_key:
                if best is None:
                    rep_text = tok.get("text", "")
                    best = tok
        if rep_text is None:
            rep_text = c["tokens"][0][1].get("text", "")

        # 置信：仅 L1 提供，其它引擎不臆造
        conf = None
        for eng, tok in c["tokens"]:
            if eng == "paddle_l1" and tok.get("conf") is not None:
                conf = float(tok["conf"])
                break

        # 单侧公差一律升为待确认（可能漏了下偏差，数值语义会错）
        if rp.is_asymmetric_tolerance(rep_text):
            status = STATUS_ASYM
            note = "单侧公差（%s）：疑为上下叠写的非对称公差，下偏差需人工确认" % rep_text

        # 单源分流：形态不可信的碎片 → OCR_NOISE
        # 2026-12-07：OCR_NOISE 仍须占人工队列（不设阴影区）——
        # 引擎如实产出了读数，形态可疑不等于可以让人看不见。
        plaus = None
        if status == STATUS_SINGLE:
            plaus = rp.plausibility(rep_text)
            if not plaus["plausible"]:
                status = STATUS_NOISE
                note = "单源且形态不可信（%s）→ 记为 OCR 碎片，仍占人工队列" % plaus["reason"]

        # 低置信降级只对**单源**成立：多源一致时，L1 自评低不代表读数错——
        # 拿一家引擎的"自我怀疑"去否掉两家一致，是拿概率盖过证据（2026-12-07 实测：
        # 3/3 一致的项被拖成 LOW_CONF，白占人工）。
        # 有**独立第二源**一致时，不吃 L1 自评：拿一家引擎的自我怀疑去否掉两家一致，
        # 是用概率盖过证据（实测 `塑料`/`金属` 两项 L1+L2 完全一致，只因 L1 conf 0.63
        # 被降级成 LOW_CONF，白占人工位）。低置信只在**单源**时才有意义——而那已是 SINGLE。
        if status == STATUS_ACCEPT and conf is not None and conf < CONF_LOW \
                and len(votes_map) < 2:
            status = STATUS_LOW_CONF
            note = "%s，但 L1 置信 %.3f < %.2f（单源）" % (note, conf, CONF_LOW)

        page = c["tokens"][0][1].get("page", PAGE_BASE)
        # 坐标来源（单一坐标系契约，见 coord.py）：一个 item 可能由多家投票组成，
        # 记"最可信的那一家"的坐标来源：原生(pt_scaled/native/normalized)
        # > 借锚(borrowed) > 分区(region) > 无(unlocated)。
        _rank = {"pt_scaled": 0, "native": 0, "normalized": 0,
                 "borrowed": 1, "region": 2, "unlocated": 3}
        cmeta = None
        for _e, _t in c["tokens"]:
            _cm = _t.get("coord")
            if not _cm:
                continue
            if cmeta is None or _rank.get(_cm.get("src"), 9) < _rank.get(cmeta.get("src"), 9):
                cmeta = _cm
        # 位置第二档：无逐条框但有分区框（L3）时必须如实带出，
        # 否则契约里"这一条在哪个分区"就说不清（坐标系契约 §3）。
        creg = next((t[1].get("region") for t in c["tokens"] if t[1].get("region")), None)
        _box = (_union_bbox([t[1]["bbox"] for t in c["tokens"] if _has_pos(t[1])])
                if any(_has_pos(t[1]) for t in c["tokens"]) else [0.0, 0.0, 0.0, 0.0])
        # 档位按**簇的实况**重算：按值入簇的 token 自身无坐标，但整簇有框，
        # 沿用 token 的 level 会写成 unlocated 而 bbox 非零（契约闸门会拦，实测拦到过）
        if cmeta:
            cmeta = dict(cmeta)
            cmeta["level"] = ("item" if _box != [0.0, 0.0, 0.0, 0.0]
                              else ("region" if creg and creg.get("bbox") else "unlocated"))
        # 单源按域分级：**已放弃**（2026-12-09 实测），原因写在这里防止再犯：
        # 曾想把"文字类单源"直接放行以减人工，但 G1_FAIL_CLOSED 护栏拦下——
        # 同一位置两引擎读到**不同内容**的技术要求（`未注倒角为C1.5。` vs
        # `未注几何公差按GB/T`）会被判 SINGLE，若按域放行就等于静默放过"可能读错字"。
        # 减少人工的正道是**提升读数质量**（多引擎覆盖 / 几何佐证），不是放松护栏。
        # domain 仍算出来备用（下游域重判需要），但 review_required 保持原纪律。
        _dom = domain_of(rep_text)

        items.append({
            "token": rep_text,
            "status": status,
            "bbox": _box,
            "page": page,
            "coord": cmeta,
            "region": creg,
            "sources": sorted(votes_map.keys()),
            "votes": votes_map,
            "conf": conf,
            "review_required": status in (STATUS_SINGLE, STATUS_CONFLICT,
                                          STATUS_LOW_CONF, STATUS_SYMBOL, STATUS_ASYM,
                                          STATUS_NOISE),  # 2026-12-07: OCR 碎片也占人工队列，不留阴影
            "kind": (plaus["kind"] if plaus else None),
            "domain": _dom,
            "note": note,
            # 同引擎复读的原始读数（同一处、同一个值的重复输出）：保留可溯源，
            # 但不参与投票、不新增条目。健康度收录率会把它算作"已收录"。
            "repeats": c.get("repeats") or [],
            # 按格组装的原始碎片（谁把哪几段拼成了这条）：不上报就等于原文不可查，
            # 健康度也无法确认"这些读数没有丢"。
            "cell": next((t[1].get("cell") for t in c["tokens"] if t[1].get("cell")), None),
            "assembled_from": [af for _e, t in c["tokens"]
                               for af in (t.get("assembled_from") or [])],
        })

    # ---- 无位置锚的读数：按策略处理 ----
    # 2026-12-07 用户定调：值实事求是原样保留、坐标是独立维度、
    # 逻辑里不允许任何 unverified 阴影区 → 主链路走 faithful，逐条显性成项。
    unverified = {}
    if ungrounded_policy == "faithful":
        for eng, toks in dangling.items():
            for t in toks:
                val = t.get("text", "")
                items.append({
                    "token": val,
                    "status": STATUS_UNKNOWN,
                    "bbox": [0.0, 0.0, 0.0, 0.0],
                    "page": t.get("page", PAGE_BASE),
                    "sources": [eng],
                    "votes": {eng: val},
                    "conf": float(t["conf"]) if t.get("conf") is not None else None,
                    "review_required": True,
                    "coord": t.get("coord"),
                    "region": t.get("region"),
                    "coord_source": t.get("coord_source", "unlocated"),
                    "domain": domain_of(val),
                    "note": "值原样保留；坐标未知（独立维度），不拒绝该读数、不改写值",
                })
    elif ungrounded_policy == "aggregate" and any(dangling.values()):
        # 主结果里已有的键（用来判断哪些键是"真新读数"）
        present = {normalize.compare_key(it["token"]) for it in items}
        buckets = {}
        for eng, toks in dangling.items():
            for t in toks:
                k = normalize.compare_key(t.get("text", ""))
                b = buckets.setdefault(k, {"key": k, "count": 0,
                                           "engines": set(), "sample": t.get("text", "")})
                b["count"] += 1
                b["engines"].add(eng)
        for k, b in buckets.items():
            if k in present:
                # 已有位置验证的同类读数：多余次数只做记录，不另开人工项
                unverified[repr(k)] = {
                    "sample": b["sample"], "count": b["count"],
                    "engines": sorted(b["engines"]),
                    "reason": "该值已有位置验证的实例，其余为重复枚举（记录不丢弃）",
                    "alone": False,
                }
            else:
                # 主结果里完全没有 → 真·新读数，必须复核（不丢弃、不直采）
                unverified[repr(k)] = {
                    "sample": b["sample"], "count": b["count"],
                    "engines": sorted(b["engines"]),
                    "reason": "仅 VLM 读到且无位置锚，无法交叉验证",
                    "alone": True,
                }
    elif dangling and ungrounded_policy == "items":
        # 旧行为：全部逐条成项（噪声大，仅调试用）
        for eng, toks in dangling.items():
            for t in toks:
                items.append({
                    "token": t.get("text", ""),
                    "status": STATUS_SINGLE,
                    "bbox": [0.0, 0.0, 0.0, 0.0],
                    "page": t.get("page", PAGE_BASE),
                    "sources": [eng],
                    "votes": {eng: t.get("text", "")},
                    "conf": None,
                    "review_required": True,
                    "note": "无位置锚（未落地）",
                })

    # ---- 结构证据（L3）：进契约、可溯源，但不参与尺寸投票、不占人工队列 ----
    # P2-1（G68 汇总 #8/#9、#10/#11、#47/#48 同位置同值出两行实测）：
    # 结构证据若与已落地的投票项「同页 + 同值 + 位置重叠」，就不再单独成条，
    # 把证据并进那条的 struct_support——否则 380 条契约里 126 条 STRUCT 大半是重复行，
    # 分母被灌水，"无人值守率"失真。零丢弃纪律不破：证据挂在投票项上，仍可溯源。
    # 2026-12-09 修：_k3 原本定义在下面 C016 段（899 行），但 _dup_of 在这里就引用它，
    # Python 闭包在调用时才查绑定 → G68 有结构证据时必抛 NameError（M50 无 structural 未暴露）。
    # 统一口径的键，提到所有用到它的地方之前。
    def _k3(t):
        kk = normalize.loose_key(t or "")
        return kk if kk else normalize.compare_key(t or "")

    def _dup_of(val, t):
        k = _k3(val)
        pg = t.get("page", PAGE_BASE)
        bb = [float(v) for v in (t.get("bbox") or [0.0, 0.0, 0.0, 0.0])]
        for it in items:
            if it.get("page", PAGE_BASE) != pg:
                continue
            if it["status"] == STATUS_STRUCT or _k3(it["token"]) != k:
                continue
            if _has_pos(bb) and _has_pos(it["bbox"]) and not _near(bb, it["bbox"]):
                continue
            return it
        return None

    for eng, t in structural:
        val = (t.get("text") or "").strip()
        if not val:
            continue
        _dup = _dup_of(val, t)
        if _dup is not None:
            _dup.setdefault("struct_support_parts", []).append(eng)
            _dup["note"] = ((_dup.get("note") or "")
                            + "｜结构证据同值同位已并入（不重复成条:%s）" % eng).strip("｜")
            continue
        items.append({
            "token": val,
            "status": STATUS_STRUCT,
            "bbox": [float(v) for v in (t.get("bbox") or [0.0, 0.0, 0.0, 0.0])],
            "page": t.get("page", PAGE_BASE),
            "coord": t.get("coord"),
            "region": t.get("region"),
            "sources": [eng],
            "votes": {eng: val},
            "conf": None,
            "review_required": False,
            "domain": domain_of(val),
            "note": "L3 结构证据（技术要求/表格/标题栏）：按 §M6 不参与尺寸投票",
        })

    # ---- 结构证据独立佐证（R11 / C016）----
    # 单源项只说明"没别家读到**同一位置**"，不等于没人证实：
    # 同页 L3 结构证据（技术要求/表格/标题栏）读到同值，就是另一引擎的独立佐证。
    # 实测占比很高（H67A 33/79、H66A 26/86），且都是"值相同、来源不同"，
    # 消掉这类人工不降低可信度（用户 2026-12-07：R5 仍会把明细行列给人工审批）。
    # ⚠ P0-4（2026-12-09，G68 汇总 #10 `26111`、#16 `23192`、#26 `1`、#33 `0` 实测）：
    #   旧实现只比 `loose_key`，**不比页、不比位置、不比域**——标题栏/明细栏里的
    #   零件号截断值、序号列里的 `0`/`1`/`2` 只要同值，就把图形区单源读数直接盖成 ACCEPT。
    #   现在三条同时满足才认：① 同页 ② 位置重叠（有框的必须 _near）
    #   ③ 域相符（尺寸/公差/形位/基准只对结构证据里的同域项；标题栏 kv/label 不得佐证尺寸）。
    #   拦下的不静默丢：留 `struct_support="C016_REJECTED_<原因>"`，照旧进人工队列。
    _C016_DOMAINS = {"dimension", "tolerance", "form_tol", "datum", "range"}

    def _struct_usable(sit):
        """P1 收紧：结构证据得"真能当佐证"——同域、有位置、不是图号截断。"""
        tk = (sit.get("token") or "").strip()
        if (sit.get("domain") or domain_of(tk)) not in _C016_DOMAINS:
            return False
        # 图号截断位（26111 / 23192 这类 4 位以上纯数字）不是尺寸，不能给尺寸佐证
        if re.fullmatch(r"\d{4,}", tk):
            return False
        # P2 C016（2026-12-09 新基线重做）：`26111A00262-01` / `26111A00262` 这类
        # 字母夹在数字中间的零件号截断，以及 5 位以上连号，都不许给尺寸佐证。只多拦不放行。
        try:
            import p2_hardspots as _p2
            if _p2.is_part_number_token(tk):
                return False
        except Exception:
            pass
        return bool(sit.get("bbox")) and _has_pos(sit)

    _struct_by_key = {}
    for it in items:
        if it["status"] == STATUS_STRUCT and _struct_usable(it):
            _struct_by_key.setdefault((it.get("page", PAGE_BASE), _k3(it["token"])), []).append(it)
    for it in items:
        if it["status"] != STATUS_SINGLE:
            continue
        _cands = _struct_by_key.get((it.get("page", PAGE_BASE), _k3(it["token"])), [])
        _hit = None
        _why = None
        for sit in _cands:
            sd = sit.get("domain") or domain_of(sit["token"])
            dd = it.get("domain") or domain_of(it["token"])
            if dd in _C016_DOMAINS:
                if sd not in _C016_DOMAINS:
                    _why = "DOMAIN_MISMATCH:%s" % (sd or "none")
                    continue
            # 位置：两边都有框就必须重叠；单边无框（unlocated/region）不足以为据
            if _has_pos(sit) and _has_pos(it):
                if not _near(it["bbox"], sit["bbox"]):
                    _why = "POS_FAR"
                    continue
            else:
                _why = _why or "NO_POS"
                continue
            _hit = sit
            break
        if _hit is None:
            if _cands:
                it["struct_support"] = "C016_REJECTED_%s" % (_why or "NO_POS")
            continue
        it["status"] = STATUS_ACCEPT
        it["review_required"] = False
        it["struct_support"] = "C016"
        it["resolved_by"] = "C016_STRUCT_CORROBORATION"
        it["note"] = ((it.get("note") or "")
                      + "｜结构证据同值佐证（同页+同域+位置重叠，L3 独立通道）").strip("｜")

    # ---- 片段佐证（R11 的片段形态）----
    # L3 常把整条 NOTE 读全（`5.表面不可脏污、破损,不可缺料、弯曲、变形。`），
    # 而 L1 只读到其中一段（`缺料、弯曲、变形。`）。等值匹配抓不到这种，
    # 但"片段整串出现在结构证据里"同样是**另一引擎的独立佐证**。
    # 只对**含 ≥4 个汉字**的文本生效：`M` ⊂ `EVA+3M9080胶` 那种字母巧合必须排除。
    _han4 = re.compile(r"[\u4e00-\u9fa5]")
    _struct_txt = [(re.sub(r"\s+", "", it["token"]), it) for it in items
                   if it["status"] == STATUS_STRUCT]
    for it in items:
        if it["status"] not in (STATUS_SINGLE, STATUS_NOISE):
            continue
        t = re.sub(r"\s+", "", it["token"])
        if len(_han4.findall(t)) < 4:
            continue
        for st, sit in _struct_txt:
            if not st or t not in st or st == t:
                continue
            # 位置必须重叠：避免拿另一处（另一张表/另一页）的同类短语凑佐证
            if not (_has_pos(sit) and _has_pos(it) and _near(it["bbox"], sit["bbox"])):
                continue
            it["status"] = STATUS_ACCEPT
            it["review_required"] = False
            it["struct_support"] = "C016"
            it["resolved_by"] = "C016_STRUCT_CORROBORATION"
            it["note"] = ((it.get("note") or "")
                          + "｜结构证据片段佐证（L3 读全、本条是其片段）").strip("｜")
            break

    # 确定性排序：同一输入必得同一输出
    items.sort(key=lambda it: (it["page"], round(it["bbox"][1], 1),
                               round(it["bbox"][0], 1), it["token"]))

    stats = {
        "n_items": len(items),
        "auto": sum(1 for i in items if i["status"] == STATUS_AUTO),
        "accept": sum(1 for i in items if i["status"] == STATUS_ACCEPT),
        "single": sum(1 for i in items if i["status"] == STATUS_SINGLE),
        "conflict": sum(1 for i in items if i["status"] == STATUS_CONFLICT),
        "low_conf": sum(1 for i in items if i["status"] == STATUS_LOW_CONF),
        "symbol_suspect": sum(1 for i in items if i["status"] == STATUS_SYMBOL),
        "ocr_noise": sum(1 for i in items if i["status"] == STATUS_NOISE),
        "asym_tolerance": sum(1 for i in items if i["status"] == STATUS_ASYM),
        "participating": participating_n,
        "abstained": len(abstained),
        "unverified_keys": len(unverified),
        "unverified_alone": sum(1 for u in unverified.values() if u["alone"]),
        "unverified_claims": sum(u["count"] for u in unverified.values()),
        "unknown_items": sum(1 for i in items if i.get("status") == STATUS_UNKNOWN),
    }

    result = {"items": items, "participating": participating,
              "abstained": abstained, "no_evidence": False,
              "unverified": unverified, "stats": stats}
    # 契约侧可见的汇总（票型/弃权原因/分域）：弃权≠反对票，必须有据可查
    result["contract"] = contract_view(result, abstain_reasons)

    if enforce:
        # 纪律代码化：可疑项必须复核、单源不得丢弃
        guards.assert_fail_closed(items)
        guards.assert_single_not_dropped(items)

    return result


def recount(items, base_stats=None):
    """按 items 重新统计所有状态计数（防止"某处改了状态忘了同步统计"）。

    这是实测踩到的 bug：高倍仲裁把项升为 ACCEPT_ZOOM 后，asym_tolerance 仍显示旧值，
    契约(2) 与 stats(1) 不一致。统一走这里，杜绝漂移。
    """
    st = dict(base_stats or {})
    st["n_items"] = len(items)
    st["auto"] = sum(1 for i in items if i["status"] == STATUS_AUTO)
    st["accept"] = sum(1 for i in items if i["status"] == STATUS_ACCEPT)
    st["single"] = sum(1 for i in items if i["status"] == STATUS_SINGLE)
    st["conflict"] = sum(1 for i in items if i["status"] == STATUS_CONFLICT)
    st["low_conf"] = sum(1 for i in items if i["status"] == STATUS_LOW_CONF)
    st["symbol_suspect"] = sum(1 for i in items if i["status"] == STATUS_SYMBOL)
    st["ocr_noise"] = sum(1 for i in items if i["status"] == STATUS_NOISE)
    st["asym_tolerance"] = sum(1 for i in items if i["status"] == STATUS_ASYM)
    st["accept_zoom"] = sum(1 for i in items if i["status"] == "ACCEPT_ZOOM")
    return st


def review_queue(result):
    """从融合结果导出人工复核队列（只含有 review_required 的项）。"""
    return [it for it in result["items"] if it["review_required"]]


def report(result):
    """双口径报告（G4：捕获率与无人值守率必须并列）。"""
    # 以 items 为准重算，杜绝 stats 与 items 不一致（实测踩过）
    result["stats"] = recount(result["items"], result.get("stats"))
    n = result["stats"]["n_items"]
    reviewed = len(review_queue(result))
    unc = result["stats"].get("unverified_alone", 0)   # 仅VLM读到、无锚、真需复核的键数
    review_total = reviewed + unc
    captured = n                                   # 捕获率：所有读到的都保留（零漏读）
    unattended = n - reviewed                      # 无人值守：不需要人工的
    return {
        "n_items": n,
        "capture_rate": 1.0 if n >= 0 else 0.0,    # 捕获口径：不丢弃任何读到项
        "unattended_rate": round(unattended / n, 4) if n else 0.0,
        "review_count": reviewed,
        "review_count_total": review_total,        # 含仅VLM读到的独立键
        "unverified_claims": result["stats"].get("unverified_claims", 0),
        "stats": result["stats"],
    }
