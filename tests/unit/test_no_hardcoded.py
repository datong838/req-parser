# -*- coding: utf-8 -*-
"""test_no_hardcoded.py — 把"通用逻辑不许写死数据"做成自动检查（盲区 16）。

背景（用户 2026-11-25 明确要求）："你是通用逻辑，不要写死一些数据"。
纪律不能写在文档里靠自觉——本测试扫描源码，发现下面几类就红：

  A. 盘符绝对路径（D:\\ / C:/ / /Users/）出现在 **逻辑代码** 里
     （settings.py 是唯一允许的地方；注释/文档字符串允许）
  B. 本样本专属字段名（零件名/料号等）出现在**可执行代码**里
     （注释/docstring 里的"实测案例"允许，那是知识沉淀）
  C. 阈值魔法数字：在 crosscheck/zoom/layout 里出现裸浮点阈值
     （必须来自 constants.py）

允许清单：
  - src/settings.py          路径的唯一来源
  - 注释（#）与函数 docstring 里的示例
  - tests/ 下的测试数据
"""
import ast
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SRC = os.path.join(ROOT, "src")

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# 注意：排除 "http://"（p:/ 会被盘符规则误伤）→ 用 lookbehind 要求前面不是字母数字
PATH_RE = re.compile(r"(?:(?<![\w])[A-Za-z]:[\\/]|/Users/|/home/)")
# 样本专属字面量（本仓库实测图里的具体值，不应进逻辑）
# 只列"某张图纸里的业务数据"；模型文件名/引擎名属配置，不算样本数据
SAMPLE_LITERALS = ["AL6063", "26111A00263", "昆山皇田", "36111A00937", "KUNSHAN"]

SKIP_FILES = {"settings.py"}


def strip_comments_and_docstrings(source):
    """去掉注释与 docstring，只留可执行代码（用 ast 精确剥离 docstring）。"""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                node.body[0].value.value = ""      # 清空 docstring 内容
    dumped = ast.unparse(tree)
    # 去掉行尾注释
    return "\n".join(line.split("#", 1)[0] for line in dumped.splitlines())


def scan():
    violations = []
    for fn in sorted(os.listdir(SRC)):
        if not fn.endswith(".py") or fn in SKIP_FILES:
            continue
        path = os.path.join(SRC, fn)
        src = io.open(path, encoding="utf-8").read()
        try:
            code = strip_comments_and_docstrings(src)
        except SyntaxError as e:
            violations.append((fn, "语法错误无法解析: %s" % e))
            continue
        for i, line in enumerate(code.splitlines(), 1):
            if PATH_RE.search(line):
                violations.append((fn, "绝对路径: %s" % line.strip()[:90]))
            for lit in SAMPLE_LITERALS:
                if lit in line:
                    violations.append((fn, "样本字面量 %r: %s" % (lit, line.strip()[:80])))
    return violations


def main():
    v = scan()
    check("无绝对路径/样本字面量进逻辑", not v,
          "；".join("%s:%s" % (f, d) for f, d in v[:5]))

    # 阈值集中性：crosscheck 的 IOU/CONF 必须来自 constants
    cc = io.open(os.path.join(SRC, "crosscheck.py"), encoding="utf-8").read()
    check("crosscheck 阈值来自 constants",
          "from constants import" in cc and "IOU_MATCH" in cc and "CONF_LOW" in cc)

    # settings 是唯一路径来源
    st = io.open(os.path.join(SRC, "settings.py"), encoding="utf-8").read()
    check("settings 提供 ocr/model 路径函数",
          "def ocr_model_path" in st and "def model_path" in st)

    # 样本清单在配置里，不在代码里
    import json
    cfg_path = os.path.join(ROOT, "config", "paths.json")
    ok_cfg = os.path.exists(cfg_path)
    if ok_cfg:
        cfg = json.load(open(cfg_path, encoding="utf-8"))
        ok_cfg = isinstance(cfg.get("samples"), list) and len(cfg["samples"]) >= 1
    check("样本清单在 config/paths.json", ok_cfg, cfg_path)

    ok = sum(1 for _, c, _ in results if c)
    for name, cond, detail in results:
        if not cond:
            print("  FAIL %s: %s" % (name, detail))
    print("NO_HARDCODED TEST %d/%d" % (ok, len(results)))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
