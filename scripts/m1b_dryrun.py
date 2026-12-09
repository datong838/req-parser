# -*- coding: utf-8 -*-
"""M1b 入口分流 dry-run（P0 调研收口，§十九/§二十 的**可执行基线**）。

作用：把"入口该做什么决定"在**真实 21 件**上跑一遍，产出一张金标表。
不改生产代码（`src/l0_router.py` 仍是老逻辑），纯影子运行。

每件给出四组结论：
  1. L0 四类分流（TEXT_RICH / TEXT_PARTIAL / PSEUDO / RENDER_ONLY）—— 来自 probe_l0_textlayer
  2. 去重四层命中（L1 字节 / L2 图像字节 / L3 结构指纹 / L4 文本疑似）
  3. 结构指纹（8 元组，可看出"纯图像 PDF 塌陷"）
  4. 通道建议（该走哪条，以及为什么）

用法：
    python scripts/m1b_dryrun.py --dir "../../projects/工程实例" --out out/m1b_dryrun.md
"""
import argparse
import glob
import hashlib
import io
import json
import os
import sys
from collections import Counter

import pymupdf

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "scripts"))

from probe_l0_textlayer import classify, probe_page  # noqa: E402

CHANNEL = {
    "TEXT_RICH": "直读为主 + OCR 探缺口（§6.5 双通道）",
    "TEXT_PARTIAL": "直读 + 渲染补漏（双通道，缺口区 OCR 最高 need_confirm）",
    "PSEUDO": "渲染 OCR + 登记 A008_TEXT_LAYER_PSEUDO（拦截不删）",
    "RENDER_ONLY": "渲染 300dpi → 切 4×4/10% → L1/L2/L3",
}


def struct_fp(pg):
    items = pg.get_drawings()
    nc = sum(1 for it in items for x in it["items"] if x[0] == "c")
    nl = sum(1 for it in items for x in it["items"] if x[0] == "l")
    nre = sum(1 for it in items for x in it["items"] if x[0] == "re")
    d = {
        "paths": len(items), "chars": len("".join(pg.get_text().split())),
        "imgs": len(pg.get_images(full=True)), "fonts": len(pg.get_fonts(full=True)),
        "curve": nc, "line": nl, "rect": nre,
        "w": round(pg.rect.width, 1), "h": round(pg.rect.height, 1),
    }
    s = "%s|%s|%d|%d|%d|%d|%d" % (d["w"], d["h"], d["paths"], d["chars"], d["imgs"], d["fonts"], d["curve"])
    d["fp"] = hashlib.sha256(s.encode()).hexdigest()[:10]
    return d


