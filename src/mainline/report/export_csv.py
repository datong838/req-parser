# -*- coding: utf-8 -*-
"""审核结论导出（CSV）——给工艺/设计人员用 Excel 复核。

位置：2026-11-26 由 src/export_csv.py 升编至此（方案 §8.5）。
旧路径保留 shim，新代码请 import mainline.report.export_csv。

## 为什么需要

HTML 适合看，不适合**逐条勾选**。车间/工艺的复核流程通常是：

    收表 → 按图纸筛选 → 逐条判"改/不改" → 回填意见

所以导出一份扁平表，一行一条结论，字段固定、可直接透视。

## 字段约定

| 列 | 含义 |
|---|---|
| drawing_no | 图样代号（T01…），无代号写 "(无代号)" |
| name | 图样名称 |
| frame | 图框序号（1-based，与报告一致） |
| level | 机器可读等级：high / diff / medium / info |
| level_cn | 中文等级：确定 / 差异 / 需确认 / 提示 |
| check | 检查项名称 |
| text | 结论原文（含坐标） |
| detail | 结构化依据（JSON 字符串，便于二次处理） |

## 两个必须做对的细节

1. **UTF-8 BOM**：不加 BOM，Excel 双击打开中文会乱码（utf-8-sig）。
2. **换行/逗号/引号**：结论里可能有 `；`、`,`、换行 → 必须走 csv 模块的标准转义，
   不许手拼字符串（手拼必踩）。

## manifest 恒等式（2026-11-26 补，方案 §8.5 / 表15 R04）

批量导出最容易犯的错不是格式，是**静默丢行**：`if not r: continue` 一写，
失败的图就从账上消失了。所以导出必须带一本账：

    total（目标文件数，来自输入清单） == written（成功数） + failed（显式记录的失败数）

两侧来自**不同来源**才叫账：total 数目录，written/failed 数结果。
若代码里偷偷 `continue`，failed 会少一条、恒等式立刻破 → 抛错 / 退出码 2。

`skipped_non_target`（非目标格式，如 PDF/临时文件）单列，**不计入**恒等式——
它是"本就不该处理"，不是"处理失败"，混在一起会掩盖真正丢失的行。
"""

import csv
import io
import json

LEVEL_CN = {"high": "确定", "diff": "差异", "medium": "需确认", "info": "提示"}

HEADERS = ["drawing_no", "name", "frame", "level", "level_cn",
           "check", "text", "detail"]


def rows(result):
    """按报告顺序摊平成行（确定性：part 顺序 + finding 顺序）。"""
    out = []
    for p in result.get("parts") or []:
        for f in p.get("findings") or []:
            detail = f.get("detail")
            out.append([
                p.get("drawing_no", ""),
                p.get("name", "") or "",
                f.get("frame", ""),
                f.get("level", ""),
                LEVEL_CN.get(f.get("level"), f.get("level", "")),
                f.get("check", ""),
                f.get("text", ""),
                json.dumps(detail, ensure_ascii=False, sort_keys=True) if detail else "",
            ])
    return out


def write_csv(result, path):
    """写 CSV（utf-8-sig，标准转义）。返回写入行数。"""
    data = rows(result)
    with io.open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_MINIMAL)
        w.writerow(HEADERS)
        for r in data:
            w.writerow(r)
    return len(data)


# ---------------- manifest：导出账本 ----------------

MANIFEST_SCHEMA = "ExportManifest/1"


class ManifestMismatch(Exception):
    """恒等式不成立：有行没进账。这是"静默丢行"的机器信号，不许吞。"""


def build_manifest(total_targets, written_keys, failed_items, skipped_non_target=0):
    """→ 账本。两侧独立来源：total 数输入清单，written/failed 数处理结果。

    `identity_ok` 是整个机制的核心：`written + failed == total_targets`。
    不成立说明中间有 `continue` 把某一项丢了。
    """
    written_keys = list(written_keys or [])
    failed_items = list(failed_items or [])
    m = {
        "schema": MANIFEST_SCHEMA,
        "total_targets": int(total_targets),
        "written": len(written_keys),
        "failed": len(failed_items),
        "failed_items": [{"key": (f or {}).get("file") or (f or {}).get("key"),
                          "error": (f or {}).get("error") or "unknown"}
                         for f in failed_items],
        "skipped_non_target": int(skipped_non_target),
        "identity_ok": (len(written_keys) + len(failed_items)) == int(total_targets),
        "written_keys": written_keys,
    }
    return m


def assert_manifest(manifest):
    """恒等式不成立 → 抛。返回 True 便于链式断言。"""
    t = manifest.get("total_targets")
    w = manifest.get("written")
    f = manifest.get("failed")
    if None in (t, w, f) or (w + f) != t:
        raise ManifestMismatch(
            "导出账本对不上：total_targets=%r，written=%r，failed=%r——"
            "差的那几项被静默丢掉了（查有没有 `if not r: continue`）"
            % (t, w, f))
    return True


def write_manifest(manifest, path):
    with io.open(path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    return path


def write_bundle(results, outdir, name="findings", skipped_non_target=0):
    """批量导出：每份 result 一个 CSV + 一本总账。

    `results` 是 `[{"key": str, "result": dict|None, "error": str}]`，
    **只放目标项**（该处理的）；非目标格式用 `skipped_non_target` 单列，
    不混进 total，否则恒等式永远对不上、也就永远抓不到真丢行。

    → {"csvs": [...], "manifest_path": ..., "manifest": ..., "n_rows": N}

    恒等式不成立直接抛 `ManifestMismatch`——**不写半份**，与交付闸门同一纪律：
    账对不上的产物比没有产物更危险（有人会拿它去对数）。
    """
    import os

    items = list(results or [])
    written, failed, rows_total, csvs = [], [], 0, []
    for it in items:
        if it.get("result") is None:
            failed.append({"key": it.get("key"), "error": it.get("error") or "unknown"})
            continue
        os.makedirs(outdir, exist_ok=True)
        safe = "".join(c if (c.isalnum() or c in "-_.") else "_"
                       for c in str(it.get("key") or "item"))
        p = os.path.join(outdir, "%s.csv" % safe)
        rows_total += write_csv(it["result"], p)
        csvs.append(p)
        written.append(str(it.get("key")))

    m = build_manifest(len(items), written, failed,
                       skipped_non_target=skipped_non_target)
    assert_manifest(m)                       # 账不对 → 抛，不留产物
    mp = write_manifest(m, os.path.join(outdir, "%s.manifest.json" % name))
    return {"csvs": csvs, "manifest_path": mp, "manifest": m, "n_rows": rows_total}

__all__ = [
    "LEVEL_CN", "HEADERS", "MANIFEST_SCHEMA", "ManifestMismatch",
    "rows", "write_csv", "build_manifest", "assert_manifest",
    "write_manifest", "write_bundle",
]
