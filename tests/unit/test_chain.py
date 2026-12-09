# -*- coding: utf-8 -*-
"""test_chain.py — 业务链路里两个"最容易错且不用 GPU 就能测"的点。

1. 坐标换算：PDF 文本层是 pt，L1/L2 是 300dpi 像素；不换算就聚不到一起。
2. 交付闸门：弃权通道的 length 不该拦交付；真截断必须拦。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import chain  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# 1) 坐标换算：841.9pt（A4 横）→ 3508px @300dpi
w = chain.scale_bbox([0, 0, 841.9, 595.3], 300)[2]
check("pt→px 换算正确（841.9pt→3508px）", abs(w - 3508) < 2, str(w))
check("scale_bbox 保持 4 个分量", len(chain.scale_bbox([1, 2, 3, 4], 300)) == 4)

# 2) 闸门：正常收尾 → 无阻断
ok = {"pdf_text": {"finish": "stop"}, "hunyuan_l2": {"finish": "stop"},
      "teleocr_l3": {"finish": "stop", "truncated_zones": []}}
check("全 stop 可交付", chain.gate_finish(ok) == [], str(chain.gate_finish(ok)))

# 3) 闸门：弃权通道的 length 不拦（弃权本来就不进三票）
abst = {"pdf_text": {"finish": "stop"},
        "hunyuan_l2": {"finish": "length", "abstain": "degenerate"},
        "teleocr_l3": {"finish": "stop"}}
check("弃权通道的 length 不拦交付", chain.gate_finish(abst) == [],
      str(chain.gate_finish(abst)))

# 4) 闸门：非弃权的 length 必须拦（fail-closed，不给半份契约）
trunc = {"paddle_l1": {"finish": "stop"},
         "hunyuan_l2": {"finish": "length"},
         "teleocr_l3": {"finish": "stop"}}
b = chain.gate_finish(trunc)
check("真截断必须拦", b == ["hunyuan_l2:length"], str(b))

# 5) 闸门：L3 有区被截断且未弃权 → 拦
l3tr = {"pdf_text": {"finish": "stop"},
        "teleocr_l3": {"finish": "stop", "truncated_zones": ["notes"]}}
b = chain.gate_finish(l3tr)
check("L3 分区截断必须拦", b == ["l3:notes:length"], str(b))

# 6) 全部通道弃权时，不因"没有 finish"而误放行（由 no_evidence 兜底，此处只保证不抛）
allab = {"hunyuan_l2": {"finish": "length", "abstain": "degenerate"},
         "teleocr_l3": {"finish": "stop", "truncated_zones": []}}
check("全弃权时闸门不报错", chain.gate_finish(allab) == [], str(chain.gate_finish(allab)))


# 7) 通道处置：退化优先于截断；截断=整通道弃权
check("退化判 degenerate", chain.channel_disposition("length", degenerate=True) == "degenerate")
check("stop 可用", chain.channel_disposition("stop") is None)
check("非退化截断判 truncated", chain.channel_disposition("length") == "truncated")
check("散文判 prose", chain.channel_disposition("stop", prose=True) == "prose")
check("退化且 stop 也不可用",
      chain.channel_disposition("stop", degenerate=True) == "degenerate")


# 8) 表格计数：契约 counts 与 extra.tables 的唯一口径（RP-02 链路冒烟）
tc = chain.table_counts([{"usable": True}, {"usable": False}, {}])
check("表格计数：区数/可用数", tc == {"table_zones": 3, "table_usable": 1}, str(tc))
check("表格计数：空列表 → 0/0",
      chain.table_counts([]) == {"table_zones": 0, "table_usable": 0})
check("表格计数：None → 0/0（不因缺表抛异常）",
      chain.table_counts(None) == {"table_zones": 0, "table_usable": 0})
check("表格计数：usable 必须是 True 才算（真值不算）",
      chain.table_counts([{"usable": 1}])["table_usable"] == 0)


def main():
    ok_n = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("CHAIN TEST %d/%d" % (ok_n, len(results)))
    return 0 if ok_n == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
