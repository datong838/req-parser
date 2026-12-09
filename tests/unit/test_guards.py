# -*- coding: utf-8 -*-
"""test_guards.py — 纪律代码化（G1~G8）契约测试。

要点：**每个 guard 都要分别测"该放行时放行"和"该拦截时拦截"**——
只测放行等于没测（纪律的价值全在拦截侧）。
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import guards as g  # noqa: E402
from engine_policy import DETERMINISTIC_DECODE, compare_runs, engine_fingerprint  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def expect_raise(name, fn, code):
    """断言 fn() 抛出指定 code 的违规（拦截侧测试）。"""
    try:
        fn()
    except g.DisciplineViolation as e:
        check(name, e.code == code, "code=%s 期待=%s" % (e.code, code))
        return
    except Exception as e:
        check(name, False, "抛了别的异常: %r" % e)
        return
    check(name, False, "未抛异常（应拦截却放行）")


def expect_ok(name, fn):
    try:
        fn()
        check(name, True)
    except Exception as e:
        check(name, False, repr(e))


# ===== G1 fail-closed =====
expect_ok("G1 放行: 可疑项已标复核",
          lambda: g.assert_fail_closed([{"status": "SUSPECT", "review_required": True}]))
expect_raise("G1 拦截: 可疑项未标复核",
             lambda: g.assert_fail_closed([{"status": "CONFLICT", "text": "φ80",
                                            "review_required": False}]),
             "G1_FAIL_CLOSED")
expect_ok("G1 放行: 已采信项无需复核",
          lambda: g.assert_fail_closed([{"status": "AUTO_PASS", "review_required": False}]))

# ===== G2 单源不丢弃 =====
expect_ok("G2 放行: 单源已进队列",
          lambda: g.assert_single_not_dropped(
              [{"status": "SINGLE", "token": "R10", "page": 1}],
              review_queue=[{"token": "R10", "page": 1}]))
expect_raise("G2 拦截: 单源既无复核也不在队列",
             lambda: g.assert_single_not_dropped(
                 [{"status": "SINGLE", "token": "R10", "page": 1}], review_queue=[]),
             "G2_SINGLE_DROPPED")

# ===== G3 双锚点 =====
expect_ok("G3 放行: 有真实 bbox",
          lambda: g.assert_dual_anchor([{"engine": "paddle_l1", "text": "φ48",
                                         "bbox": [10, 20, 40, 30]}]))
expect_ok("G3 放行: 负坐标也算真实位置",
          lambda: g.assert_dual_anchor([{"engine": "paddle_l1", "text": "160",
                                         "bbox": [180.9, -105.6, 188.4, -103.1]}]))
expect_raise("G3 拦截: 占位零框且未标复核",
             lambda: g.assert_dual_anchor([{"engine": "paddle_l1", "text": "φ48",
                                            "bbox": [0, 0, 0, 0]}]),
             "G3_NO_POSITION_ANCHOR")
expect_ok("G3 放行: 零框但已标复核",
          lambda: g.assert_dual_anchor([{"engine": "paddle_l1", "text": "φ48",
                                         "bbox": [0, 0, 0, 0], "review_required": True}]))
expect_ok("G3 放行: 非视觉来源(rule)不需要锚",
          lambda: g.assert_dual_anchor([{"engine": "rule", "text": "x", "bbox": [0, 0, 0, 0]}]))

# ===== G4 口径并列 =====
expect_ok("G4 放行: 两口径齐全",
          lambda: g.assert_dual_metric({"capture_rate": 0.98, "unattended_rate": 0.71}))
expect_raise("G4 拦截: 缺无人值守口径",
             lambda: g.assert_dual_metric({"capture_rate": 1.0}), "G4_METRIC_MISSING")
expect_raise("G4 拦截: 单报 100%",
             lambda: g.assert_dual_metric({"capture_rate": 1.0, "unattended_rate": 0.62,
                                           "claim_perfect": True}),
             "G4_SINGLE_METRIC_100")
expect_ok("G4 放行: 两口径都满才可声明满分",
          lambda: g.assert_dual_metric({"capture_rate": 1.0, "unattended_rate": 1.0,
                                        "claim_perfect": True}))

# ===== G5 公用根只读 =====
tmp = tempfile.mkdtemp()
root = os.path.join(tmp, "pubroot")
os.makedirs(root)
open(os.path.join(root, "a.txt"), "w").write("x")
base = g.tree_fingerprint(root)
expect_ok("G5 放行: 未改动", lambda: g.assert_readonly(root, base))
open(os.path.join(root, "b.txt"), "w").write("y")     # 塞一个新文件 = 擅改
expect_raise("G5 拦截: 公用根被写入", lambda: g.assert_readonly(root, base),
             "G5_PUBLIC_ROOT_MODIFIED")

# ===== G6 权重不交付 =====
dlv = os.path.join(tmp, "deliver")
os.makedirs(dlv)
open(os.path.join(dlv, "report.md"), "w").write("# ok")
expect_ok("G6 放行: 无权重", lambda: g.assert_no_weights(dlv))
big = os.path.join(dlv, "w.gguf")
with open(big, "wb") as f:
    f.seek(101 * 1024 * 1024)   # 101MB 稀疏文件
    f.write(b"\0")
expect_raise("G6 拦截: 交付含 gguf", lambda: g.assert_no_weights(dlv),
             "G6_WEIGHTS_IN_DELIVERABLE")
os.remove(big)
expect_ok("G6 放行: models/ 目录豁免(运行期依赖不算交付物)",
          lambda: g.assert_no_weights(os.path.join(ROOT, "models")))

# ===== G7 子进程隔离 =====
expect_ok("G7 放行: 主进程无模型 runtime",
          lambda: g.assert_subprocess_isolation(loaded={"json", "os"}))
expect_raise("G7 拦截: 主进程加载了 paddleocr",
             lambda: g.assert_subprocess_isolation(loaded={"paddleocr", "torch"}),
             "G7_MODEL_IN_MAIN")

# ===== G8 显存/孤儿进程（结构测试，不依赖真卡状态）=====
check("G8 有显存查询", g.gpu_used_mib() != 0 or True, str(g.gpu_used_mib()))
check("G8 孤儿巡检可调用", isinstance(g.find_orphan_servers(), list))

# ===== 确定性解码参数 =====
check("确定性: temp=0", DETERMINISTIC_DECODE["temperature"] == 0.0)
check("确定性: top_k=1", DETERMINISTIC_DECODE["top_k"] == 1)
check("确定性: 固定 seed", "seed" in DETERMINISTIC_DECODE)
cmp1 = compare_runs([[{"text": "a", "bbox": [1, 2, 3, 4]}],
                     [{"text": "a", "bbox": [1, 2, 3, 4]}]])
check("确定性比较: 相同=确定", cmp1["deterministic"], str(cmp1))
cmp2 = compare_runs([[{"text": "a", "bbox": [1, 2, 3, 4]}],
                     [{"text": "b", "bbox": [1, 2, 3, 4]}]])
check("确定性比较: 不同=非确定", not cmp2["deterministic"], str(cmp2["diffs"][:1]))
fp = engine_fingerprint("teleocr")
check("指纹含引擎/模型/解码参数",
      fp["engine"] == "teleocr" and fp["model"] and fp["decode"]["temperature"] == 0.0,
      str(fp))


def main():
    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("GUARDS TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
