# -*- coding: utf-8 -*-
"""待人工核查包 v2：按「语义单元重读」的结果重新分组。

## 为什么要重做

用户 2026-12-14：「如果按语义单元取范围、完整截图，我们的 VLM 一定可以读出来……
你不要拆得七零八落。我感觉能解决不少问题，我们一点点的缩小范围，优化你逻辑。」

86 条用 qwen 跑了 A（紧裁剪 bbox+20）与 B（本条∪邻居+40）两版，实测：
  · B 比 A 多读出邻居内容 29 条
  · `650.6±0.4` 与 `1` 这一对，B 都读成 `1650.6±0.4` —— **同一条标注被切成两条**

所以 v2 不再是「86 条平铺」，而是按**能否用新逻辑收口**分四类：

  A_读数印证    B 读出的内容包含契约的数字（可作为"这条没读错"的依据，不是自动放行）
  B_多条同一处  B 读数与另一条完全相同 + 位置相邻 → 同一条标注的碎片，需合并
  C_读不出      B 也是"没有文字" → bbox 定位偏或图上真没有
  D_需判断      其余：B 读到了东西，但与契约对不上

## 判据收紧（踩过的坑）

第一版只判「B 含契约数字」，结果 `20` 被 `2026.10.20`（日期）印证、
`6dmmediately` 被整段英文印证 —— 假阳性。
现在要求：契约 token 是**尺寸形态**（≤20 字符、数字开头或带公差）、
B 读数**≤30 字符**（长文本说明读的是段落不是标注）。

用法：
  python scripts/make_review_pack_v2.py
"""
import csv
import glob
import json
import os
import re
import shutil
import sys

ROOT = r"D:/work/projects/req-parser"
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import make_review_pack as V1   # 复用渲染/邻居/投票表等已验证的函数

DEMAND_ROOT = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
OUT = os.path.join(ROOT, "docs", "03-核查", "待人工86_2026-12-14")
REREAD = os.path.join(ROOT, "docs", "04-国标知识库", "tables", "reread_semantic.json")

CATS = [
    ("A_读数印证", "B（语义单元）读出的内容包含契约的数字，可作为「这条读数没读错」的核对依据"),
    ("B_多条同一处", "B 读数与另一条完全相同且位置相邻 —— 同一条标注被切成多条，需合并"),
    ("C_读不出", "B 也是「没有文字」—— bbox 定位偏了，或图上确实没有内容"),
    ("D_需判断", "B 读到了东西，但与契约对不上，需要人看图定"),
]

NOPAT = re.compile(r"没有文字|无文字|图中没有|无任何|没有内容")
DIMLIKE = re.compile(r"^[\d(（φΦØ∅Rr±+\-.~ ]{1,20}$")


def nums(s):
    return re.findall(r"\d+(?:\.\d+)?", s or "")


def has_sub(seq, sub):
    if not sub:
        return False
    n = len(sub)
    return any(seq[i:i + n] == sub for i in range(len(seq) - n + 1))


def norm_b(s):
    t = (s or "").strip()
    t = re.sub(r"[\s,，。、；;:：]", "", t)
    for a in ("φ", "Φ", "∅", "⌀"):
        t = t.replace(a, "Ø")
    return t


def classify(tok, A, B, dup_peers):
    """返回 (类别, 依据文字)。判据全部可计算，不猜图。"""
    if not B or NOPAT.search(B):
        return "C_读不出", "语义单元重读也是「没有文字」"
    if dup_peers:
        return "B_多条同一处", "与 %s 的语义单元读数完全相同（%s）" % (
            "、".join(dup_peers), B[:36])
    # 收紧：只对"尺寸形态"的 token 判印证，且 B 不能是长文本
    if not DIMLIKE.match((tok or "").strip()):
        return "D_需判断", "契约 token 不是尺寸形态（文字/碎片），B 读出：%s" % B[:36]
    if len(B) > 30:
        return "D_需判断", "B 读的是整段文字（%d 字符），不是单条标注" % len(B)
    if has_sub(nums(B), nums(tok)):
        return "A_读数印证", "B 读数含契约数字：%s" % B[:36]
    return "D_需判断", "B 读到「%s」，与契约数字不符" % B[:36]


