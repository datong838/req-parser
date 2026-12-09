# -*- coding: utf-8 -*-
"""真值基线校验：检出率统计 + **标注与代码能力一致性检查**。

## 两种用途

1. **交付材料**：统计 32 条客户纠错点里，检出 / 未检出 / 不可达各多少，附证据。
2. **防退化**：`status=detected` 的条目都带 `expect`（关键字符串），
   校验它**必须出现在当前输出里**——否则说明"代码被改坏了"或"标注过期了"。
   这是唯一能防止"能力悄悄退化而没人发现"的机制。

## 用法

    python scripts/check_truth.py                      # 只校验 DXF 侧（快）
    python scripts/check_truth.py --with-pdf           # 含 PDF 侧（需跑 OCR，慢）
    python scripts/check_truth.py --json out/truth.json

## 设计要点

- **不自动"匹配"语义**：哪些条目算检出是**人工标注**的（语义匹配不可靠）。
  脚本只做两件事：统计 + 校验标注与输出是否还一致。
- 交叉校验失败 → **非 0 退出**（当作回归失败处理）。
- 未在输出里找到但标注为 detected，会打印该条目及其 expect，便于定位。
"""
import io
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

TRUTH = os.path.join(ROOT, "tests", "truth", "t01_t05_truth.json")
VALID_STATUS = ("detected", "missed", "unreachable")
DRAWINGS = ("T01", "T02", "T03", "T04", "T05")
PER_DRAWING = 6          # T02–T05 各 6 条
T01_COUNT = 8


def load_truth(path=TRUTH):
    with io.open(path, encoding="utf-8") as f:
        return json.load(f)


def deferred_enum():
    """能力边界名从 **契约 Schema** 读，不在脚本里另写一份。

    两处各写一份的结果是：契约改了 `deferred` 的名字，真值基线还按旧名统计，
    报表看起来正常、数字对不上（判据与实现不同源）。
    """
    import contract_v2
    try:
        return set(contract_v2.load_schema()["properties"]["deferred"]["items"]["enum"])
    except Exception:                      # noqa: BLE001
        return {"projection_inference", "shape_semantics"}


def validate_structure(doc):
    """结构校验：条数、图纸覆盖、编号连续、status 合法、detected 必须有 expect。

    2026-11-26 增：`expected_status`（缺口③划界）必须与 `deferred` 成对出现，
    且 `deferred` 的名字必须在契约 Schema 的枚举里——否则"划界"划到了一个
    契约里根本不存在的边界上，等于没划。
    """
    errs = []
    items = doc.get("items") or []
    if len(items) != 32:
        errs.append("条数应为 32，实际 %d" % len(items))

    enum = deferred_enum()
    seen = {}
    for it in items:
        d = it.get("drawing")
        n = it.get("no")
        if d not in DRAWINGS:
            errs.append("未知图纸代号 %r" % d)
            continue
        if not str(n).isdigit():
            errs.append("%s 的编号 %r 非数字" % (d, n))
            continue
        seen.setdefault(d, set()).add(int(n))
        st = it.get("status")
        if st not in VALID_STATUS:
            errs.append("%s-%s 的 status %r 不合法" % (d, n, st))
        if st == "detected" and not (it.get("expect") or "").strip():
            errs.append("%s-%s 标为 detected 但缺 expect（无法交叉校验）" % (d, n))
        if st in ("missed", "unreachable") and not (it.get("evidence") or "").strip():
            errs.append("%s-%s 标为 %s 但缺 evidence（无法说明原因）" % (d, n, st))

        # 能力边界标注
        es = it.get("expected_status")
        if es is not None:
            if es != "unknown":
                errs.append("%s-%s 的 expected_status 只能为 'unknown'，实际 %r"
                            % (d, n, es))
            if st == "detected":
                errs.append("%s-%s 标了 expected_status=unknown 又说 detected——"
                            "要么在猜，要么标注写反了" % (d, n))
            dep = it.get("deferred")
            if dep not in enum:
                errs.append("%s-%s 的 deferred=%r 不在契约枚举 %s 里"
                            % (d, n, dep, sorted(enum)))

    for d in DRAWINGS:
        want = T01_COUNT if d == "T01" else PER_DRAWING
        got = seen.get(d, set())
        if len(got) != want:
            errs.append("%s 应有 %d 条，实际 %d 条" % (d, want, len(got)))
        expect_nos = set(range(1, want + 1))
        if got and got != expect_nos:
            errs.append("%s 编号不连续：%s" % (d, sorted(got)))
    return errs


