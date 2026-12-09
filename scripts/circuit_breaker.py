# -*- coding: utf-8 -*-
"""circuit_breaker — 熔断：三个可观测信号，任一触发即停（方案 §5.5 / 表15 R10）。

R10 反例原话：故意让主线连续 9 小时只提交 audit 目录 → 熔断脚本第 8 小时
状态栏告警「你在分支里」。没接进日常视线，等于没有。

本项目没有 git，三个信号换成等价的可观测物
------------------------------------------
    方案                本项目
    WIP > 2             state/wip.md 里登记的条目数
    今日分支耗时 > 1h     state/timesheet.csv 里 branch 列的当日合计
    主线 8 小时无提交     src/ 下主线模块的最新 mtime（文件系统时间）

第三条最狠也最公平：它不判断你在干什么，只看"主线多久没被碰过"。
A② 那 5 小时会被它在第 8 小时准时打断，而不是晚上复盘时才后悔。

**缺数据时不许当成 0**：timesheet 没填 → 输出"未记录"，并把它算作触发
（因为"没记录"本身就是信号：你不知道时间花哪了）。这比默认 0 诚实。

用法：
    python scripts/circuit_breaker.py            # 打印告警（有告警 → 退出码 1）
    python scripts/circuit_breaker.py --json out/circuit.json
"""

import argparse
import csv
import datetime
import io
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
STATE = os.path.join(ROOT, "state")
WIP_FILE = os.path.join(STATE, "wip.md")
TS_FILE = os.path.join(STATE, "timesheet.csv")
LINEAGE = os.path.join(ROOT, "config", "lineage.json")

MAINLINE_SILENT_H = 8.0     # 方案 §5.5
BRANCH_HOURS_MAX = 1.0
WIP_MAX = 2


def read_wip():
    """→ (count, items, n_mainline)。文件不存在 → (None, [], None)。

    只数「## 进行中」到下一个 `##` 之间的列表项：已完成的不算 WIP，
    否则"把干过的都写进 WIP"会让告警永远红，然后所有人学会忽略它。

    2026-11-26 D-008 清偿：条目里含「主线」标记的单独计数（方案 §5.2
    开工③ 是 WIP≤2 **且主线≤1**——两个"One Thing"同开，WIP 仍是 2，
    旧判法不叫）。条目没写「主线/分支」的只进总数不进主线数：
    无法分类就明说，不猜（与判据纪律同源）。
    """
    if not os.path.exists(WIP_FILE):
        return None, [], None
    items, inside = [], False
    n_main = 0
    for line in io.open(WIP_FILE, encoding="utf-8"):
        s = line.rstrip()
        if s.startswith("## "):
            inside = ("进行中" in s)
            continue
        if inside and (s.strip().startswith("-") or s.strip().startswith("*")):
            t = s.strip().lstrip("-* ").strip()
            items.append(t)
            if "主线" in t:
                n_main += 1
    return len(items), items, n_main


def read_timesheet(today=None):
    """→ {"mainline":h, "branch":h, "toil":h} 两字母键；文件缺失 → None。"""
    if not os.path.exists(TS_FILE):
        return None
    today = today or datetime.date.today()
    tot = {"mainline": 0.0, "branch": 0.0, "toil": 0.0}
    with io.open(TS_FILE, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            d = (row.get("date") or "").strip()
            if d != today.isoformat():
                continue
            for k in tot:
                try:
                    tot[k] += float(row.get(k) or 0)
                except (TypeError, ValueError):
                    pass
    return tot


def last_mainline_touch():
    """主线模块的最新 mtime（秒）。→ (epoch, 模块名) 或 (None, None)。"""
    with io.open(LINEAGE, encoding="utf-8") as f:
        conf = json.load(f)
    names = set(conf.get("mainline") or [])
    newest, who = None, None
    for dirpath, dirnames, filenames in os.walk(SRC):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, SRC).replace("\\", "/")
            base = rel[:-3].split("/")[-1]
            if base not in names and rel[:-3] not in names:
                continue
            m = os.path.getmtime(p)
            if newest is None or m > newest:
                newest, who = m, rel
    return newest, who


