# -*- coding: utf-8 -*-
"""p2_config.py — P2 难例规则层的唯一配置源（2026-12-17 规则层拆分）。

所有 p2_* 规则模块与 vector_curve 共用同一个 CFG 对象：环境变量口径只有一份。
本文件只 import 标准库，不依赖任何通道 / 路由 / 引擎 / 规则模块。
"""
import os


def _off(key, default="1"):
    return os.environ.get(key, default) not in ("0", "false", "False", "")


CFG = {
    "A6": _off("P2_A6"),
    "A7": _off("P2_A7"),
    "A8": _off("P2_A8"),
    "A9": _off("P2_A9"),
    "C2": _off("P2_C2"),
    "C3": _off("P2_C3"),
    "C016": _off("P2_C016"),
    "D1": _off("P2_D1"),
    # A9
    "A9_MIN_ASPECT": float(os.environ.get("P2_A9_ASPECT", "2.2")),
    "A9_MAX_W": float(os.environ.get("P2_A9_MAXW", "90")),
    # 重读不得改动已读出的数值语义（2026-12-10 `27/32.7`→`732.7` 事故闸）
    "A9_GUARD": _off("P2_A9_GUARD"),
    # A8
    "A8_MIN_GAP_PX": float(os.environ.get("P2_A8_GAP", "6")),
    # C2
    "C2_MIN_DRAWINGS": int(os.environ.get("P2_C2_MINDRAW", "100")),
    "C2_MAX_TEXT": int(os.environ.get("P2_C2_MAXTEXT", "20")),   # 2026-12-09：5 太紧——G68 L-1 有 10 个字符(标题栏)但 28687 条路径，同属字转曲线页
    "C2_EPS": float(os.environ.get("P2_C2_EPS", "6.0")),
    "C2_MIN_SAMPLES": int(os.environ.get("P2_C2_MINSAMP", "3")),
    "C2_MIN_SIDE": float(os.environ.get("P2_C2_MINSIDE", "4.0")),
    "C2_MAX_BOXES": int(os.environ.get("P2_C2_MAXBOX", "120")),
    "C2_DPI": int(os.environ.get("P2_C2_DPI", "300")),
    # A7
    "A7_MIN_RUN": int(os.environ.get("P2_A7_RUN", "3")),
    "FRAG_ZERO": _off("P2_FRAG_ZERO"),
    "FRAG_NUM": _off("P2_FRAG_NUM"),
    # D1
    "D1_CAP": float(os.environ.get("P2_D1_CAP", "0.85")),
}


_DIA = "ØφΦø∅⌀"
