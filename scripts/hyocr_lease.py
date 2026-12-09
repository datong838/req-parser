# -*- coding: utf-8 -*-
"""hyocr_lease.py — L2 HunyuanOCR 用完即退会话（薄封装）。

推理循环在 src/gpu_lease.py，引擎配置在 src/engines.py——本文件只做 CLI 入口。
用法：python scripts/hyocr_lease.py <图片> [--keep]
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

    r = run_lease("hunyuan_l2", img, keep=keep)
    print("[srv] 加载 %.1fs / 识别 %.1fs / 峰值显存 %d MiB" %
          (r["elapsed_load"], r["elapsed_ocr"], r["vram_peak"]))
    print("[fp] model_sha16=%s" % r["fingerprint"]["model_sha16"])
    print("=" * 60)
    print(r["text"][:2000])
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
