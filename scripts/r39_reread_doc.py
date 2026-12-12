# -*- coding: utf-8 -*-
"""把 r39 聚焦重读结果写成文档（含截图相对路径）。

放在 `docs/03-剩余问题详查/03-待人工90条/探测-聚焦重读.md`。
截图拷到 `.../img-重读/`，用相对路径引用。

## 判定等级（从严到松）

| 等级 | 含义 |
|---|---|
| 完全一致 | 归一化后与交付读数完全相同 |
| 包含 | 交付读数是引擎输出的一段（引擎多读了邻居） |
| 数字全等 | 数字序列完全相同（引擎丢了 Ø/± 这类符号） |
| 数字子串 | 交付读数的数字是引擎输出的子串（弱证据） |
| 不符 | 引擎读到的是别的内容 |
| 无输出 | 引擎说图上没有字（crop 位置可疑） |
"""
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "tmp", "r39_reread.json")
CROPS = os.path.join(ROOT, "tmp", "r39_crops")
DST_DIR = os.path.join(ROOT, "docs", "03-剩余问题详查", "03-待人工90条")
IMG = os.path.join(DST_DIR, "img-重读")
DOC = os.path.join(DST_DIR, "探测-聚焦重读.md")

RANK = {"完全一致": 5, "包含": 4, "数字全等": 3, "数字子串": 2, "不符": 1, "无输出": 0}


def digs(s):
    return re.sub(r"\D", "", s or "")


def nz(s):
    s = (s or "").strip().replace("（", "(").replace("）", ")")
    s = s.replace("∅", "Ø").replace("φ", "Ø").replace("Φ", "Ø")
    return re.sub(r"\s+", "", s)


def level(token, text):
    t, n = nz(token), nz(text)
    dt, dn = digs(token), digs(text)
    if not n:
        return "无输出"
    if n == t:
        return "完全一致"
    if t and t in n:
        return "包含"
    if dt and dt == dn:
        return "数字全等"
    if dt and dt in dn:
        return "数字子串"
    return "不符"


def esc(s):
    return (s or "").replace("|", "\\|").replace("\n", " ")


