# -*- coding: utf-8 -*-
"""复核用户对 37 条规约页号的判定。

用户的判定基准：**PDF 物理页（封面=第1页）**，与解析文本的 ===== PAGE n ===== 一致。
方法：把每条规约的核心词（去掉「的表示法/画法/注法」等后缀）在全文里逐页搜，
输出「关键词命中的页」，与用户判定的页对比。

注意这是**弱证据**：关键词覆盖≠章节范围。用户判的是「整章跨度」，关键词只能证明
「这些页确实有这内容」。所以三个结论：
  一致   —— 用户说的页都在关键词命中页里
  部分   —— 有交集但不完全
  偏离   —— 完全没交集（说明我们的页号或用户判定至少有一个错，要人工看）
"""
import json
import os
import re

LIB = r"D:/work/projects/req-parser/docs/04-国标知识库"
TXT = r"D:/work/projects/国标/解析文本"

# 用户判定（从复核清单里抄，只取 页 + 判定）
USER = {
    "N01": ([7, 8, 9, 10], "❌"), "G01": ([20, 21], "✅"), "G02": ([21, 22, 23, 24], "⚠️"),
    "G03": ([24, 25, 26], "✅"), "I01": ([5, 6, 7], "⚠️"), "I02": ([8, 9, 10], "❌"),
    "L01": ([4, 5], "❌"), "L02": ([6], "❌"), "W01": ([4, 5, 6], "❌"),
    "P01": ([3, 4, 5], "⚠️"), "V01": ([5, 6, 7], "✅"), "V02": ([8, 9, 10, 11], "✅"),
    "Q01": ([4, 5, 6], "❌"), "A01": ([4, 5, 6], "✅"), "A02": ([8, 9, 10, 11, 12, 13], "✅"),
    "F01": ([4, 5, 6, 7], "❌"), "K01": ([4, 5, 6, 7], "⚠️"), "K02": ([14, 15, 16, 17, 18], "❌❌"),
    "T01": ([3, 4, 5], "❌"), "T02": ([6, 7, 8], "✅"), "T03": ([15, 16], "✅"),
    "E01": ([4, 5], "❌"), "E02": ([10, 11, 12, 13, 14], "❌❌"), "H01": ([4, 5, 6], "❌"),
}

SUFFIX = ["的表示法", "表示法", "的画法", "画法", "的注法", "注法", "的基本规定", "基本规定",
          "及其编排方法", "的注写位置", "的注写", "注写位置", "的尺寸与公差标注", "与公差标注"]


def core(title):
    for s in SUFFIX:
        if title.endswith(s):
            title = title[: -len(s)]
            break
    title = re.sub(r"（[^）]*）", "", title)
    return title.strip()


def page_map(std_file):
    """{page_no: text}"""
    t = open(os.path.join(TXT, std_file), encoding="utf-8").read()
    out, cur, buf = {}, None, []
    for line in t.split("\n"):
        m = re.match(r"^===== PAGE (\d+) =====$", line)
        if m:
            if cur:
                out[cur] = "\n".join(buf)
            cur, buf = int(m.group(1)), []
        elif cur:
            buf.append(line)
    if cur:
        out[cur] = "\n".join(buf)
    return out


def main():
    con = json.load(open(os.path.join(LIB, "conventions.json"), encoding="utf-8"))
    E = con["entries"]
    idx = json.load(open(os.path.join(TXT, "_index.json"), encoding="utf-8"))
    std2file = {v.get("std", k): v["file"] for k, v in idx.items() if v["kind"] == "standard"}
    # 文件名兜底：按标准号匹配
    def find_file(std):
        if std in std2file:
            return std2file[std]
        no = re.search(r"(\d{3,5}(?:\.\d)?)", std)
        if not no:
            return None
        for k, v in idx.items():
            if v["kind"] == "standard" and no.group(1) in k:
                return v["file"]
        return None

    rows = []
    for code, (upages, verdict) in USER.items():
        ent = next((e for e in E.values() if e["code"] == code), None)
        if not ent:
            print("找不到条目", code); continue
        f = find_file(ent["std"])
        if not f:
            print("找不到文本", code, ent["std"]); continue
        pm = page_map(f)
        kw = core(ent["title"])
        hits = [p for p, txt in sorted(pm.items()) if kw and kw in txt]
        inter = set(hits) & set(upages)
        if not hits:
            conc = "无关键词"
        elif set(upages) <= set(hits):
            conc = "一致"
        elif inter:
            conc = "部分"
        else:
            conc = "偏离"
        rows.append((code, ent["title"], kw, ent["pages"], upages, verdict, hits, conc))

    print("%-5s %-22s %-8s %-16s %-18s %s" % ("编号", "中文名", "核心词", "我原填", "用户判定", "关键词命中页 → 结论"))
    for code, title, kw, myp, up, v, hits, conc in rows:
        print("%-5s %-22s %-8s %-16s %-18s %s → %s" % (
            code, title[:20], kw[:8], ",".join(map(str, myp)) or "—",
            "%s(%s)" % (",".join(map(str, up)), v), ",".join(map(str, hits)) or "—", conc))

    # 统计用户判定与关键词证据的吻合度
    from collections import Counter
    c = Counter(r[7] for r in rows)
    print("\n结论分布:", dict(c))


if __name__ == "__main__":
    main()
