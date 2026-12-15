# -*- coding: utf-8 -*-
"""make_pack_latest86.py — 用「最新逻辑」的结果，重建 待人工_2026-12-14/ 资料包（2026-12-15）。

目录结构：
  待人工_2026-12-14/
    README.md
    01_已完成/     —— 已有明确结论（无需再看）
    02_有问题/     —— 仍需人工 / 有疑点

每条：00_位置.jpg / 01_裁剪.png / 02_放大.png / 03_上下文.png / 04_语义单元.png /
      05_harness600.png / 06_rot90.png(有旋转时) / 说明.md（**只放最新读数**，无历史 OCR）

数据源：out/exp_review86_harness.json（86 条全新一轮，2026-12-15）
"""
import glob
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import make_review_pack as V1
import semantic_unit as SU
from make_review_pack_current import dirname
from kb.semantic import describe
import read_checks as RC

DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
RES = os.path.join(ROOT, "out", "exp_review86_harness.json")
HARN = os.path.join(ROOT, "out", "harness86")
OUT = os.path.join(ROOT, "docs", "03-核查", "待人工_2026-12-14")


def classify(r):
    """返回 (组, 一句话结论)。"""
    v = r["verdict"]
    if v == "CONFIRMED_UNIT_READ":
        return "01_已完成", "整体读确认（单元读一致）→ 读数可用"
    if v == "CONFIRMED_LOOSE":
        return "01_已完成", "整体读确认（宽松一致）→ 读数可用"
    if v == "SEQ_INDEX":
        return "01_已完成", "判定为序号（非标注）→ 不交付"
    if v == "NOISE":
        return "01_已完成", "判定为 OCR 噪声碎片 → 丢弃"
    if v == "GEOM_CONFLICT":
        return "02_有问题", "图纸读数与 STP 数模不符（几何冲突，不是识别问题）"
    # NEEDS_HUMAN
    rot = (r.get("rot_read") or "").strip()
    if any("T5" in f for f in (r.get("qwen_fails") or [])) and rot and "已转横排" not in rot:
        f = [x["test"] for x in RC.check_reading(rot)]
        if not f:
            return "01_已完成", "T5 红（三角内数字越界）→ 旋 90°+中性照读后清红：" + rot[:60]
    return "02_有问题", "仍需人工：见下方最新读数"


