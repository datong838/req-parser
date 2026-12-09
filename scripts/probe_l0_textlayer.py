# -*- coding: utf-8 -*-
"""probe_l0_textlayer.py — L0 文本层质量探测 CLI（调研/标注工具）

**实现已迁到 `src/l0_textlayer.py`（生产链）**，本脚本只负责 CLI 与表格输出，
判据逻辑不再在这里维护 —— 之前 src 与 scripts 各有一份判据，是漂移源。

用途：用真实客户图纸批量看指标，供人工标注真值、复核四类判定是否合理。

指标：
  chars     去空白字符数
  read_ratio 可读码点占比（排除 U+FFFD / PUA / 控制符）
  fffd/pua   乱码特征计数
  mode       文本渲染模式（0=fill 1=stroke 2=fill+stroke 3=invisible/clip）
             mode 3 占比高 = 隐藏文字层（CAD 导出常见，文本不可见但真实）
  white      颜色为白/极浅的字符数（另一种隐藏形式）
  tiny       字号 < 2pt 的字符数
  emb        字体嵌入数/总数，"n/a" 即未嵌入
  imgs/img%  图像数 / 图像面积占比
  rb         右下区（标题栏惯例位置）字符数
  cls        四类判定：TEXT_RICH / TEXT_PARTIAL / PSEUDO / RENDER_ONLY

用法：
  python scripts/probe_l0_textlayer.py [--json out.jsonl] <pdf> ...
  python scripts/probe_l0_textlayer.py --dir "D:/work/projects/工程实例"
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import l0_textlayer as lt  # noqa: E402

# 兼容旧引用（曾在本模块定义）
IMG_ICON_PCT = lt.IMG_ICON_PCT
classify = lt.classify


def probe_page(page, tiny_pt=2.0):
    return lt.probe_page(page, tiny_pt=tiny_pt)


def probe_file(path):
    """整份文件的指标 + 四类判定。返回 dict（pages 为 per-page 原始指标）。"""
    r = lt.probe_doc(path)
    return {"file": os.path.abspath(path), "name": os.path.basename(path),
            "n_pages": r.get("n_pages", 0), "pages": r["pages"],
            "agg": r["agg"], "cls": r["cls"], "why": r["why"],
            "error": r.get("error", "")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--dir", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()

    paths = list(a.files)
    if a.dir:
        for pat in ("**/*.pdf", "**/*.PDF"):
            paths += glob.glob(os.path.join(a.dir, pat), recursive=True)
    # 去重（Windows 大小写不敏感，*.pdf 与 *.PDF 会命中同一批）+ 排除 macOS 资源叉
    seen, uniq = set(), []
    for p in paths:
        k = os.path.normcase(os.path.abspath(p))
        if k in seen or "__MACOSX" in p:
            continue
        seen.add(k)
        uniq.append(p)
    if not uniq:
        print("no input", file=sys.stderr)
        return 1

    hdr = ("%-42s %3s %6s %6s %4s %3s %4s %4s %3s %5s %4s %5s %5s %-12s" %
           ("file", "pg", "chars", "read", "fffd", "pua", "invis", "white",
            "tiny", "font", "emb", "img%", "rb", "class"))
    print(hdr)
    print("-" * len(hdr))
    tally = {}
    rows = []
    for p in uniq:
        r = probe_file(p)
        g = r["agg"]
        rows.append(r)
        tally[r["cls"]] = tally.get(r["cls"], 0) + 1
        if not g:
            print("%-42s %3d %6s %-12s ERR:%s" % (
                r["name"][:42], r["n_pages"], "-", r["cls"], r["error"][:40]))
            continue
        print("%-42s %3d %6d %6.3f %4d %3d %4d %4d %3d %5d %4d %5.2f %5d %-12s %s" % (
            r["name"][:42], g["pages"], g["chars"], g["read_ratio"], g["fffd"],
            g["pua"], g["invisible"], g["white"], g["tiny"], g["fonts"],
            g["fonts_emb"], g.get("img_area_pct", 0.0), g["rb"],
            r["cls"], r["why"]))
    print()
    print("汇总: " + " | ".join("%s=%d" % (k, v) for k, v in sorted(tally.items())))

    if a.verbose:
        print("\n--- per page ---")
        for r in rows:
            for x in r["pages"]:
                print(json.dumps(dict(file=r["name"], **x), ensure_ascii=False))

    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("\njsonl -> %s" % a.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
