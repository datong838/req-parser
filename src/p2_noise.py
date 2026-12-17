# -*- coding: utf-8 -*-
"""p2_noise.py — 噪声碎渣规则（A7 同数字连打 / C3 无意义碎渣），从 p2_hardspots 拆出。

调用方：repair.plausibility、sweep_items（A7）。函数体与拆分前逐字一致。
只依赖 p2_config，不 import 通道 / 路由 / 引擎 / 其它规则模块。
"""
import re

from p2_config import CFG, _DIA


_RE_SINGLE_LABEL = re.compile(r"^[A-Za-zØ∅φΦ⌀]$|^[一二三四五六七八九十]$|^[A-Z]$")


_RE_REPEAT_RUN = re.compile(r"^(\d)\1{2,}$")


_RE_YEAR = re.compile(r"^(19|20)\d{2}$")


def is_repeat_run_noise(text):
    """A7：True=该判废（进噪声桶留痕，不进人工队列）。"""
    if not CFG["A7"]:
        return False
    t = (text or "").strip()
    if len(t) < CFG["A7_MIN_RUN"]:
        return False
    if not _RE_REPEAT_RUN.match(t):
        return False
    if _RE_YEAR.match(t):          # 2026 这种年份别杀
        return False
    return True


_C3_KEEP_WORDS = set(
    "数量 代号 材料 名称 备注 比例 日期 图号 页次 页码 共 第 张 页 技术要求 视图 重量 "
    "设计 制图 审核 批准 工艺 标准化 标记 处数 分区 更改 文件号 签名 年月日 企业 阶段".split()
)


_RE_C3_LETTERS = re.compile(r"^[A-Za-z]{1,2}$")


_RE_C3_LETTER_SPACE = re.compile(r"^[A-Za-z]\s[A-Za-z]$")


_RE_C3_CODE = re.compile(r"^(?:[A-Za-z]{1,2}\d{1,3}|\d{1,2}[A-Za-z]{1,2})$")


_RE_C3_CJK = re.compile(r"[\u4e00-\u9fa5]")


def is_junk_fragment(text):
    """C3：True=没意义的碎渣，出队（记 reason）。只吃「1~2 个字母」和「单个无意义汉字」。"""
    if not CFG["C3"]:
        return False
    t = (text or "").strip()
    if not t or len(t) > 3:
        return False
    if any(ch.isdigit() for ch in t):        # 带数字的一律不碰（M6/∅5/0.5 归 grammar 管）
        return False
    if any(ch in t for ch in _DIA + "±+°#"):
        return False
    if _RE_C3_CODE.match(t):
        return False
    if t in _C3_KEEP_WORDS:
        return False
    cjk = _RE_C3_CJK.findall(t)
    if len(cjk) == 1 and len(t) <= 2:        # `称`、`、称`
        return True
    if _RE_C3_LETTERS.match(t) and len(t) == 2 and t.upper() in ("OA", "AO", "OO"):
        return True
    if _RE_C3_LETTER_SPACE.match(t) and t.upper().replace(" ", "") in ("OA", "AO", "OO"):
        return True
    return False


def screen_token(text, existing_plausible=None):
    """A7 + C3 的一道闸。返回 None 表示放行（交原逻辑），否则返回 (kind, reason) 判废。

    `existing_plausible` 是 repair.plausibility 原本就判 True 的短路位：
    原本判「尺寸/编号/日期」的，**A7/C3 不许把它们翻掉**（只收紧原判废的那堆）。
    """
    if existing_plausible and existing_plausible in ("尺寸", "编号", "日期"):
        # 唯一例外：A7 的纯数字连打连 _RE_DIM 都过得了（'222' 是合法尺寸形态），这里要拦
        if is_repeat_run_noise(text):
            return "箭头碎片", "P2_A7_重复数字连打:%s" % (text or "").strip()
        return None
    if is_repeat_run_noise(text):
        return "箭头碎片", "P2_A7_重复数字连打:%s" % (text or "").strip()
    if is_junk_fragment(text):
        return "OCR碎渣", "P2_C3_无意义碎片:%s" % (text or "").strip()
    return None
