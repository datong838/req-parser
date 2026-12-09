# -*- coding: utf-8 -*-
"""把"静默吞掉"的地方摊到台面上（方案 §7.5 silent degradation）。

不是要消灭所有 try/except —— 算 bbox 失败跳过单个实体是合理容错。
问题在于**吞掉之后没人知道吞了**。所以本工具做两件事：
  1. 列出全部静默点（文件:行 + 代码片段）；
  2. 允许显式白名单：每条白名单必须写"为什么可以吞"，
     没写理由的不算白名单（防止把 allowlist 变成垃圾桶）。

白名单为什么按"指纹"而不是行号
------------------------------
第一版按 `(文件, 行号)` 绑定。2026-11-26 实测：在 `src/title_block.py` 插了十几行，
未列入立刻从 12 变 13 —— 只是行号漂了，问题没变。
反向更危险：行号移位后旧白名单可能正好落到**另一个** except 上，
新问题被旧白名单遮蔽，而且没人看得见（与 D②"看不见地丢项"同族）。

所以指纹 = `(文件, 所在函数名, 归一化后的 except…pass 片段)`。
函数改名/片段改动 → 失配 → 变红，正好提示"这条得重新看一眼"。
旧格式（只有 line）仍然认，但报告里会标 `legacy`，并在 `--migrate` 时给出新条目。

用法：
    python scripts/lint_silent.py              # 检查（未列入 → 退出码 1）
    python scripts/lint_silent.py --migrate    # 打印可粘贴的新白名单条目
"""

import argparse
import io
import json
import os
import re
import sys
from collections import OrderedDict

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCAN_DIRS = ("src", "scripts")
# except ...: <换行缩进> pass     或     except ...: pass
RE_EXC_PASS = re.compile(
    r"except[^\n:]*:\s*(?:\n\s*pass\b|pass\b)", re.M)
RE_CONTINUE = re.compile(r"^[ \t]*continue[ \t]*\n", re.M)
RE_DEF = re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+([A-Za-z_]\w*)")


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _enclosing_func(lines, idx):
    """idx 是 0-based 行号；向上找最近的 def。找不到说明在模块级。"""
    for i in range(idx, -1, -1):
        m = RE_DEF.match(lines[i])
        if m:
            return m.group(1)
    return "<module>"


def scan_file(path):
    """用 tokenize 找真正的 `except: pass` 语句。

    为什么不用正则扫全文：本文件自己的正则字面量里就含 "except ... pass"，
    正则会把它扫成一处命中（假阳性），注释里写 `except: pass` 同理。
    第一版靠给自己开白名单遮住，那等于判决书自己给自己免责。
    """
    import tokenize

    with io.open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    lines = text.splitlines()
    hits = []
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError):
        # 工具容错：语法不完整的文件无法词法分析，退回"报出来"而不是"当没有"。
        hits.append({"line": 1, "kind": "except_pass", "code": "<tokenize failed>",
                     "func": "<module>", "snippet": "tokenize-error", "parse_error": True})
        return hits

    for i, t in enumerate(toks):
        if not (t.type == tokenize.NAME and t.string == "except"):
            continue
        j = i
        while j < len(toks) and not (toks[j].type == tokenize.OP and toks[j].string == ":"):
            if toks[j].type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                j = len(toks)
                break
            j += 1
        if j >= len(toks):
            continue
        k = j + 1
        while k < len(toks) and toks[k].type in (tokenize.NL, tokenize.NEWLINE,
                                                 tokenize.INDENT, tokenize.COMMENT):
            k += 1
        if k < len(toks) and toks[k].type == tokenize.NAME and toks[k].string == "pass":
            n = k + 1
            while n < len(toks) and toks[n].type == tokenize.COMMENT:
                n += 1
            if n < len(toks) and toks[n].type in (tokenize.NEWLINE, tokenize.ENDMARKER):
                ln = t.start[0]
                hits.append({"line": ln, "kind": "except_pass",
                             "code": lines[ln - 1].strip()[:100],
                             "func": _enclosing_func(lines, ln - 1),
                             "snippet": _norm(lines[ln - 1]) + " pass"})

    for m in RE_CONTINUE.finditer(text):
        ln = text.count("\n", 0, m.start()) + 1
        hits.append({"line": ln, "kind": "continue",
                     "code": lines[ln - 1].strip()[:100],
                     "func": _enclosing_func(lines, ln - 1),
                     "snippet": ""})
    return hits