def main():
    import annot_grammar as AG
    import output_contract as OC

    rows = json.load(open(SRC, encoding="utf-8"))
    os.makedirs(IMG, exist_ok=True)

    for r in rows:
        src = r.get("crop")
        dst = os.path.join(IMG, "%s.png" % r["id"])
        if src and os.path.exists(src):
            shutil.copy2(src, dst)
            r["_img"] = "img-重读/%s.png" % r["id"]
        else:
            r["_img"] = None
        for eng in ("hunyuan_l2", "qwen_l2b"):
            v = (r.get("reread") or {}).get(eng) or {}
            v["level"] = level(r["token"], v.get("text"))
            r.setdefault("reread", {})[eng] = v
        r["_best"] = max(RANK[(r["reread"][e]["level"])] for e in ("hunyuan_l2", "qwen_l2b"))
        # 形态校验：引擎读数一致 ≠ 这条读数形态合法
        pr = AG.parse(r["token"])
        ok, why = (AG.legal(pr) if pr.get("ok") else (False, "parse_fail"))
        dm = OC.parse_dimension(r["token"])
        r["_legal"] = ok
        r["_legal_why"] = why
        r["_mode"] = dm.get("mode")

    def grp(r):
        """A=强确认；B=弱确认；C=不符；D=无输出。

        短读数必须降级：`10`/`1`/`2` 这类 token 用「包含」判定必然误报
        （`10` 在任意文本里都能找到）。所以只有 len(normalized)>=3 才算强确认；
        长度不足时即便等级是「包含/数字全等」，也只能算弱证据。
        """
        lv = [r["reread"][e]["level"] for e in ("hunyuan_l2", "qwen_l2b")]
        short = len(nz(r["token"])) < 3
        # 一律要求长度≥3：短读数会撞归一化巧合
        # 实测 `I0070` 交付 `11`，qwen 读 `1 1`（两个分开的 1），去空格后正好等于 `11`
        if not short and any(x in ("完全一致", "包含", "数字全等") for x in lv):
            return "A"
        if any(x in ("包含", "数字全等", "数字子串") for x in lv):
            return "B"
        return "C" if "不符" in lv else "D"

    for r in rows:
        r["_g"] = grp(r)
    A = [r for r in rows if r["_g"] == "A"]
    B = [r for r in rows if r["_g"] == "B"]
    C = [r for r in rows if r["_g"] == "C"]
    D = [r for r in rows if r["_g"] == "D"]

    L = []
    L.append("# 探测 · 对 90 条待人工做 VLM 聚焦重读")
    L.append("")
    L.append("> 目的：验证「待人工是不是引擎读不出来」。做法是把每条**单独裁小图**（紧凑、不旋转），")
    L.append("> 用本地引擎重读一遍，再和交付读数对照。**这是 r14 的正确姿势**——")
    L.append("> 当初 M50 的 Ø 被吞，根因不是模型能力，而是链路把整页切成大 zone 一次喂（D-13/D-16）。")
    L.append("")
    L.append("## 一、方法与纪律")
    L.append("")
    L.append("| 项 | 值 | 依据 |")
    L.append("|---|---|---|")
    L.append("| 裁剪 | bbox 外扩 **60px** | 太紧会切掉相邻的 ± / Ø |")
    L.append("| 缩放 | **×4**（300dpi 基准） | 小字高约 12px，放大后可达 |")
    L.append("| 旋转 | **不旋转** | r14 实测：旋转会让引擎读错；转正只给人看 |")
    L.append("| prompt | `图中写了什么字和符号？照抄，一行写完。` | D-03：列举字段会被原样抄回（实测两次） |")
    L.append("| 引擎 | `hunyuan_l2`（数值主票+符号）、`qwen_l2b`（符号补齐票） | 不跑 `paddle_l1`——它正是吞串的那一路 |")
    L.append("")
    L.append("**判定等级**（从严到松）：`完全一致` > `包含`（引擎多读了邻居）> `数字全等`（丢了 Ø/±）> `数字子串`（弱证据）> `不符` > `无输出`。")
    L.append("")
    L.append("## 二、总览")
    L.append("")
    L.append("| 结论 | 条数 | 含义 |")
    L.append("|---|---:|---|")
    L.append("| **A 引擎确认了交付读数** | **%d** | 等级≥包含 **且** 读数归一化长度≥3 |" % len(A))
    L.append("| B 弱确认 | %d | 数字子串相符；**或**读数太短（`1`/`2`/`10`/`11`）——短串会撞归一化巧合 |" % len(B))
    L.append("| C 引擎读到的是别的内容 | %d | **最该看的一批**：可能是交付读数错，也可能引擎读成了邻居 |" % len(C))
    L.append("| D 引擎说没字 | %d | crop 很可能框错位置（bbox 不准） |" % len(D))
    L.append("")
    L.append("**由此可以回答那个问题**：这 %d 条里 **%d 条（%.0f%%）引擎是能读出来并与交付读数一致的**。"
             % (len(rows), len(A), 100.0 * len(A) / max(1, len(rows))))
    L.append("所以「待人工」的主体不是识别能力不足，而是**同一处被两家读出不同内容、或只有一家出声**，")
    L.append("导致链路不敢定——这与 r39 前面探针的结论一致。")
    L.append("")

    def sub_c(r):
        """C 组细分：交付错 / 位置可疑 / 框过大 / 其他"""
        t = ((r["reread"].get("hunyuan_l2") or {}).get("text") or "") + " " + \
            ((r["reread"].get("qwen_l2b") or {}).get("text") or "")
        if re.search(r"没有(写)?任何?字|没有文字|空白|只有一行", t):
            return "位置可疑"
        if t.count("±") >= 2 or len(t) > 60:
            return "框过大"
        return "可能读错"

    def table(title, note, group):
        L.append("## %s" % title)
        L.append("")
        L.append(note)
        L.append("")
        L.append("| # | 需求 | 条目 | 交付读数 | hunyuan 重读 | qwen 重读 | 等级 | 形态合法 | 细分 | 截图 |")
        L.append("|---:|---|---|---|---|---|---|---|---|---|")
        for i, r in enumerate(group, 1):
            h = r["reread"]["hunyuan_l2"]; q = r["reread"]["qwen_l2b"]
            L.append("| %d | %s | `%s` | `%s` | %s | %s | %s | %s | %s | %s |" % (
                i, r["dem"], r["id"], esc(r["token"]),
                esc(h.get("text"))[:70] or "—", esc(q.get("text"))[:70] or "—",
                max([h["level"], q["level"]], key=lambda x: RANK[x]),
                "✅" if r["_legal"] else ("❌ " + esc(r["_legal_why"])[:22]),
                sub_c(r),
                ("![](%s)" % r["_img"]) if r["_img"] else "—"))
        L.append("")

    nl = sum(1 for r in A if not r["_legal"])
    table("三、A 组：引擎读数与交付读数一致（%d 条，其中 %d 条形态非法）" % (len(A), nl),
          "这一批进待人工的原因是「只有一家读到 / 两家不一致」，而现在第二家（甚至第三家）"
          "在聚焦重读下读出了同样的内容 —— **说明引擎读得出来，是链路不敢定**。\n\n"
          "但请注意：**「读数一致」不等于「读数正确」**。表里「形态合法」列为 ❌ 的，"
          "是引擎也读成了同一个怪串（如 `210.8O`、`615+0.30`）—— 这类即使两家一致，"
          "形态上也不是一条合法尺寸，需要人确认原文，不能直接放行。", A)
    table("四、B 组：弱确认（%d 条）" % len(B),
          "两种原因：① 只有数字子串相符、符号差得多；② **读数太短**（`1`/`2`/`10`/`11`）。\n\n"
          "短串为什么不能自动确认：实测 `I0070` 交付 `11`，qwen 重读输出 `1 1`（两个分开的 1），"
          "去掉空格后正好等于 `11` —— 这是巧合，不是识别。同理 `10` 在 `A2/010` 里也「能匹配上」。\n\n"
          "这一组请人扫截图确认，不要当作已验证。", B)
    from collections import Counter as _C
    cs = _C(sub_c(r) for r in C)
    table("五、C 组：引擎读到别的内容（%d 条）—— 最该优先核" % len(C),
          "细分计数：%s\n\n"
          "- **可能读错**：引擎读到的内容与交付读数不同，且像个正常读数 → 优先怀疑**交付错了**\n"
          "- **位置可疑**：引擎说图上没字 / 只有线条 → **bbox 位置不对**（r29 同类），不是图空白\n"
          "- **框过大**：引擎把整张表或整列公差都读出来了 → **bbox 框住了一整块**，不是单条标注\n\n"
          "**必须看图判断**，截图就是给这个用的。"
          % ("、".join("%s %d" % (k, v) for k, v in cs.most_common())), C)
    table("六、D 组：引擎说图上没有字（%d 条）" % len(D),
          "优先怀疑 **bbox 位置不准**（r29 实测同类），而不是图真的空白。", D)

    L.append("## 七、局限（必须写清）")
    L.append("")
    L.append("1. **裁剪带进了邻居**：pad 60 是为了不切掉 ±/Ø，代价是引擎常把相邻标注一起读出来，")
    L.append("   所以「包含」和「数字子串」不等于干净确认——截图请以目标位置为准。")
    L.append("2. **本次重读没有做「紧裁剪」第二轮**：若要把 A 组当定论，还应补一轮 pad≈10 的紧裁剪复核。")
    L.append("3. **不旋转**：所以竖排条目在截图里是横躺的，那是引擎实际看到的图，不是排版错误。")
    L.append("4. 本次结论**只用于判断「引擎能不能读」**，未改动任何契约、未影响交付。")
    L.append("")

    with open(DOC, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("写出 %s" % os.path.relpath(DOC, ROOT))
    print("A %d / B %d / C %d / D %d（共 %d）" % (len(A), len(B), len(C), len(D), len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
