# -*- coding: utf-8 -*-
"""test_crosscheck_domain.py — 互证分域 + 契约可见字段（A27 接线）。

不加载模型、不占 GPU。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import crosscheck  # noqa: E402
import output_contract  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# 1) 分域优先级：同一串数字在不同域里语义不同，不能混池
for text, dom in (("φ48", "dimension"), ("48 个", "quantity"), ("M6", "symbol"),
                  ("Ra3.2", "symbol"), ("48±0.1", "dimension"),
                  ("48 +0.1/-0.2", "dimension"), ("技术要求", "text"), ("", "other"),
                  # 2026-12-02 在真实交付物上补的四类高频形态
                  ("±0.2", "tolerance"), ("2026.10.20", "date"),
                  ("SECTION B-B", "view_mark"), ("DP13201-0152-A", "drawing_no"),
                  ("24-35±0.2", "dimension"), ("SCALE 2:1", "scale"),
                  ("NOTE:", "label"), ("X = 2465.37", "coord"),
                  ("1.光泽度:2°~3°", "text")):
    check("分域 %r → %s" % (text, dom), crosscheck.domain_of(text) == dom,
          crosscheck.domain_of(text))

# 2) 互证结果里每项都带 domain
toks = {
    "paddle_l1": [{"text": "φ48", "bbox": [0, 0, 10, 10], "page": 1, "conf": 0.99},
                  {"text": "48 个", "bbox": [20, 20, 30, 30], "page": 1, "conf": 0.9}],
    "hunyuan_l2": [{"text": "φ48", "bbox": [0, 0, 10, 10], "page": 1}],
    "teleocr_l3": [],
}
r = crosscheck.fuse(toks, expected_engines=["paddle_l1", "hunyuan_l2", "teleocr_l3"],
                    abstain_reasons={"teleocr_l3": "degenerate"})
check("每项带 domain", all(it.get("domain") for it in r["items"]),
      str([it.get("domain") for it in r["items"]]))
check("φ48 归 dimensions", any(it["token"] == "φ48" and it["domain"] == "dimension"
                              for it in r["items"]))
check("48 个 归 quantity", any(it["token"] == "48 个" and it["domain"] == "quantity"
                              for it in r["items"]))

# 3) 弃权必须带原因进契约（弃权≠反对票，要看得见）
cv = r["contract"]
check("契约里有弃权引擎与原因",
      cv["abstained"] == [{"engine": "teleocr_l3", "reason": "degenerate"}],
      str(cv["abstained"]))
check("参与名单正确", cv["participating"] == ["paddle_l1", "hunyuan_l2"], str(cv["participating"]))
check("未全军覆没时 fail_closed=False", cv["fail_closed"] is False)
check("分域汇总覆盖两个域", set(cv["by_domain"]) == {"dimension", "quantity"},
      str(sorted(cv["by_domain"])))

# 4) 全无输出 → no_evidence 且 fail_closed，绝不算成功
r0 = crosscheck.fuse({}, expected_engines=["paddle_l1", "hunyuan_l2"])
check("全无输出判 no_evidence", r0["no_evidence"] is True)
check("no_evidence 时 fail_closed=True", r0["contract"]["fail_closed"] is True)
check("no_evidence 时弃权原因默认为 no_output",
      all(a["reason"] == "no_output" for a in r0["contract"]["abstained"]),
      str(r0["contract"]["abstained"]))

# 5) 契约条目透传 domain（下游不用再猜一遍）
item = output_contract._item_out({"token": "M6", "status": "SINGLE", "domain": "symbol",
                                  "bbox": [0, 0, 5, 5], "page": 1}, 1)
check("契约条目带 domain", item.get("domain") == "symbol", str(item.get("domain")))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("CROSSCHECK_DOMAIN TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
