# -*- coding: utf-8 -*-
"""manifest — 一次解析的产物清单（方案 §8.3「每图必出，进 manifest」）。

为什么 manifest 不是"再写一个 JSON"
-----------------------------------
契约（parsed_requirement.json）只说"图里有什么"；覆盖度（coverage.json）只说
"该有的有没有"。两者都不回答一个最基本的问题：

    **这份结论，对应的是哪个文件？我能不能复现？**

manifest 就是回答这个的：输入哈希 + 输出哈希 + 覆盖度结论 + 交付与否。
少了它会有三个后果（都踩过）：
  1. 文件被换过没人知道 —— 结论与图纸失联（D⑨ CLI 路径没人验证）
  2. 有人只拿 contract 不看 coverage —— 21 条未接地的契约被当成品
  3. 产出清单靠 `ls` 数 —— 少写一个文件没人发现（D②）

关于自引用
----------
manifest 自己也列在 outputs 里会形成循环哈希。所以 **manifest 不登记自己**，
只登记它之前写出的文件；`verify()` 校验时把 manifest 自身排除在外。

关于覆盖度摘要
--------------
manifest 里放的是**摘要**（每行 field/level/status/expected/found + blocking），
明细留在 `coverage.json`。理由：manifest 是"要不要打开细看"的入口，
把它写成第二份明细，两份就会漂移（D③ 统计与明细各算一套）。
"""

import hashlib
import io
import json
import os


def sha256_of(path):
    h = hashlib.sha256()
    with io.open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(path, base=None):
    p = os.path.abspath(path)
    if base:
        try:
            return os.path.relpath(p, base).replace("\\", "/")
        except ValueError:
            pass
    return p.replace("\\", "/")


def _silent_summary(report=None):
    """静默点台账摘要（方案 §5.6 表7 第 4 行：「manifest 必写 skipped」）。

    为什么 manifest 要管这个
    ------------------------
    `except: pass` 的危险不在"吞了异常"，在**没人知道吞了多少**。
    把计数写进 manifest，等于让每份交付物自带一句"这次有多少东西被跳过"——
    下游拿到契约时能看见，而不必翻代码才知道。

    读 `out/silent_report.json`（lint_silent 的产物）。读不到就明确写
    `not_measured`，**不许当 0**：没跑扫描和"扫了没发现"是两件事。
    """
    p = report or os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "out", "silent_report.json")
    if not os.path.exists(p):
        return {"source": "not_measured",
                "note": "未跑 scripts/lint_silent.py；「扫描没跑」不等于「没有静默点」"}
    try:
        with io.open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (ValueError, OSError) as ex:      # noqa: BLE001 —— 读不了要报，不能装 0
        return {"source": "unreadable", "why": "%s: %s" % (type(ex).__name__, ex)}
    rows = d.get("rows") or []
    ep = [r for r in rows if r.get("kind") == "except_pass"]
    unlisted = [r for r in ep if not r.get("allowed")]
    return {"source": "lint_silent",
            "except_pass": len(ep),
            "allowed": len(ep) - len(unlisted),
            "unlisted": len(unlisted),
            "stale_allow": len(d.get("stale_allow") or []),
            "legacy_matched": len([r for r in ep
                                   if r.get("matched_by") == "legacy"]),
            "unlisted_files": sorted({r.get("file") for r in unlisted})[:8]}


