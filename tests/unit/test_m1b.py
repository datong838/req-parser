# -*- coding: utf-8 -*-
"""test_m1b.py — M1b 入口拦截：四类脏数据处置 + 去重打簇。

不加载模型、不占 GPU。用临时生成的真 PDF，不依赖外部样本。
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import m1b  # noqa: E402
import pymupdf  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def make_pdf(path, text="零件图 文件编号 FM-RD-049 材料 6063-T5 比例 1:4"):
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    pg.insert_text((300, 520), text, fontsize=12)
    doc.save(path)
    doc.close()


with tempfile.TemporaryDirectory() as td:
    good = os.path.join(td, "A-001.pdf")
    make_pdf(good)
    copy = os.path.join(td, "A-001_copy.pdf")
    shutil.copy2(good, copy)

    # 1) 正常件进队列
    it = m1b.admit(good)
    check("正常件 admission=QUEUE", it["admission"] == m1b.ADMIT_QUEUE, it["admission"])
    check("正常件无脏标记", it["dirty"] == [], str(it["dirty"]))
    check("正常件给出 route 与 cls", bool(it["route"]) and bool(it["cls"]),
          "%s/%s" % (it["route"], it["cls"]))

    # 2) 不存在 → fail-closed REJECT（不抛异常）
    miss = m1b.admit(os.path.join(td, "nope.pdf"))
    check("缺文件 fail-closed 到 REJECT", miss["admission"] == m1b.ADMIT_REJECT)
    check("缺文件带原因", "不存在" in miss["why"], miss["why"])

    # 3) 打不开的 PDF（伪造成 PDF 头）→ REJECT
    bad = os.path.join(td, "broken.pdf")
    with open(bad, "wb") as f:
        f.write(b"%PDF-1.4\n not really a pdf")
    br = m1b.admit(bad)
    check("损坏 PDF 判 REJECT", br["admission"] == m1b.ADMIT_REJECT, br["admission"])

    # 4) 真重复：字节相同 → 第二件 DUPLICATE，且不进队列
    batch = m1b.admit_batch([good, copy], deep=False)
    adm = [x["admission"] for x in batch["items"]]
    check("字节相同判重复", adm == [m1b.ADMIT_QUEUE, m1b.ADMIT_DUPLICATE], str(adm))
    check("重复件指向原件", batch["items"][1].get("duplicate_of") == os.path.abspath(good),
          str(batch["items"][1].get("duplicate_of")))
    check("去重收益可统计", batch["stats"]["dedup_saved"] == 1, str(batch["stats"]))

    # 5) 第三方来源 → SUPPLEMENTARY（只打标，仍进队列但永不进依据链）
    forum = os.path.join(td, "论坛下载-某图纸.pdf")
    shutil.copy2(good, forum)
    fi = m1b.admit(forum)
    check("论坛来源判 SUPPLEMENTARY", fi["admission"] == m1b.ADMIT_SUPPLEMENTARY, fi["admission"])
    check("SUPPLEMENTARY 仍进队列（不静默丢）", fi["admission"] != m1b.ADMIT_REJECT)

    # 6) 假文本层（PSEUDO）→ DEGRADED（等同 OCR 单通道）
    # 路由唯一源：入口拦截不再直接调文本层探针，而是读 l0_router.route() 的结论。
    orig = m1b.l0_router.route
    try:
        m1b.l0_router.route = lambda *a, **k: {
            "route": "L0_RENDER",
            "meta": {"cls": "PSEUDO", "cls_why": "乱码", "pages": 1,
                     "read_ratio": 0.12, "fffd": 30, "pua": 4},
            "detail": "PSEUDO → L0_RENDER（乱码）"}
        p = m1b.admit(good)
    finally:
        m1b.l0_router.route = orig
    check("假文本层判 DEGRADED", p["admission"] == m1b.ADMIT_QUEUE_DEGRADED, p["admission"])
    check("DEGRADED 带直接证据", "read_ratio" in p["dirty_why"], p["dirty_why"])

    # 7) 疑似重复只标不删（历史事故：疑似当重复删过好样本）
    import dedup
    orig_group = dedup.group
    try:
        dedup.group = lambda fps, deep=False: ([], [[0, 1, "TEXT 0.91 疑似"]])
        b2 = m1b.admit_batch([good, copy], deep=False)
    finally:
        dedup.group = orig_group
    check("疑似重复不删件", all(x["admission"] == m1b.ADMIT_QUEUE for x in b2["items"]),
          str([x["admission"] for x in b2["items"]]))
    check("疑似重复留 suspect 痕迹", all(x.get("suspect") for x in b2["items"]))

    # 8) 非 PDF 走各自通道，不进文本层判据
    dxf = os.path.join(td, "x.dxf")
    open(dxf, "w").close()
    di = m1b.admit(dxf)
    check("DXF 走矢量通道", di["route"] == "L0_VECTOR" and di["cls"] is None, str(di["route"]))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("M1B TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
