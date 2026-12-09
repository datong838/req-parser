# -*- coding: utf-8 -*-
"""teleocr_lease.py — L3 TeleOCR 用完即退会话（薄封装）。

推理循环在 src/gpu_lease.py，引擎配置在 src/engines.py（teleocr_l3 已含补丁版
llama-server + 全参数）。本文件只做 CLI 入口。
用法：python scripts/teleocr_lease.py <图片> [--keep]
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from gpu_lease import run_lease  # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    keep = "--keep" in sys.argv
    img = args[0] if args else os.path.join(ROOT, "tests", "artifacts", "t4_p1_300dpi.png")

    r = run_lease("teleocr_l3", img, keep=keep)
    print("[srv] 加载 %.1fs / 识别 %.1fs / 峰值显存 %d MiB" %
          (r["elapsed_load"], r["elapsed_ocr"], r["vram_peak"]))
    print("[fp] model_sha16=%s" % r["fingerprint"]["model_sha16"])
    print("=" * 60)
    print(r["text"][:2000])
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