def build(doc, coverage, outdir=None, inputs=None, outputs=None, deliverable=None,
          skipped=None):
    """→ manifest dict。`inputs` 是 [{path, sha256, bytes}]，`outputs` 是 [path]。

    `skipped` 不传时自动读静默点台账（方案表7 第 4 行要求 manifest 必写 skipped）。
    """
    base = outdir or os.getcwd()
    ins = []
    for x in inputs or []:
        p = x.get("path") if isinstance(x, dict) else x
        if not p or not os.path.exists(p):
            continue
        ins.append({"path": _rel(p, base), "bytes": os.path.getsize(p),
                    "sha256": sha256_of(p)})
    outs = []
    for p in outputs or []:
        if not p or not os.path.exists(p):
            continue
        if os.path.basename(p) == "manifest.json":
            continue                        # 自引用排除
        outs.append({"path": _rel(p, base), "bytes": os.path.getsize(p),
                     "sha256": sha256_of(p)})

    # doc_id 的定义是「源文件 sha256[:16] + 页码」。若它与输入的哈希对不上，
    # 说明结论与图纸失联了（换过文件 / 拿错输入 / doc_id 写错）——三种都必须拦住。
    doc_id = doc.get("doc_id") or ""
    head = doc_id.split("-")[0]
    id_ok = bool(ins) and head and ins[0]["sha256"].startswith(head)

    rows = [{k: r.get(k) for k in ("row", "level", "status", "expected", "found",
                                   "unknown", "conflict")}
            for r in (coverage or {}).get("rows") or []]
    cs_fail = [r["row"] for r in rows if r["level"] == "CS" and r["status"] == "fail"]
    bs_fail = [r["row"] for r in rows if r["level"] == "BS" and r["status"] == "fail"]

    return {
        "schema": "ParseManifest/1",
        "doc_id": doc.get("doc_id"),
        "schema_version": doc.get("schema_version"),
        "parser_version": (doc.get("provenance_meta") or {}).get("parser_version"),
        "generated_at": (doc.get("provenance_meta") or {}).get("ts"),
        "inputs": ins,
        "outputs": outs,
        "doc_id_matches_input": bool(id_ok),
        "counts": {
            "parts": len(doc.get("parts") or []),
            "features": len(doc.get("features") or []),
            "tech_reqs": len(doc.get("tech_reqs") or []),
            "heat_treatment": len(doc.get("heat_treatment") or []),
            "views": len(doc.get("views") or []),
        },
        "coverage": {
            "verdict": (coverage or {}).get("verdict"),
            "stats": (coverage or {}).get("stats"),
            "rows": rows,                    # 摘要：11 行，够判断"卡在哪一行"
            "cs_fail": cs_fail,
            "bs_fail": bs_fail,
            "blocking": (coverage or {}).get("blocking") or [],
        },
        "deliverable": bool(deliverable),
        "deferred": list(doc.get("deferred") or []),
        "cgr": (doc.get("quality") or {}).get("cgr"),
        # 方案表7 第 4 行：所有 except: pass 加计数器，manifest 必写 skipped
        "skipped": _silent_summary() if skipped is None else skipped,
    }


def write(manifest, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
        f.write("\n")
    return path


def verify(manifest_path):
    """校验 manifest 里的 outputs 哈希是否仍然一致（防"事后被改"）。

    → {"ok": bool, "changed": [...], "missing": [...], "extra_note": str}

    `extra_note` 记录"目录里出现了 manifest 未登记的文件"——
    D② 的另一面：多出来的东西也没人管，同样要看见。
    """
    with io.open(manifest_path, encoding="utf-8") as f:
        m = json.load(f)
    base = os.path.dirname(os.path.abspath(manifest_path))
    changed, missing, listed = [], [], set()
    for o in m.get("outputs") or []:
        p = os.path.join(base, o["path"])
        listed.add(os.path.basename(o["path"]))
        if not os.path.exists(p):
            missing.append(o["path"])
            continue
        if os.path.getsize(p) != o.get("bytes") or sha256_of(p) != o.get("sha256"):
            changed.append(o["path"])
    for i in m.get("inputs") or []:
        p = os.path.join(base, i["path"])
        if os.path.exists(p) and sha256_of(p) != i.get("sha256"):
            changed.append("%s（输入被替换）" % i["path"])
    # 输入文件若也放在同一目录，不算"未登记"——它已经登记在 inputs 里了
    in_names = {os.path.basename(i["path"]) for i in m.get("inputs") or []}
    extra = [fn for fn in sorted(os.listdir(base))
             if fn not in listed and fn not in in_names
             and fn != os.path.basename(manifest_path)
             and os.path.isfile(os.path.join(base, fn))]
    return {"ok": not changed and not missing, "changed": changed,
            "missing": missing, "untracked": extra}