def load_allow(path):
    """→ [{"file","func","snippet","line","reason","legacy"}]。没写 reason 的直接丢。"""
    if not os.path.exists(path):
        return []
    with io.open(path, encoding="utf-8") as f:
        data = json.load(f)
    items = []
    for it in data.get("allow") or []:
        reason = (it.get("reason") or "").strip()
        if not reason:                      # 没写理由 = 不算白名单
            continue
        snippet = _norm(it.get("snippet"))
        items.append({"file": it.get("file", ""), "func": it.get("func") or "",
                      "snippet": snippet, "line": it.get("line"),
                      "reason": reason, "legacy": not snippet})
    return items


def _key_of_hit(rel, h):
    return (rel, h.get("func") or "", _norm(h.get("snippet")))


def _key_of_item(it):
    if it["snippet"]:
        return (it["file"], it["func"], it["snippet"])
    return (it["file"], "", "line:%s" % it.get("line"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--allowlist", default=os.path.join(ROOT, "config",
                                                        "silent_allowlist.json"))
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "silent_report.json"))
    ap.add_argument("--migrate", action="store_true",
                    help="打印按指纹格式重写的新白名单条目（不改文件）")
    args = ap.parse_args()

    items = load_allow(args.allowlist)
    quota = OrderedDict()
    for it in items:
        k = _key_of_item(it)
        quota[k] = quota.get(k, 0) + 1

    rows, hits_by_file = [], {}
    for d in SCAN_DIRS:
        base = os.path.join(ROOT, d)
        for fn in sorted(os.listdir(base)):
            if not fn.endswith(".py"):
                continue
            p = os.path.join(base, fn)
            rel = os.path.relpath(p, ROOT).replace("\\", "/")
            hits_by_file[rel] = scan_file(p)
            for h in hits_by_file[rel]:
                k = _key_of_hit(rel, h)
                legacy_k = (rel, "", "line:%s" % h["line"])
                if quota.get(k, 0) > 0:
                    quota[k] -= 1
                    ok, how = True, "fingerprint"
                elif quota.get(legacy_k, 0) > 0:
                    quota[legacy_k] -= 1
                    ok, how = True, "legacy-line"
                else:
                    ok, how = False, ""
                rows.append({"file": rel, **h, "allowed": ok, "matched_by": how})

    severe = [r for r in rows if r["kind"] == "except_pass"]
    bad = [r for r in severe if not r["allowed"]]
    n_cont = sum(1 for r in rows if r["kind"] == "continue")
    legacy_hits = [r for r in severe if r["matched_by"] == "legacy-line"]
    stale = [(k, n) for k, n in quota.items() if n > 0]

    if args.migrate:
        print("// 可粘贴进 config/silent_allowlist.json 的 allow 条目（ref 保留原 reason）")
        out = []
        for r in severe:
            if not r["allowed"]:
                continue
            reason = ""
            for it in items:
                if _key_of_item(it) == _key_of_hit(r["file"], r) or (
                        it["legacy"] and it.get("line") == r["line"]
                        and it["file"] == r["file"]):
                    reason = it["reason"]
                    break
            out.append({"file": r["file"], "func": r["func"],
                        "snippet": r["snippet"], "reason": reason})
        print(json.dumps({"allow": out}, ensure_ascii=False, indent=2))
        if stale:
            print("\n以下旧条目未能匹配任何静默点（代码已改或行号漂移），需人工确认：")
            for k, n in stale:
                print("  %s / %s / %s ×%d" % (k[0], k[1] or "-", k[2], n))
        return 0

    print("静默点扫描：except-pass %d 处（白名单 %d，未列入 %d）｜ continue %d 处（信息性）"
          % (len(severe), len(severe) - len(bad), len(bad), n_cont))
    by_file = {}
    for r in bad:
        by_file.setdefault(r["file"], []).append(r)
    for f in sorted(by_file):
        print("  %-28s %d 处  L%s" % (f, len(by_file[f]),
                                      ",".join(str(x["line"]) for x in by_file[f][:12])))
    if legacy_hits:
        print("  提示：%d 处仍靠旧的行号白名单匹配（建议 --migrate 换成指纹）"
              % len(legacy_hits))
    if stale:
        print("  提示：%d 条白名单未匹配任何静默点（代码已改？）" % len(stale))
    print("")
    print("说明：未列入白名单 ≠ 一定有问题，但**没有任何理由就吞异常**，")
    print("      在留出集上会变成\"静默给错结论\"。要保留就写进 config/silent_allowlist.json 并填 reason。")

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump({"total": len(rows), "except_pass": len(severe),
                   "allowed": len(severe) - len(bad), "unlisted": len(bad),
                   "legacy_matched": len(legacy_hits),
                   "stale_allow": [{"key": list(k), "left": n} for k, n in stale],
                   "continue_info": n_cont, "rows": rows}, f, ensure_ascii=False, indent=2)
    print("清单：%s" % args.json)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
