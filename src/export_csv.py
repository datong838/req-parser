# -*- coding: utf-8 -*-
"""兼容层：export_csv 已升编至 `mainline/report/export_csv.py`（方案 §8.5）。

新代码请 `import mainline.report.export_csv`。
保留本文件只为不打断既有调用点（run_audit / batch_audit）；它不含任何逻辑，
所以不会出现"两份实现漂移"——测试里有 `is` 同一性断言守着。
"""

from mainline.report.export_csv import *          # noqa: F401,F403
from mainline.report.export_csv import MANIFEST_SCHEMA  # noqa: F401
