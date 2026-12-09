# -*- coding: utf-8 -*-
"""GBNF 静态检查（没有 llama.cpp 工具时的最低保障）。

能抓的：规则名重复、引用了未定义的非终结符、空规则体。
抓不到的：文法是否真的只生成合法 JSON（那要真跑 llama-server）。

为什么还要写：一份**连引用都拼错**的文法交给下游，会在推理时才报错，
而且报的是"grammar parse error"，看不出是哪个规则——和"配置文件语法错但没人管"同类。
"""

import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RULE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_-]*)\s*::=\s*(.+)$")


def check(path):
    problems = []
    rules = {}
    order = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = RULE.match(s)
            if not m:
                problems.append("第 %d 行不是规则定义：%s" % (i, s[:50]))
                continue
            name, body = m.group(1), m.group(2).strip()
            if name in rules:
                problems.append("规则 %r 重复定义（第 %d 行）" % (name, i))
            if not body:
                problems.append("规则 %r 体为空（第 %d 行）" % (name, i))
            rules[name] = body
            order.append(name)

    if "root" not in rules:
        problems.append("缺 root 规则（llama.cpp 从 root 开始）")

    # 引用检查：去掉字符串字面量后，剩下的小写标识符必须是已定义规则
    defined = set(rules)
    for name, body in rules.items():
        stripped = re.sub(r'"(?:[^"\\]|\\.)*"', " ", body)   # 去掉 "..." 字面量
        stripped = re.sub(r"\[[^\]]*\]", " ", stripped)       # 去掉 [a-z] 字符类
        for ident in re.findall(r"\b([a-z][a-zA-Z0-9_-]*)\b", stripped):
            if ident not in defined:
                problems.append("规则 %r 引用了未定义的 %r" % (name, ident))
    return rules, problems


def main():
    paths = sys.argv[1:] or [os.path.join(ROOT, "schema", "parsed_requirement.gbnf")]
    bad = 0
    for p in paths:
        if not os.path.exists(p):
            print("缺文件：%s" % p)
            bad += 1
            continue
        rules, problems = check(p)
        print("%s：%d 条规则" % (os.path.relpath(p, ROOT), len(rules)))
        if problems:
            bad += len(problems)
            for x in problems:
                print("  ❌ %s" % x)
        else:
            print("  ✅ 规则引用完整、无重复、root 存在")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
