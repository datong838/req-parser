# -*- coding: utf-8 -*-
"""watchdog.py — 显存纪律的崩溃兜底（G8 的第二道闸）。

设计前提（用户 2026-11-25）："纪律不一定会被遵守"。
lease 脚本的 finally 只能覆盖"正常/异常退出"，覆盖不了：
  - 进程被强杀（任务管理器/taskkill/OOM）
  - IDE 崩溃、断电、会话回收
  - 代码里忘了调 lease 直接起服务
所以需要**外部巡检**：谁都能随时跑一次，发现残留就清掉并报告。

用法：
  python scripts/watchdog.py            # 巡检 + 清理 + 报告
  python scripts/watchdog.py --dry-run  # 只报告不动手
  python scripts/watchdog.py --loop 60  # 每 60s 巡检一次（长任务期间用）

建议：把 --loop 模式挂成本项目的常驻守护（或计划任务每 5 分钟一次）。
"""
import os
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import guards  # noqa: E402

MAIN = "python -m src.pipeline"


def snapshot():
    """当前状态：显存 + 残留引擎进程。"""
    return {
        "vram_mib": guards.gpu_used_mib(),
        "orphans": guards.find_orphan_servers(),
        "ts": time.strftime("%H:%M:%S"),
    }


def check_once(dry_run=False, baseline=None):
    s = snapshot()
    n_killed = 0
    if s["orphans"] and not dry_run:
        n_killed = guards.kill_orphan_servers()
        time.sleep(2)
        s2 = snapshot()
        print("[watchdog %s] 清理 %d 个残留引擎 → 显存 %d → %d MiB"
              % (s["ts"], n_killed, s["vram_mib"], s2["vram_mib"]))
        s = s2
    else:
        print("[watchdog %s] 显存 %d MiB, 残留引擎 %d 个%s"
              % (s["ts"], s["vram_mib"], len(s["orphans"]),
                 ("（dry-run 未处理）" if s["orphans"] and dry_run else "")))
    if baseline is not None:
        try:
            guards.assert_gpu_released(baseline)
        except guards.DisciplineViolation as e:
            print("[watchdog] G8 违规: %s" % e)
            return 1
    return 0


def main():
    dry = "--dry-run" in sys.argv
    loop = None
    if "--loop" in sys.argv:
        loop = int(sys.argv[sys.argv.index("--loop") + 1])
    baseline = None
    if "--baseline" in sys.argv:
        baseline = int(sys.argv[sys.argv.index("--baseline") + 1])

    if loop:
        print("[watchdog] 常驻巡检，间隔 %ds（Ctrl+C 退出）" % loop)
        while True:
            check_once(dry_run=dry, baseline=baseline)
            time.sleep(loop)
    return check_once(dry_run=dry, baseline=baseline)


if __name__ == "__main__":
    sys.exit(main())