def read_budget():
    """→ {"remaining", "in_cooldown", "total"} 或 None（未建账）。"""
    p = os.path.join(ROOT, "state", "budget.json")
    if not os.path.exists(p):
        return None
    try:
        b = json.load(io.open(p, encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return {"remaining": max(0, int(b.get("total") or 0) - len(b.get("used") or [])),
            "in_cooldown": bool(b.get("in_cooldown")), "total": b.get("total")}


def breaker(now=None, wip=None, ts=None, last_main=None, budget=None,
            n_mainline=None):
    """纯函数：输入都是可注入的，测试不必造真实文件。→ alerts[]

    第四个信号（方案 §5.5 第 4 条）：错误预算耗尽且不在冷却期。
    注意它说的是"本波只许还债"，不是"不许干活"——惩罚是停止开新功能。
    """
    now = now or datetime.datetime.now()
    alerts = []

    if wip is None:
        alerts.append("WIP 未记录（state/wip.md 不存在）：不知道手上有几件事，"
                      "先写下来再动手")
    elif wip > WIP_MAX:
        alerts.append("WIP=%d > %d：先砍到 %d 再说话" % (wip, WIP_MAX, WIP_MAX))
    # D-008：主线 ≤ 1（两个 One Thing 同开 = 承诺超载，WIP 总数看不出）
    if n_mainline is not None and n_mainline > 1:
        alerts.append("主线 WIP=%d > 1：两个『One Thing』同时在跑——"
                      "先做完一个再开下一个（方案 §5.2 开工③）" % n_mainline)

    if ts is None:
        alerts.append("工时未记录（state/timesheet.csv 不存在）：今日主线占比无从判断")
    elif ts.get("branch", 0) > BRANCH_HOURS_MAX:
        alerts.append("今日分支已耗 %.1fh > %.0fh 配额 → 立即切回主线"
                      % (ts["branch"], BRANCH_HOURS_MAX))

    if budget is None:
        alerts.append("错误预算未建账（state/budget.json 不存在）：额度无限等于没有约束")
    elif budget.get("remaining", 1) <= 0 and not budget.get("in_cooldown"):
        alerts.append("错误预算耗尽（余 0）：本波进入还债期，分支冻结含例外通道")

    if last_main is None:
        alerts.append("找不到主线模块（config/lineage.json 的 mainline 为空？）")
    else:
        gap = (now.timestamp() - last_main) / 3600.0
        if gap > MAINLINE_SILENT_H:
            alerts.append("主线 %.1f 小时没被碰过（>%.0fh）：你在分支里。"
                          "开 INTAKE 登记，关编辑器，睡。"
                          % (gap, MAINLINE_SILENT_H))
    return alerts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "out", "circuit.json"))
    ap.add_argument("--now", default=None, help="ISO 时间，测试用")
    args = ap.parse_args()

    now = (datetime.datetime.fromisoformat(args.now) if args.now
           else datetime.datetime.now())
    wip, items, n_main = read_wip()
    ts = read_timesheet(now.date())
    last, who = last_mainline_touch()
    bstate = read_budget()
    alerts = breaker(now, wip, ts, last, bstate, n_mainline=n_main)

    gap_h = round((now.timestamp() - last) / 3600.0, 1) if last else None
    print("熔断检查 @ %s" % now.strftime("%Y-%m-%d %H:%M"))
    print("  WIP：%s" % ("未记录" if wip is None else "%d 项 %s" % (wip, items)))
    print("  今日工时：%s" % ("未记录" if ts is None
                            else "主线 %.1fh / 分支 %.1fh / Toil %.1fh"
                            % (ts["mainline"], ts["branch"], ts["toil"])))
    print("  主线最近改动：%s（%s 小时前）"
          % (who or "—", gap_h if gap_h is not None else "—"))
    print("  错误预算：%s" % ("未建账" if bstate is None
                            else "余 %d / %s%s" % (bstate["remaining"], bstate["total"],
                                                   "（还债期）" if bstate["in_cooldown"] else "")))
    print("")
    if alerts:
        for a in alerts:
            print("  ⛔ %s" % a)
        print("")
        print("（有告警不等于做错事，等于该停下来登记一下。方案 §5.5 打断协议："
              "①不当场答 ②写 INTAKE ③阻塞才走 EXEMPT ④约定波次 ⑤回主线）")
    else:
        print("  ✅ 三个信号都正常")

    payload = {"schema": "CircuitBreaker/1", "now": now.isoformat(),
               "wip": wip, "wip_items": items, "timesheet": ts,
               "last_mainline": who, "hours_since_mainline": gap_h,
               "budget": bstate, "alerts": alerts}
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with io.open(args.json, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("清单：%s" % args.json)
    return 0 if not alerts else 1


if __name__ == "__main__":
    sys.exit(main())
