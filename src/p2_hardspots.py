# -*- coding: utf-8 -*-
"""p2_hardspots.py — P2 难例规则【聚合兼容层】（2026-12-17 规则层拆分后）。

历史：A6/A7/A8/A9/C2/C3/C016/D1 全挤在本文件，改一条规则牵动所有调用方。
现在按域拆成纯规则小文件，本文件只做 re-export + C2 懒转发 + 自测入口：

  p2_config    CFG / _off / _DIA（唯一配置源）
  p2_grammar   A6 裸数范围 / A8 粘连拆分 / audit_text      → annot_grammar
  p2_noise     A7 连打 / C3 碎渣 / screen_token            → repair
  p2_struct    C016 零件号收紧                              → crosscheck
  p2_ambiguity D1 前缀歧义选短读
  p2_vertical  A9 竖排重读全套                              → render_channel / vector_curve
  p2_sweep     融合后统一清洗                               → chain
  vector_curve C2 矢量字转曲线补源（② 通道，独立文件）

调用方已改为直接 import 各自规则文件；本层仅为既有外部调用/测试保留同名符号。
函数体逐字搬迁，AST 校验与拆分前一致。纪律不变：不猜数、只收紧不放行、确定性纯函数。
"""
from p2_config import CFG, _DIA, _off  # noqa: F401
from p2_grammar import (audit_text, is_range_not_count,  # noqa: F401
                        split_count_leading, split_glued_dims)
from p2_noise import (_RE_SINGLE_LABEL, is_junk_fragment,  # noqa: F401
                      is_repeat_run_noise, screen_token)
from p2_struct import is_part_number_token  # noqa: F401
from p2_ambiguity import pick_digit_prefix_ambiguous  # noqa: F401
from p2_vertical import (a9_destructive, enhance_vertical_tokens,  # noqa: F401
                         is_vertical_box, re_read_vertical, vertical_run)
from p2_sweep import _bbox_inside, _split_item, sweep_items  # noqa: F401


# C2 懒转发导出名（__getattr__ 用；实现在 vector_curve）
_C2_EXPORTS = ("probe_outlined_pages", "cluster_paths_to_boxes", "render_box",
               "bbox_pt_to_px", "recover_vector_text")


def selfcheck():
    """内置用例（跟全景表逐条对应；本机跑 `python -m src.p2_hardspots`）。"""
    ok, bad = [], []

    def chk(name, cond):
        (ok if cond else bad).append(name)

    # A6
    chk("A6 范围", is_range_not_count("10-3.5") is True)
    chk("A6 范围~", is_range_not_count("6~15") is True)
    chk("A6 处数Ø放行", is_range_not_count("6-Ø7±0.1") is None)
    chk("A6 处数M放行", is_range_not_count("4-M6") is None)
    chk("A6 带公差放行", is_range_not_count("2-5.2±0.1") is None)
    c, code = split_count_leading("12 10-3.5")
    chk("A6 切编号", c == ["10-3.5"] and code == "12")
    chk("A6 真处数不切", split_count_leading("12 6-Ø7±0.1")[1] is None)
    # A7
    chk("A7 222", is_repeat_run_noise("222") is True)
    chk("A7 3333", is_repeat_run_noise("3333") is True)
    chk("A7 2026放行", is_repeat_run_noise("2026") is False)
    chk("A7 5.2放行", is_repeat_run_noise("5.2") is False)
    # A8
    chk("A8 粘连拆", split_glued_dims("10 15±0.3") == ["10", "15±0.3"])
    chk("A8 单值不拆", split_glued_dims("10±0.1") == ["10±0.1"])
    chk("A8 裸数不拆", split_glued_dims("10 15") == ["10 15"])
    chk("A8 螺纹不拆", split_glued_dims("M10×1.5") == ["M10×1.5"])
    # C3
    chk("C3 称", is_junk_fragment("称") is True)
    chk("C3 OA", is_junk_fragment("OA") is True)
    chk("C3 O A", is_junk_fragment("O A") is True)
    chk("C3 M6放行", is_junk_fragment("M6") is False)
    chk("C3 ∅5放行", is_junk_fragment("∅5") is False)
    chk("C3 数量放行", is_junk_fragment("数量") is False)
    chk("C3 代号放行", is_junk_fragment("代号") is False)
    # C016
    chk("C016 件号", is_part_number_token("26111A00262-01") is True)
    chk("C016 截断位", is_part_number_token("26111") is True)
    chk("C016 尺寸放行", is_part_number_token("650.6") is False)
    chk("C016 尺寸放行2", is_part_number_token("6-Ø7") is False)
    # D1
    t, c, n = pick_digit_prefix_ambiguous([("1650.6", 1.0), ("650.6", 0.99)], short_pref="650.6")
    chk("D1 选短读", t == "650.6" and c <= 0.85 and bool(n))
    # A9
    chk("A9 竖框", is_vertical_box([100, 100, 118, 320]) is True)
    chk("A9 横框放行", is_vertical_box([100, 100, 300, 118]) is False)
    chk("A9 接行", vertical_run("176-\n07±0.1") == "176-07±0.1")
    # 闸
    chk("闸 A7", screen_token("222", "尺寸")[0] == "箭头碎片")
    chk("闸 C3", screen_token("称", None)[0] == "OCR碎渣")
    chk("闸 放行M6", screen_token("M6", "编号") is None)
    return ok, bad


def __getattr__(name):
    if name in _C2_EXPORTS:
        import vector_curve
        return getattr(vector_curve, name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


if __name__ == "__main__":
    o, b = selfcheck()
    print("\n".join("  PASS %s" % x for x in o))
    for x in b:
        print("  FAIL %s" % x)
    print("p2_hardspots selfcheck: %d passed, %d failed" % (len(o), len(b)))
