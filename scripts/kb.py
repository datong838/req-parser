# -*- coding: utf-8 -*-
"""国标知识库 CLI 入口（在仓库根目录用 `python scripts/kb.py ...`）。

    python scripts/kb.py sym Φ
    python scripts/kb.py thread "M20×2LH—6H"
    python scripts/kb.py it 20 IT7
    python scripts/kb.py clause 4458.4 4.1
    python scripts/kb.py page 1182 17
    python scripts/kb.py search 公差
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from kb.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
