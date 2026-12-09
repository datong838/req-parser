# -*- coding: utf-8 -*-
"""svc.py — 推理服务命令行（起 / 停 / 查 / 体检）。

    python scripts/svc.py status            # 现在谁在跑、显存多少、记账一致吗
    python scripts/svc.py up teleocr_l3     # 起一个常驻（调试/连续试图用）
    python scripts/svc.py up all            # 全起（一次性跑留出集）
    python scripts/svc.py down              # 全关 + 校验显存回落（**收工必做**）
    python scripts/svc.py doctor            # 这台机器现在能不能跑

纪律：`up` 是"借显存"，`down` 是"还显存"。借了不还 → gpu_lease 会报端口占用，
所以 `up` 之后必须 `down`；本脚本退出时**不会**替你关（那会让常驻失去意义）。
"""
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import svc  # noqa: E402


def _p(s):
    print(s)


def cmd_status(_args=None):
    rows = svc.status()
    g = svc.gpu_mib()
    _p("%-14s %-6s %-9s %-8s %-9s %s" % ("引擎", "端口", "监听", "显存", "运行", "一致性"))
    _p("-" * 74)
    for r in rows:
        _p("%-14s %-6d %-9s %-8s %-9s %s" % (
            r["engine"], r["port"],
            "是(pid %s)" % r["pid"] if r["listening"] else "否",
            "-", ("%ss" % int(r["uptime"])) if r["uptime"] else "-",
            r["consistency"]))
        if r["missing"]:
            _p("  ⚠ 缺文件: %s" % ", ".join(r["missing"]))
    _p("-" * 74)
    _p("GPU 占用: %s MiB" % g)
    bad = [r for r in rows if r["consistency"] != "ok"]
    if bad:
        _p("⚠ %d 个引擎记账与实况不一致 → `python scripts/svc.py down`" % len(bad))
    return 0 if not bad else 1


def cmd_up(args):
    targets = [r["engine"] for r in svc.registry()] if (not args or args[0] == "all") \
        else args
    g0 = svc.gpu_mib()
    for name in targets:
        try:
            r = svc.up(name)
            _p("✅ %-14s :%d  pid=%s  加载 %.1fs  显存 %s MiB（起前 %s）"
               % (r["engine"], r["port"], r["pid"], r["load_s"], r["vram_mib"], g0))
        except Exception as e:
            _p("❌ %-14s %s" % (name, e))
            return 1
    _p("\n收工记得: python scripts/svc.py down")
    return 0


def cmd_down(_args):
    for o in svc.down():
        _p("%-14s %s" % (o["engine"], o["action"] + (" pid=%s" % o.get("pid")
                                                     if o.get("pid") else "")))
    _p("GPU 占用: %s MiB（基线应已回落）" % svc.gpu_mib())
    return 0


def cmd_doctor(_args):
    checks = svc.doctor()
    fails = [c for c in checks if not c["ok"]]
    for c in checks:
        mark = "✅" if c["ok"] else "❌"
        _p("%s %-28s %s" % (mark, c["item"], c["path"]))
        if not c["ok"] and c["fix"]:
            _p("   → %s" % c["fix"])
    _p("\n%d/%d 通过" % (len(checks) - len(fails), len(checks)))
    return 0 if not fails else 2


def cmd_run(args):
    """会话式：一条命令内起服务 → 跑图 → 关服务（本环境唯一可靠的批量方式）。"""
    if len(args) < 2:
        _p("用法: svc.py run <engine> <image> [image...] [--task table] [--html]")
        return 2
    engine = args[0]
    rest = args[1:]
    task = None
    show_html = "--html" in rest
    if "--task" in rest:
        i = rest.index("--task")
        task = rest[i + 1]
        rest = rest[:i] + rest[i + 2:]
    images = [a for a in rest if not a.startswith("--")]
    g0 = svc.gpu_mib()
    res = svc.run_batch(engine, images, prompt_key=task)
    _p("%-22s %-9s %-7s %s" % ("图", "耗时", "结束", "结果"))
    _p("-" * 88)
    for r in res:
        st = r.get("structured")
        if st is None:
            verdict = "%d 字" % len(r["text"])
        elif st["ok"]:
            verdict = "表格 %d×%d / %d 条记录" % (st["n_rows"], st["n_cols"],
                                                 len(st["records"]))
        else:
            verdict = "无表：" + st["reason"]
        _p("%-22s %-9s %-7s %s" % (os.path.basename(r["image"]),
                                   "%ss" % r["elapsed_ocr"], r["finish_reason"], verdict))
        if r.get("truncated"):
            _p("   ⚠ 输出被 max_tokens 截断（finish=length）：结构可能不全")
        if st and st["ok"]:
            for rec in st["records"][:3]:
                _p("   · %s" % json.dumps(rec, ensure_ascii=False))
            if len(st["records"]) > 3:
                _p("   · … 共 %d 条" % len(st["records"]))
            if show_html:
                _p("   %s" % st["html"][:400])
    _p("-" * 88)
    _p("GPU: %s → %s MiB（服务已退）" % (g0, svc.gpu_mib()))
    return 0


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        _p(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    fn = {"status": cmd_status, "up": cmd_up, "run": cmd_run,
          "down": cmd_down, "doctor": cmd_doctor}.get(cmd)
    if not fn:
        _p("未知命令 %s" % cmd)
        return 2
    return fn(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
