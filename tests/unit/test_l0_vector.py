# -*- coding: utf-8 -*-
"""test_l0_vector.py — A28：矢量件"文字已转曲线"必须在 L0 判死。

真样本在 `out/layers_batch2_fix/`（38MB、5390 实体、0 文字），单测不依赖大文件：
用 ezdxf 现造极小 DXF，覆盖三条判据 + 一条踩过的坑（子串误判）。
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import ezdxf  # noqa: E402
import l0_vector  # noqa: E402
import l0_router  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def make_dxf(path, lines=0, texts=0):
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for i in range(lines):
        y = i * 2.0
        msp.add_line((0, y), (100, y))
    for i in range(texts):
        msp.add_text("技术要求 %d" % i, dxfattribs={"height": 2.5}).set_placement((10, 10 + i * 5))
    doc.saveas(path)
    return path


with tempfile.TemporaryDirectory() as td:
    simple = make_dxf(os.path.join(td, "simple.dxf"), lines=3)
    outlined = make_dxf(os.path.join(td, "outlined.dxf"), lines=600)
    with_text = make_dxf(os.path.join(td, "with_text.dxf"), lines=600, texts=2)

    p1 = l0_vector.probe(simple)
    check("探针: 简单图(<500 实体)不判转曲线",
          p1["entities"] == 3 and p1["texts"] == 0 and not p1["outlined"], str(p1))

    p2 = l0_vector.probe(outlined)
    check("探针: 600 实体 0 文字 → 判转曲线",
          p2["entities"] == 600 and p2["texts"] == 0 and p2["outlined"], str(p2))

    p3 = l0_vector.probe(with_text)
    check("探针: 有文字实体 → 不判转曲线",
          p3["texts"] == 2 and not p3["outlined"], str(p3))

    # 踩过的坑：`AcDbTextStyleTableRecord` 含子串 "AcDbText"，
    # 首版子串扫描把两个纯曲线件误判"有文字"，A28 等于没修。
    check("快扫: 样式表名里的 AcDbText 不算文字实体",
          l0_vector._has_text_marker(outlined) is False)
    check("快扫: 真有 TEXT 实体能认出", l0_vector._has_text_marker(with_text) is True)

    r = l0_router.route(outlined)
    check("路由: 转曲线件 → L0_RENDER + A013",
          r["route"] == "L0_RENDER" and r.get("primary") == "A013_VECTOR_TEXT_OUTLINED",
          str(r.get("primary")))
    r2 = l0_router.route(with_text)
    check("路由: 正常矢量件仍走 L0_VECTOR", r2["route"] == "L0_VECTOR", r2["route"])

    bad = os.path.join(td, "bad.dxf")
    with open(bad, "wb") as f:
        f.write(b"not a dxf at all\r\n")
    p4 = l0_vector.probe(bad)
    check("探针: 坏文件给 error 不抛（调用方 fail-open）",
          p4["error"] and not p4["outlined"], str(p4))
    r3 = l0_router.route(bad)
    check("路由: 坏 DXF 保持 L0_VECTOR（不因探针失败推进 OCR）",
          r3["route"] == "L0_VECTOR", r3["route"])


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("L0_VECTOR TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