def img_shas(doc, pg):
    """[(sha16, ext, w, h)]。尺寸信息是 L2 判据的一部分：
    `DP13201-0178` 是 2480×3507 竖版，另两件是 3507×2480 横版——尺寸也能区分。"""
    out = []
    for im in pg.get_images(full=True):
        try:
            info = doc.extract_image(im[0])
            out.append((hashlib.sha256(info["image"]).hexdigest()[:16],
                        info.get("ext", "?"), info.get("width", 0), info.get("height", 0)))
        except Exception:
            out.append(("ERR", "?", 0, 0))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    seen = {}
    for f in glob.glob(os.path.join(args.dir, "**", "*"), recursive=True):
        if os.path.isdir(f) or "__MACOSX" in f or not f.lower().endswith(".pdf"):
            continue
        seen.setdefault(os.path.realpath(f), f)
    files = sorted(seen.values())

    rows = []
    for f in files:
        doc = pymupdf.open(f)
        pages = [probe_page(p) for p in doc]
        agg = {
            "file": os.path.basename(f), "pages": len(pages),
            "chars": sum(x["chars"] for x in pages),
            "rb": sum(x["rb"] for x in pages),
            "read_ratio": round(sum(x["chars"] * x["read_ratio"] for x in pages)
                                / max(sum(x["chars"] for x in pages), 1), 4),
            "fffd": sum(x["fffd"] for x in pages), "pua": sum(x["pua"] for x in pages),
            "invisible": sum(x["invisible"] for x in pages),
            "white": sum(x["white"] for x in pages), "tiny": sum(x["tiny"] for x in pages),
            "fonts": sum(x["fonts"] for x in pages),
            "fonts_emb": sum(x["fonts_emb"] for x in pages),
            "imgs": sum(x["imgs"] for x in pages),
            "img_area_pct": round(sum(x.get("img_area_pct", 0.0) for x in pages), 3),
            "rotation": pages[0]["rotation"] if pages else 0,
        }
        cls, why = classify(agg)
        sfp = struct_fp(doc[0])
        ishas = img_shas(doc, doc[0])
        with open(f, "rb") as fh:
            sha_raw = hashlib.sha256(fh.read()).hexdigest()
        doc.close()

        rows.append({
            "file": agg["file"], "cls": cls, "why": why, "chars": agg["chars"],
            "rb": agg["rb"], "read_ratio": agg["read_ratio"], "imgs": agg["imgs"],
            "img_pct": agg["img_area_pct"], "rotation": agg["rotation"],
            "pages": agg["pages"], "sha_raw": sha_raw, "sha_raw16": sha_raw[:16],
            "struct_fp": sfp["fp"], "paths": sfp["paths"], "curve": sfp["curve"],
            "img_sha": ishas,
            "pure_image": (sfp["paths"] == 0 and agg["chars"] == 0 and sfp["imgs"] >= 1),
            "channel": CHANNEL.get(cls, "?"),
        })

    # ---- 去重四层命中 ----
    for r in rows:
        hits = []
        same_img = []
        same_raw = [x["file"] for x in rows if x["file"] != r["file"] and x["sha_raw"] == r["sha_raw"]]
        if same_raw:
            hits.append("L1:字节重复×%d" % (len(same_raw) + 1))
        # L2 只对「纯图像 PDF」启用。原因（实测教训）：
        # 无此约束时 36111A00937 / 26111A00257 / 36111A00939 / 26111A00262 四件
        # 因共用同一张 logo/标记图被判「同图」——图像字节相同**不等于**同件。
        # 图像必须「承载内容」才可作为身份依据，判据是它是否构成整页主体。
        if r["pure_image"]:
            mine = {t[0] for t in r["img_sha"]}
            same_img = [x["file"] for x in rows
                        if x["file"] != r["file"] and x["pure_image"]
                        and mine & {t[0] for t in x["img_sha"]}]
            if same_img:
                hits.append("L2:同图×%d" % (len(same_img) + 1))
        same_sfp = [x["file"] for x in rows if x["file"] != r["file"] and x["struct_fp"] == r["struct_fp"]]
        if same_sfp:
            hits.append("L3:同指纹×%d" % (len(same_sfp) + 1))
        # 优先级规则（§十九 §5 的落地）：L2（内容字节，强证据）**优先于** L3（元数据形状，弱证据）。
        # 纯图像件 L3 必然塌陷（三件同为 `21dabaf49b`），此时若 L2 不同图，
        # 判定是「不同件」，不能因为 L3 相同就去重。
        if r["pure_image"] and same_sfp and not same_img:
            hits = [h for h in hits if not h.startswith("L3")]
            hits.append("L3塌陷·L2否决→不同件")
        r["dedup"] = " ".join(hits) if hits else "—"
        r["dedup_peers"] = same_raw + same_img + same_sfp

    # ---- 输出 markdown ----
    lines = []
    lines.append("# M1b 入口分流 dry-run（真实 21 件）\n")
    lines.append("> 工具 `scripts/m1b_dryrun.py`，可复跑。**不改生产代码**，纯影子运行。\n")
    tally = Counter(r["cls"] for r in rows)
    lines.append("## 汇总\n")
    lines.append("| 类别 | 件数 | 通道 |")
    lines.append("|---|---|---|")
    for k in ("TEXT_RICH", "TEXT_PARTIAL", "PSEUDO", "RENDER_ONLY"):
        if tally.get(k):
            lines.append("| `%s` | %d | %s |" % (k, tally[k], CHANNEL[k]))
    lines.append("| **合计** | **%d** | |" % len(rows))
    lines.append("")

    pure = [r for r in rows if r["pure_image"]]
    lines.append("## 纯图像 PDF（`paths=0 & chars=0 & imgs≥1`）：%d 件\n" % len(pure))
    if pure:
        lines.append("| 文件 | 图像 SHA16 | 图像尺寸 | 页内占比 |")
        lines.append("|---|---|---|---|")
        for r in pure:
            d = r["img_sha"][0] if r["img_sha"] else ("?", "?", 0, 0)
            lines.append("| `%s` | `%s` | %d×%d %s | %.1f%% |" % (
                r["file"][:44], d[0], d[2], d[3], d[1], r["img_pct"]))
        fps = Counter(r["struct_fp"] for r in pure)
        collapse = [(k, v) for k, v in fps.items() if v > 1]
        if collapse:
            lines.append("")
            lines.append("⚠️ **结构指纹塌陷**：%d 组同指纹（%s）——这几件的元数据层无差别，"
                         "**只能靠 L2 图像字节区分**。" % (len(collapse), ", ".join("`%s`×%d" % (k, v) for k, v in collapse)))
    lines.append("")

    lines.append("## 逐件明细\n")
    lines.append("| # | 文件 | 类别 | chars | rb | 图% | rot | 结构指纹 | 去重 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        lines.append("| %d | `%s` | `%s` | %d | %d | %.2f | %d | `%s` | %s |" % (
            i, r["file"][:40], r["cls"], r["chars"], r["rb"], r["img_pct"],
            r["rotation"], r["struct_fp"], r["dedup"]))
    lines.append("")

    lines.append("## 判定理由（逐件）\n")
    for i, r in enumerate(rows, 1):
        lines.append("%d. **`%s`** → `%s`：%s" % (i, r["file"][:44], r["cls"], r["why"]))

    md = "\n".join(lines)
    print(md)

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        tmp = args.out + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            f.write(md + "\n")
        os.replace(tmp, args.out)
        print("\n已写出 %s" % args.out)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        tmp = args.json + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        os.replace(tmp, args.json)
        print("已写出 %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