def collect_output_text(dxf_path, with_pdf=False, pdf_ok=None, pdf_ng=None):
    """收集输出文本，**按来源分开返回** (dxf_text, pdf_text)。

    必须分源：有的真值证据只在 PDF 侧（如花键符号——DXF 里是加密代理实体），
    合并成一个池子会掩盖"该来源没检出"的事实。
    """
    import run_audit as ra
    chunks = []
    r = ra.collect(dxf_path)
    for p in r["parts"]:
        chunks.append("零件 %s %s" % (p["drawing_no"], p["name"]))
        for f in p["findings"]:
            chunks.append("%s %s" % (f.get("check"), f.get("text")))
            # detail 也拼进去（expect 里可能匹配结构化字段）
            chunks.append(json.dumps(f.get("detail") or {}, ensure_ascii=False))

    dxf_text = "\n".join(chunks)
    pdf_text = ""
    if with_pdf and pdf_ok and pdf_ng:
        import run_diff as rd
        pr = rd.run(pdf_ok, pdf_ng)
        res = pr["result"]
        pchunks = []
        for key in ("changed", "missing", "extra"):
            for it in res.get(key, []):
                pchunks.append(json.dumps(it, ensure_ascii=False))
        pdf_text = "\n".join(pchunks)
    return dxf_text, pdf_text


def check_expect(doc, dxf_text, pdf_text="", with_pdf=False):
    """交叉校验：detected 条目的 expect 必须出现在**其声明的来源**输出里。

    expect_source: dxf / pdf  —— 证据只在某一条线时，必须按来源校验，
    否则会误报"能力退化"（实测：T01-3/T01-8 证据只在 PDF 侧）。

    返回 (fails, skipped)；skipped 为"未跑该来源"而跳过的条目。
    """
    fails, skipped = [], []
    for it in doc.get("items") or []:
        if it.get("status") != "detected":
            continue
        exp = (it.get("expect") or "").strip()
        if not exp:
            continue
        src = it.get("expect_source") or "either"
        if src == "pdf" and not with_pdf:
            skipped.append({"drawing": it["drawing"], "no": it["no"], "src": src})
            continue
        pool = ""
        if src in ("dxf", "either"):
            pool += dxf_text
        if src in ("pdf", "either"):
            pool += pdf_text
        if exp not in pool:
            fails.append({"drawing": it["drawing"], "no": it["no"],
                          "expect": exp, "src": src, "desc": it.get("desc")})
    return fails, skipped


def summarize(doc):
    """→ 两套口径同时给出：全量检出率 + 射程内检出率 + 能力边界占比。

    为什么要两个数：只报"射程内 79%"会让人以为整体 79%，
    只报"全量 72%"又看不出边界划在哪。**两个都报，边界单独披露**，
    这才叫划界（方案 §10 缺口③）；只报好看的数就是把不会的题从分母里偷偷划掉。
    """
    st = {"detected": 0, "missed": 0, "unreachable": 0}
    by_drawing = {}
    deferred = []
    for it in doc.get("items") or []:
        s = it.get("status")
        if s in st:
            st[s] += 1
        d = it.get("drawing")
        by_drawing.setdefault(d, {"detected": 0, "missed": 0, "unreachable": 0,
                                  "border": 0})
        if s in by_drawing[d]:
            by_drawing[d][s] += 1
        if it.get("expected_status") == "unknown":
            by_drawing[d]["border"] += 1
            deferred.append({"drawing": d, "no": it.get("no"),
                             "deferred": it.get("deferred"),
                             "desc": it.get("desc")})
    total = sum(st.values()) or 1
    n_def = len(deferred)
    in_scope = total - n_def
    return {"by_status": st, "by_drawing": by_drawing,
            "total": sum(st.values()),
            "detect_rate": round(st["detected"] / float(total), 4),
            "deferred_count": n_def,
            "deferred": deferred,
            "in_scope": in_scope,
            "detect_rate_in_scope": round(st["detected"] / float(in_scope), 4)
            if in_scope else 0.0,
            # 「能力边界覆盖率」= 落在已声明能力边界内的真值条目占比。
            # 定义写在这里，不靠口头解释：这个数变大说明边界变宽，不是变好。
            "border_share": round(n_def / float(total), 4)}