def main():
    rows = json.load(open(RES, encoding="utf-8"))["rows"]
    v = json.load(open(os.path.join(ROOT, "docs", "04-国标知识库", "tables",
                                    "close_review_86.json"), encoding="utf-8"))
    vr = {(r["req"], r["id"], r["ctr"]): r for r in v["rows"]}

    # 备份旧包到 out/（不入库）
    bak = os.path.join(ROOT, "out", "_bak_待人工_2026-12-14_旧")
    if os.path.isdir(OUT) and not os.path.isdir(bak):
        shutil.copytree(OUT, bak)
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    # 契约索引
    ctr_map = {}
    for cp in glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json")):
        ctr_map[os.path.basename(os.path.dirname(cp))] = cp

    stat = {"01_已完成": [], "02_有问题": []}
    for r in rows:
        grp, line = classify(r)
        dn = dirname(r["req"], r["id"], r["ctr"])
        idir = os.path.join(OUT, grp, dn)
        os.makedirs(idir, exist_ok=True)

        cp = ctr_map.get(r["ctr"])
        d = json.load(open(cp, encoding="utf-8")) if cp else {}
        items = d.get("items") or []
        it = next((x for x in items if x.get("id") == r["id"]), None)
        if it and cp:
            ctr_dir = os.path.dirname(cp)
            reqd = os.path.basename(os.path.dirname(os.path.dirname(ctr_dir)))
            src = V1.find_source(reqd, ctr_dir)
            c0 = items[0].get("coord") or {}
            psize = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))
            b = it.get("bbox") or [0, 0, 0, 0]
            page = it.get("page") or 1
            units = SU.build_units(items)
            u = next((x for x in units if any(m.get("id") == r["id"] for m in x["members"])), None)
            ub = (u or {}).get("bbox") or b
            nb = V1.neighbors(items, b, exclude_id=r["id"]) if src else []
            if src and b != [0, 0, 0, 0]:
                V1.render_page_with_box(src, page, b, os.path.join(idir, "00_位置.jpg"), psize)
                V1.render(src, page, b, os.path.join(idir, "01_裁剪.png"), pad_px=90, dpi=300, page_size=psize)
                V1.render(src, page, b, os.path.join(idir, "02_放大.png"), pad_px=10, dpi=900, page_size=psize)
                V1.render_semantic(src, page, b, nb, os.path.join(idir, "03_上下文.png"),
                                   psize, pad=90, dpi=300, max_nb=4)
                V1.render_semantic(src, page, ub, [], os.path.join(idir, "04_语义单元.png"),
                                   psize, pad=50, dpi=600, max_nb=0)
        hp = r.get("png") or ""
        if hp and os.path.exists(hp):
            shutil.copy2(hp, os.path.join(idir, "05_harness600.png"))
        if r.get("rot_read") and hp and hp.endswith(".png"):
            rp = hp[:-4] + "_rot.png"
            if os.path.exists(rp):
                shutil.copy2(rp, os.path.join(idir, "06_rot90.png"))

        L = []
        L.append("# %s · %s\n" % (r["req"], r["id"]))
        L.append("**分类**：`%s` — %s\n" % (grp, line))
        L.append("- 契约 token：`%s` · status `%s` · %s" % (
            (it or {}).get("token"), (vr.get((r["req"], r["id"], r["ctr"])) or {}).get("status"), r["verdict"]))
        L.append("")
        L.append("## 最新读数（2026-12-15 新逻辑，600dpi 语义单元）\n")
        L.append("| 通道 | 读数 |")
        L.append("|---|---|")
        L.append("| qwen 描述式 + 全量知识卡(system) | `%s` |" % (r.get("qwen_read") or "").replace("\n", " ").replace("|", "\\|")[:400])
        if r.get("rot_read"):
            L.append("| 旋 90° + 中性照读 | `%s` |" % r["rot_read"].replace("\n", " ").replace("|", "\\|")[:300])
        L.append("| hunyuan OCR 式 | `%s` |" % (r.get("hunyuan_read") or "").replace("\n", " ").replace("|", "\\|")[:300])
        L.append("")
        L.append("## 断言\n")
        L.append("- check_reading（首读）：%s" % ("无红" if not (r.get("qwen_fails") or []) else ", ".join(r["qwen_fails"])))
        if r.get("rot_read"):
            ff = [x["test"] for x in RC.check_reading(r["rot_read"])]
            L.append("- check_reading（旋 90 读数）：%s" % ("无红" if not ff else ", ".join(ff)))
        L.append("")
        src_txt = r.get("rot_read") or r.get("qwen_read") or ""
        desc = describe(src_txt) if src_txt else ""
        L.append("## KB 语义描述（describe，基于最新读数）\n")
        L.append(desc if desc else "（无）")
        L.append("")
        L.append("## 看图\n")
        L.append("| 文件 | 看什么 |")
        L.append("|---|---|")
        for fn, what in (("00_位置.jpg", "整页 + 红框"), ("01_裁剪.png", "本条 pad 90px"),
                         ("02_放大.png", "3× 笔画"), ("03_上下文.png", "本条 ∪ 邻居"),
                         ("04_语义单元.png", "语义单元联合特写 600dpi"),
                         ("05_harness600.png", "本轮 harness 读的 600dpi 单元图"),
                         ("06_rot90.png", "竖排 → 旋 90° 后的图（有则存在）")):
            L.append("| `%s` | %s |" % (fn, what))
        L.append("")
        open(os.path.join(idir, "说明.md"), "w", encoding="utf-8").write("\n".join(L))
        stat[grp].append((r, dn, line))

    # README
    R = ["# 待人工 2026-12-14 · 最新结论（2026-12-15 重建）\n",
         "> 只保留**最新逻辑**的结果（600dpi 语义单元 + qwen 描述式 + 全量知识卡 system + 旋 90° 中性照读 + hunyuan OCR），"
         "**不再包含历史 OCR/旧读数**。\n"]
    for g in ("01_已完成", "02_有问题"):
        R.append("\n## %s（%d 条）\n" % (g, len(stat[g])))
        R.append("| ID | 需求 | 目录 | 结论 |")
        R.append("|---|---|---|---|")
        for r, dn, line in stat[g]:
            R.append("| `%s` | %s | [%s/](%s/%s/) | %s |" % (r["id"], r["req"][:8], dn, g, dn, line))
    open(os.path.join(OUT, "README.md"), "w", encoding="utf-8").write("\n".join(R))

    print("已完成:", len(stat["01_已完成"]), "有问题:", len(stat["02_有问题"]),
          "合计:", len(stat["01_已完成"]) + len(stat["02_有问题"]))


if __name__ == "__main__":
    main()
