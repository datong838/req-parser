# -*- coding: utf-8 -*-
"""代理对象内容差分（src/proxy_content.py）单元测试。

背景：`dxf_diff` 只比代理实体的 layer/bbox，看不到"框里的符号从平面度变成圆度"。
本模块解码 `proxy_graphic` 的文本后按**三段式配对**比较内容。

必须覆盖的拦截侧：
- 内容键先行 → 公差框不会被旁边的粗糙度符号"抢走"（早前 25mm 纯距离贪心的真实错配）
- 符号码位 `i → r` 必须被报出（真值 T01-6）
- 数值改了（0.02→0.05）配对后报"改成了什么"，而不是退化成增删
- 配不上的按类聚合、显式列出，不静默丢
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import proxy_content as pc  # noqa: E402

_n = [0]
_n_skip = [0]
_fail = []


def check(name, cond, detail=""):
    _n[0] += 1
    if cond:
        print("TEST %02d/-- PASS  %s" % (_n[0], name))
    else:
        print("TEST %02d/-- FAIL  %s  %s" % (_n[0], name, detail))
        _fail.append(name)


def skip(name, why):
    _n_skip[0] += 1
    print("SKIP -- %s（%s）" % (name, why))


def rec(texts, center=(100.0, 100.0), handle="H1"):
    """按文本内容造一条代理记录（kind/key 走真实逻辑，不手写）。"""
    r = {"handle": handle, "layer": "8符号标注层", "center": center,
         "texts": list(texts), "n_poly": 2, "n_hatch": 0}
    r["kind"] = pc.classify(r["texts"])
    r["key"] = pc.content_key(r)
    return r


# ============ 1. 分类 ============
check("分类: 形位公差框（符号码位+数值+基准）",
      pc.classify(["j", "i", "0.02", "m", "0.015", "A", "A"]) == "gdt_frame")
check("分类: 花键标注不被误判成公差框",
      pc.classify(["6*\uf8fc9 EQS", "v", "\uf8fc18", "x", "2"]) == "spline",
      pc.classify(["6*\uf8fc9 EQS", "v", "\uf8fc18", "x", "2"]))
check("分类: 倒角 C0.5", pc.classify(["C0.5"]) == "chamfer")
check("分类: 基准字母", pc.classify(["A"]) == "datum")
check("分类: 粗糙度", pc.classify(["Ra 3.2"]) == "roughness")
check("分类: 锥度", pc.classify(["1:10"]) == "taper")
check("分类: 中文杂字 → other", pc.classify(["技术要求"]) == "other")
check("分类: 空 → other", pc.classify([]) == "other")

# ============ 2. 文本归一 ============
check("归一: 私有区字符被剥离（clean_text）",
      pc.clean_text("\uf8fc0.02") == "0.02", repr(pc.clean_text("\uf8fc0.02")))
check("归一: 比较时私有区折叠为 □（保留'有没有符号'）",
      pc._cmp_text("6*\uf8fc9 EQS") == "6*\u25a19 EQS", repr(pc._cmp_text("6*\uf8fc9 EQS")))
check("归一: 连续私有区只折叠成一个 □",
      pc._cmp_text("a\uf8fc\uf8fdb") == "a\u25a1b", repr(pc._cmp_text("a\uf8fc\uf8fdb")))

# ============ 3. 配对：内容键先行 ============
# 3.1 码位变化（i→r），框整体挪 18mm —— 必须配上，并报出改成了什么
A = [rec(["j", "i", "0.02", "m", "0.015", "A", "A"], (347.2, 216.7), "A1")]
B = [rec(["j", "r", "0.02", "m", "0.015", "A", "A"], (339.3, 200.4), "B1")]
d = pc.diff_proxies(A, B, (0, 0), (0, 0))
check("配对: 挪 18mm 仍按内容键配上", d["pairs"] == 1 and not d["only_a"] and not d["only_b"],
      str((d["pairs"], len(d["only_a"]), len(d["only_b"]))))
check("配对: 报出码位变化 i→r", len(d["findings"]) == 1
      and "i" in d["findings"][0]["removed"] and "r" in d["findings"][0]["added"],
      str(d["findings"]))
check("配对: 文案含箭头与'需字库解释'",
      "'i' → 'r'" in d["findings"][0]["text"] and "字库" in d["findings"][0]["text"],
      d["findings"][0]["text"])

# 3.2 跨类绝不配对：公差框旁边就有个粗糙度符号（当初错配的场景）
A2 = [rec(["j", "i", "0.02", "A"], (100.0, 100.0), "A1"),
      rec(["Ra 3.2"], (105.0, 100.0), "A2")]
B2 = [rec(["j", "r", "0.02", "A"], (100.0, 100.0), "B1"),
      rec(["Ra 3.2"], (105.0, 100.0), "B2")]
d2 = pc.diff_proxies(A2, B2, (0, 0), (0, 0))
kinds = {f["kind"] for f in d2["findings"]}
check("配对: 只报公差框，不把粗糙度误配进来", kinds == {"gdt_frame"}, str(kinds))
check("配对: 粗糙度内容相同 → 无发现", len(d2["findings"]) == 1, str(d2["findings"]))

# 3.3 数值本身改了（同数值个数）→ 第三段配对，报"改成什么"
A3 = [rec(["j", "0.02", "A"], (100.0, 100.0), "A1")]
B3 = [rec(["j", "0.05", "A"], (100.0, 100.0), "B1")]
d3 = pc.diff_proxies(A3, B3, (0, 0), (0, 0))
check("配对: 数值改了仍配上（不退化成增删）", d3["pairs"] == 1, str(d3["pairs"]))
check("配对: 报出 '0.02' → '0.05'", "'0.02' → '0.05'" in d3["findings"][0]["text"],
      d3["findings"][0]["text"])

# 3.4 内容相同、只是位移 → 配对但不出发现
A4 = [rec(["C0.5"], (100.0, 100.0), "A1")]
B4 = [rec(["C0.5"], (115.0, 102.0), "B1")]
d4 = pc.diff_proxies(A4, B4, (0, 0), (0, 0))
check("配对: 仅位移 → 0 发现", d4["pairs"] == 1 and d4["findings"] == [], str(d4["findings"]))

# 3.5 配不上 → 按类聚合一行，数量与样例齐全
A5 = [rec(["j", "0.02", "A"], (100, 100), "A1"),
      rec(["h", "0.025", "C"], (200, 100), "A2"),
      rec(["b", "0.05", "B"], (300, 100), "A3")]
d5 = pc.diff_proxies(A5, [], (0, 0), (0, 0))
check("配不上: 汇总成 1 行（同类聚合）", len(d5["findings"]) == 1, str(d5["findings"]))
check("配不上: 行内含数量 3 与类别名",
      "3 个形位公差框" in d5["findings"][0]["text"], d5["findings"][0]["text"])

# 3.6 kinds 过滤：粗糙度交给 symbol_probe，不在这里重复评
A6 = [rec(["Ra 3.2"], (100, 100), "A1")]
B6 = [rec(["Ra 6.3"], (100, 100), "B1")]
d6 = pc.diff_proxies(A6, B6, (0, 0), (0, 0), kinds=("gdt_frame", "datum"))
check("过滤: 排除的类别不产生发现", d6["findings"] == [], str(d6["findings"]))

# 3.7 顺序无关（确定性）
import random  # noqa: E402
shuffled = A5[:]
random.Random(3).shuffle(shuffled)
d7 = pc.diff_proxies(shuffled, [], (0, 0), (0, 0))
check("确定性: 输入顺序不影响结论", d7["findings"][0]["text"] == d5["findings"][0]["text"],
      d7["findings"][0]["text"])

# ============ 4. 接口约束 ============
try:
    pc.extract([])
    _miss = False
except TypeError:
    _miss = True
check("接口: 漏传 doc 直接报错（不留静默默认）", _miss)
check("接口: 空实体流 → 空结果", pc.extract([], None) == ([], {}))

# ============ 5. 真实数据回归 ============
def _real_dxf():
    try:
        import settings
        root = settings.get("samples_root")
    except Exception:
        root = ""
    if not root:
        return None
    p = os.path.join(root, "工程图审核", "CAD图纸集_T01-T05.dxf")
    return p if os.path.exists(p) else None


path = _real_dxf()
if path is None:
    skip("真实图纸回归（T01 公差框码位）", "样本文件不存在")
else:
    import ezdxf  # noqa: E402
    import dxf_diff as xd  # noqa: E402

    doc = ezdxf.readfile(path)
    frames = xd.split_by_frames(doc.modelspace())
    recs = [pc.extract(f["entities"], doc)[0] for f in frames]

    d15 = pc.diff_proxies(recs[0], recs[4], frames[0]["origin"], frames[4]["origin"],
                          kinds=pc and ("gdt_frame", "datum", "chamfer", "spline"))
    changes = [f for f in d15["findings"] if f.get("removed") or f.get("added")]
    adds = [f for f in d15["findings"] if "仅" in f["text"]]
    check("真实 T01: 恰有 1 处公差框内容变化", len(changes) == 1,
          str([f["text"] for f in d15["findings"]]))
    check("真实 T01: 变化是码位 i → r（真值 T01-6）",
          changes and changes[0]["removed"] == ["i"] and changes[0]["added"] == ["r"],
          str(changes[:1]))
    check("真实 T01: 另有 1 行汇总新增公差框（3 个）",
          len(adds) == 1 and "3 个形位公差框" in adds[0]["text"],
          str([f["text"] for f in adds]))

    d23 = pc.diff_proxies(recs[1], recs[2], frames[1]["origin"], frames[2]["origin"],
                          kinds=("gdt_frame", "datum", "chamfer", "spline"))
    check("真实 T02: 两版代理内容一致 → 0 发现（不误报）", d23["findings"] == [],
          str([f["text"] for f in d23["findings"]]))

print("-" * 44)
print("PROXY TEST %d/%d%s" % (_n[0] - len(_fail), _n[0],
                              "" if not _fail else "  失败: %s" % ", ".join(_fail)))
if _n_skip[0]:
    print("（跳过 %d 项：样本缺失）" % _n_skip[0])
sys.exit(0 if not _fail else 1)
