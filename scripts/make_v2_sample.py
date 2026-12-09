# -*- coding: utf-8 -*-
"""生成契约样例并按覆盖度结论分流（真实图纸，非合成）。

分流规则来自方案 §8.2 使用约束①：
  - 覆盖度 PASS 且 Schema 通过 → `out/deliver/<doc_id>/`
  - 否则                        → `out/needs_review/<doc_id>/`（契约叫 contract_draft.json）

以前这里只有一条路径：校验过了就写 out/v2_sample/parsed_requirement.json。
问题在于"校验过"只代表结构合法——把 21 条 unknown 剔掉后 cgr=1.0，
结构当然合法。那叫裁剪，不叫合格（方案 §8.3）。

用法：python scripts/make_v2_sample.py
"""
import io
import json
import os
import shutil
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import cov_check  # noqa: E402
import deliver  # noqa: E402
import feature_extract as fe  # noqa: E402
import evidence as evd  # noqa: E402
import manifest as mf  # noqa: E402

# 开发集图纸集：1 个 DXF / 9 个图框 / 5 个零件（T01~T05），其中 T04 两版材料不一致
SRC = os.path.join(ROOT, "external-refs", "ocr", "testdata",
                   "_codex_dwg_audit_20261014", "ascii_dxf", "CAD图纸集_T01-T05.dxf")
OLD = os.path.join(ROOT, "out", "v2_sample")


def main():
    if not os.path.exists(SRC):
        print("[sample] 源图纸不存在：%s" % SRC)
        return 1
    r = fe.build_contract(SRC, only_confirmed=True, parser_version="0.10.0-d5")
    doc, cov = r["doc"], r["coverage"]

    print(cov_check.render_text(cov))
    print("")
    print(evd.render(r["l4_queue"], r["l4_stats"]))
    print("")

    deliverable = deliver.check_deliverable(doc, cov) == []
    try:
        p = deliver.write_deliverable(doc, cov, os.path.join(ROOT, "out", "deliver"))
        print("[sample] ✅ 已写入交付目录：%s" % os.path.relpath(p, ROOT))
        base = os.path.dirname(p)
        outputs = [p, os.path.join(base, "coverage.json")]
        ret = 0
    except deliver.DeliveryRefused as e:
        base = deliver.write_review(doc, cov, r["review"],
                                    os.path.join(ROOT, "out", "needs_review"),
                                    extra={"dropped_parts": r["dropped_parts"],
                                           "stats": r["stats"]})
        print("[sample] ⛔ 拒绝交付（原因见上），已转 needs_review：%s"
              % os.path.relpath(base, ROOT))
        for i, reason in enumerate(e.reasons, 1):
            print("   %d. %s" % (i, reason))
        outputs = [os.path.join(base, "contract_draft.json"),
                   os.path.join(base, "coverage.json"),
                   os.path.join(base, "needs_review.json")]
        ret = 0                        # 拒绝交付是**正确行为**，不算脚本失败

    # L4 工单单独落盘：它是"过程"不是"结果"，不进契约，但必须能被 L4 消费
    l4p = os.path.join(base, "l4_queue.json")
    with io.open(l4p, "w", encoding="utf-8") as f:
        json.dump({"schema": "L4Queue/1",
                   "note": "L3 定不了的字段（SINGLE/CONFLICT/NO_EVIDENCE）。"
                           "L4 接手时按 pending[].ask 回答，并补 docs/kb 依据卡。",
                   "stats": r["l4_stats"], "items": r["l4_queue"]},
                  f, ensure_ascii=False, indent=1)
    outputs.append(l4p)
    print("[sample] L4 工单：%s（%d 条特征 / %d 个字段待裁决）"
          % (os.path.relpath(l4p, ROOT), len(r["l4_queue"]), r["l4_stats"]["to_l4"]))

    m = mf.build(doc, cov, outdir=base, inputs=[SRC], outputs=outputs,
                 deliverable=deliverable)
    mp = mf.write(m, os.path.join(base, "manifest.json"))
    print("[sample] 清单：%s（cgr=%s，可交付=%s，%d 行覆盖度）"
          % (os.path.relpath(mp, ROOT), m["cgr"], m["deliverable"],
             len(m["coverage"]["rows"])))

    # 旧样例目录：内容已过时（v1.0.0 无 parts），移除以免被当成交付物
    if os.path.isdir(OLD):
        shutil.rmtree(OLD)
        print("[sample] 已移除过时样例目录 out/v2_sample（v1.0.0 契约不含 parts）")
    return ret


if __name__ == "__main__":
    sys.exit(main())