def main():
    src_rows = {r["idx"]: r for r in json.load(open(REREAD, encoding="utf-8"))["rows"]}
    contracts = V1.load_contracts()

    # 把 (需求, item) 按 reread 的顺序对齐：reread 的 idx 就是遍历顺序
    flat = []
    for req, ctr, doc in contracts:
        items = doc.get("items") or []
        for it in doc.get("review_queue") or []:
            flat.append((req, ctr, doc, it, items))
    if len(flat) != len(src_rows):
        print("⚠ reread 条数 %d 与契约 %d 不一致，按最小长度对齐" % (len(src_rows), len(flat)))
    n = min(len(flat), len(src_rows))

    # 1) 先分组：同一需求内，B 读数归一后相同 → 同一处
    bykey = {}
    for i in range(n):
        r = src_rows.get(i) or {}
        b = r.get("B") or ""
        if b and not NOPAT.search(b):
            bykey.setdefault((flat[i][0], norm_b(b)), []).append(i)

    groups = []      # [(head_idx, [member_idx...], cat, why)]
    used = set()
    for i in range(n):
        if i in used:
            continue
        r = src_rows.get(i) or {}
        req = flat[i][0]
        b = r.get("B") or ""
        peers = []
        members = [i]
        if b and not NOPAT.search(b):
            k = (req, norm_b(b))
            same = [j for j in bykey.get(k, []) if j != i]
            if same:
                peers = [flat[j][3].get("id") for j in same]
                members = [i] + same
        tok = flat[i][3].get("token") or ""
        cat, why = classify(tok, r.get("A") or "", b, peers)
        for m in members:
            used.add(m)
        groups.append((i, members, cat, why))

    print("86 条 → %d 组" % len(groups))
    from collections import Counter
    cnt = Counter(g[2] for g in groups)
    for k, _d in CATS:
        print("  %-14s %d 组" % (k, cnt[k]))

    # 2) 输出
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT, exist_ok=True)
    for k, _d in CATS:
        os.makedirs(os.path.join(OUT, k), exist_ok=True)
    src_root = os.path.join(OUT, "源文件")
    os.makedirs(src_root, exist_ok=True)

    # tag 只在「同一需求有多份契约」时才加（G68 有 L-1/L-2）。
    # 第一版统计的是**待人工条目数**，导致单契约需求也被加 tag，
    # 目录名尾巴变成 `阳帘`（契约名最后两字），既难看又无意义。
    from collections import Counter as C2
    _ctrs = C2((r, c) for r, c, _, _, _ in flat)
    req_cnt = C2()
    for (r, c) in _ctrs:
        req_cnt[r] += 1
    def ctr_tag(req, ctr):
        if req_cnt[req] <= 1:
            return ""
        m = re.search(r"-L-(\d+)$", os.path.basename(ctr))
        if m:
            return "L%s" % m.group(1)
        m2 = re.search(r"页_(\d+)$", os.path.basename(ctr))
        if m2:
            return "P%s" % m2.group(1)
        return os.path.basename(ctr)[-2:]

    rows = []
    copied = {}
    for head, members, cat, why in groups:
        req, ctr, doc, it, items = flat[head]
        b = it.get("bbox") or [0, 0, 0, 0]
        nb = V1.neighbors(items, b, exclude_id=it.get("id"))
        src = V1.find_source(req, ctr)
        src_rel = "（无原始图）"
        if src:
            dd = os.path.join(src_root, req)
            os.makedirs(dd, exist_ok=True)
            dst = os.path.join(dd, os.path.basename(src))
            if dst not in copied:
                shutil.copy2(src, dst)
                copied[dst] = True
            src_rel = os.path.relpath(dst, OUT).replace("\\", "/")

        # 组内联合 bbox（合并组要框住所有成员）
        boxes = [flat[m][3].get("bbox") for m in members]
        unit = V1.union_bbox([b] + boxes) or b
        tg = ctr_tag(req, ctr)
        ids = "+".join(flat[m][3].get("id") for m in members)
        name = "%s_%s%s" % (V1.SHORT.get(req, req.replace(" ", "")),
                            (tg + "_") if tg else "", ids)
        idir = os.path.join(OUT, cat, name)
        os.makedirs(idir, exist_ok=True)

        page_size = (3507, 2480)
        c0 = (items[0].get("coord") or {}) if items else {}
        page_size = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))

        ok = False
        if src and unit != [0, 0, 0, 0]:
            ok |= V1.render_page_with_box(src, it.get("page") or 1, unit,
                                          os.path.join(idir, "00_位置.jpg"), page_size)
            ok |= V1.render(src, it.get("page") or 1, b, os.path.join(idir, "01_裁剪.png"),
                            pad_px=20, dpi=300, page_size=page_size)
            ok |= V1.render(src, it.get("page") or 1, b, os.path.join(idir, "02_放大.png"),
                            pad_px=10, dpi=900, page_size=page_size)
            ok |= V1.render_semantic(src, it.get("page") or 1, b, nb,
                                     os.path.join(idir, "03_上下文.png"),
                                     page_size, pad=60, dpi=300, max_nb=3)
            # 04：组内所有成员的联合特写（合并组的关键证据 —— 一张图看全）
            ok |= V1.render_semantic(src, it.get("page") or 1, unit, [],
                                     os.path.join(idir, "04_语义单元.png"),
                                     page_size, pad=40, dpi=600, max_nb=0)

        # 说明.md
        L = []
        if len(members) > 1:
            L.append("# %s · %s（**%d 条合并为 1 组**）" % (req, ids, len(members)))
        else:
            L.append("# %s · %s · `%s`" % (req, ids, it.get("token")))
        L.append("")
        L.append("> 分组依据：**%s**" % why)
        L.append("")
        L.append("## 1. 看图")
        L.append("")
        L.append("| 文件 | 看什么 |")
        L.append("|---|---|")
        L.append("| `00_位置.jpg` | 整页 + 红框（合并组框的是全组范围） |")
        L.append("| `01_裁剪.png` | 主条目原样（300dpi） |")
        L.append("| `02_放大.png` | 3 倍放大，看清笔画 |")
        L.append("| `03_上下文.png` | 语义上下文：本条 + 周围最多 3 条，红框=本条 蓝框=邻居 |")
        L.append("| `04_语义单元.png` | **组内全部条目的联合特写（600dpi）—— 合并组主要看这张** |")
        L.append("")
        L.append("位置：%s ｜ 原始像素框 `%s`" % (V1.fmt_mm(unit), unit))
        L.append("原始文件：`%s`" % src_rel)
        L.append("")
        L.append("## 2. 语义单元重读（qwen_l2b）")
        L.append("")
        L.append("| # | ID | 契约 token | A 紧裁剪读数 | B 语义单元读数 |")
        L.append("|---|---|---|---|---|")
        for m in members:
            r = src_rows.get(m) or {}
            L.append("| %d | %s | `%s` | %s | **%s** |" % (
                m, flat[m][3].get("id"), flat[m][3].get("token"),
                str(r.get("A") or "")[:40].replace("|", "\\|"),
                str(r.get("B") or "")[:60].replace("|", "\\|")))
        L.append("")
        L.append("> A = `bbox + 20px`（原来那套）；B = `本条 ∪ 邻居 + 40px`（新逻辑）。")
        L.append("> 两版喂同一个引擎、同一个 prompt（`%s`）。" % "图中写了什么字和符号？照抄，一行写完。")
        L.append("")
        L.append("## 3. 契约原值")
        L.append("")
        for m in members:
            L.append("**%s** `%s`" % (flat[m][3].get("id"), flat[m][3].get("token")))
            L.append("")
            L.append("```json")
            L.append(json.dumps(flat[m][3].get("dimension"), ensure_ascii=False, indent=1))
            L.append("```")
            L.append("")
            L.append("为什么进待人工：> %s" % (flat[m][3].get("note") or "—").replace("\n", " "))
            L.append("")
        L.append("## 4. 各家引擎读的结果（原契约）")
        L.append("")
        L += V1.votes_table(it)
        L.append("")
        L.append("## 5. 看图时注意")
        L.append("")
        for h in V1.hints(it):
            L.append("- %s" % h)
        L.append("")
        open(os.path.join(idir, "说明.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

        rows.append({
            "类别": cat, "需求": req, "ID": ids, "组内条数": len(members),
            "契约token": it.get("token"),
            "B语义单元读数": (src_rows.get(head) or {}).get("B") or "",
            "分组依据": why,
            "子目录": "%s/%s" % (cat, name),
            "有图": "有" if ok else "无",
        })

    with open(os.path.join(OUT, "总览.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    # README
    L = []
    L.append("# 待人工核查包 v2 · 86 条 → %d 组" % len(groups))
    L.append("")
    L.append("> 2026-12-14 重做。上一版把 86 条平铺，这一版按「语义单元重读能不能收口」分组。")
    L.append("")
    L.append("## 为什么重做")
    L.append("")
    L.append("上一版的上下文用固定 ±150px，把 `▽1 650.6±0.4` 拆成了两张图（`1` 一张、公差被切掉）。")
    L.append("用语义单元（本条 ∪ 邻居）重读后，qwen 一次读出 `1650.6±0.4` —— **这两条其实是同一条标注**。")
    L.append("")
    L.append("## 分组")
    L.append("")
    L.append("| 目录 | 组数 | 含义 | 你要做什么 |")
    L.append("|---|---:|---|---|")
    todo = {"A_读数印证": "看一眼确认数值即可", "B_多条同一处": "确认是同一处 → 合并",
            "C_读不出": "看图判断此处到底有没有内容", "D_需判断": "看图定值"}
    for k, d in CATS:
        L.append("| `%s/` | %d | %s | %s |" % (k, cnt[k], d, todo[k]))
    L.append("")
    L.append("## 数据（86 条逐条重读，非抽样）")
    L.append("")
    L.append("| 指标 | 紧裁剪 A | 语义单元 B |")
    L.append("|---|---:|---:|")
    na = sum(1 for r in src_rows.values() if r.get("A_ok"))
    nb = sum(1 for r in src_rows.values() if r.get("B_ok"))
    L.append("| 契约数字出现在读数里 | %d | %d |" % (na, nb))
    L.append("| 比对照版多读出邻居内容 | — | %d 条 |" %
             sum(1 for r in src_rows.values() if r.get("B_richer")))
    L.append("")
    L.append("## 每组的文件")
    L.append("")
    L.append("`00_位置.jpg`（在哪）/ `01_裁剪.png`（原样）/ `02_放大.png`（笔画）/ "
             "`03_上下文.png`（本条+邻居，带框和 ID）/ `04_语义单元.png`（组内全部条目的联合特写）/ `说明.md`")
    L.append("")
    L.append("**合并组主要看 `04_语义单元.png`** —— 一张图就是完整语义。")
    L.append("")
    L.append("## 口径")
    L.append("")
    L.append("- 类别是**按可计算的证据自动分的**，不是我的判断：")
    L.append("  A = B 读数含契约数字（且 token 是尺寸形态、B 不是长文本）；")
    L.append("  B = 两条 B 读数归一后完全相同；C = B 也读成「没有文字」；其余归 D。")
    L.append("- A 类只说明「引擎这次读出来的和契约对得上」，**不等于验收通过**，仍需你扫一眼。")
    L.append("- 分组不删任何条目：86 条全部出现在 `总览.csv` 里（合并组用 `组内条数` 标注）。")
    L.append("")
    open(os.path.join(OUT, "README.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")

    print("\n已生成 → %s" % OUT)
    print("组数 %d（原 86 条）" % len(groups))
    return 0


if __name__ == "__main__":
    sys.exit(main())