def render_summary(doc, summ):
    L = []
    L.append("真值基线校验 — %d 条纠错点" % summ["total"])
    L.append("=" * 70)
    L.append("检出 %d | 未检出 %d | 不可达 %d" %
             (summ["by_status"]["detected"], summ["by_status"]["missed"],
              summ["by_status"]["unreachable"]))
    L.append("检出率：全量 %.1f%%（%d/%d）｜射程内 %.1f%%（%d/%d）｜能力边界 %d 条（%.1f%%）"
             % (summ["detect_rate"] * 100, summ["by_status"]["detected"], summ["total"],
                summ["detect_rate_in_scope"] * 100, summ["by_status"]["detected"],
                summ["in_scope"], summ["deferred_count"], summ["border_share"] * 100))
    L.append("")
    L.append("按图纸：")
    for d in DRAWINGS:
        s = summ["by_drawing"].get(d, {})
        n = sum(s.get(k, 0) for k in ("detected", "missed", "unreachable")) or 1
        L.append("  %s  检出 %d/%d（%.0f%%）｜能力边界 %d｜未检出 %d｜不可达 %d"
                 % (d, s.get("detected", 0), n, s.get("detected", 0) / float(n) * 100,
                    s.get("border", 0),
                    s.get("missed", 0) - s.get("border", 0),
                    s.get("unreachable", 0)))
    L.append("")
    L.append("能力边界（expected_status=unknown，不计漏检）：")
    if not summ["deferred"]:
        L.append("  （无）")
    for it in summ["deferred"]:
        L.append("  %s-%s [%s] %s" % (it["drawing"], it["no"], it["deferred"],
                                      (it.get("desc") or "")[:40]))
    L.append("")
    L.append("未检出（技术上可检但未实现，且未划入能力边界）：")
    for it in doc.get("items") or []:
        if it.get("status") == "missed" and it.get("expected_status") != "unknown":
            L.append("  %s-%s %s" % (it["drawing"], it["no"], it.get("desc", "")[:40]))
            L.append("      原因：%s" % (it.get("evidence") or "")[:80])
    L.append("")
    L.append("不可达（有实测依据）：")
    for it in doc.get("items") or []:
        if it.get("status") == "unreachable":
            L.append("  %s-%s %s" % (it["drawing"], it["no"], it.get("desc", "")[:40]))
            L.append("      原因：%s" % (it.get("evidence") or "")[:80])
    return "\n".join(L)


def main():
    argv = sys.argv[1:]
    truth_path = TRUTH
    if "--truth" in argv:
        truth_path = argv[argv.index("--truth") + 1]
    doc = load_truth(truth_path)

    errs = validate_structure(doc)
    if errs:
        print("❌ 真值文件结构有问题：")
        for e in errs:
            print("   ·", e)
        return 1

    summ = summarize(doc)
    print(render_summary(doc, summ))

    # 交叉校验
    dxf_path = os.path.join(ROOT, "..", "工程实例", "工程图审核", "CAD图纸集_T01-T05.dxf")
    dxf_path = os.path.normpath(dxf_path)
    if not os.path.exists(dxf_path):
        print("\n⚠ 找不到 DXF，跳过交叉校验：%s" % dxf_path)
        return 0

    with_pdf = "--with-pdf" in argv
    pdf_ok = pdf_ng = None
    if with_pdf:
        base = os.path.dirname(dxf_path)
        pdf_ok = os.path.join(base, "T01_矩形花键套-正确图纸.pdf")
        pdf_ng = os.path.join(base, "T01_矩形花键套-错误图纸.pdf")

    print("\n[交叉校验] 检查 detected 条目的 expect 是否仍出现在输出里%s ..."
          % ("（含 PDF）" if with_pdf else "（仅 DXF）"))
    dxf_text, pdf_text = collect_output_text(dxf_path, with_pdf, pdf_ok, pdf_ng)
    fails, skipped = check_expect(doc, dxf_text, pdf_text, with_pdf)

    if skipped:
        print("\n[跳过] %d 条证据在 PDF 侧，本次未跑（加 --with-pdf 可校验）：%s"
              % (len(skipped), ", ".join("%s-%s" % (x["drawing"], x["no"])
                                        for x in skipped)))

    if fails:
        print("\n❌ 有 %d 条标注为 detected 但输出里找不到证据（能力退化或标注过期）："
              % len(fails))
        for f in fails:
            print("   · %s-%s [%s] expect=%r" % (f["drawing"], f["no"],
                                                f.get("src"), f["expect"]))
            print("     %s" % (f["desc"] or "")[:60])
        return 1
    n_checked = summ["by_status"]["detected"] - len(skipped)
    print("✅ %d 条 detected 已在对应来源的输出中找到证据（标注与代码一致）" % n_checked)

    if "--json" in argv:
        out = argv[argv.index("--json") + 1]
        with io.open(out, "w", encoding="utf-8") as f:
            json.dump({"summary": summ, "structure_errors": [],
                       "crosscheck_failed": []}, f, ensure_ascii=False, indent=2)
        print("[json] → %s" % out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
