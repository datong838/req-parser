# -*- coding: utf-8 -*-
"""国标知识库命令行。

    python -m kb sym Φ              # 查符号（字符 / 别名 / 中文名都行）
    python -m kb sym --domain geometric_tolerance
    python -m kb thread "M20×2LH—6H"
    python -m kb thread --list
    python -m kb it 20 IT7
    python -m kb conv N01
    python -m kb clause 4458.4 4.1
    python -m kb page 1182 17
    python -m kb search 公差
"""
import json
import sys

from . import KB, KBError


def _p(o):
    print(json.dumps(o, ensure_ascii=False, indent=2))


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = a[0], a[1:]
    kb = KB()
    try:
        if cmd == "sym":
            if not rest:
                dom = None
                if "--domain" in a:
                    dom = a[a.index("--domain") + 1]
                _p(kb.symbols(dom))
                return 0
            dom = rest[1] if len(rest) > 1 else None
            r = kb.symbol(rest[0], dom)
            if not r:
                print("没找到：%s" % rest[0]); return 1
            for s in r:
                print("%-14s %-4s %s" % (s["cn_name"], s["canonical"], s["geometry"]))
                print("              来源 %s %s p%s" % (
                    s["source"]["std"], s["source"].get("clause") or "",
                    s["source"].get("page")))
            return 0

        if cmd == "thread":
            if rest and rest[0] == "--list":
                _p(kb.thread_codes()); return 0
            if not rest:
                print(__doc__); return 1
            r = kb.thread(rest[0])
            if not r:
                print("解析不出螺纹标记：%s" % rest[0]); return 1
            _p(r)
            return 0

        if cmd == "it":
            if len(rest) < 2:
                print("用法: it <尺寸mm> <等级>  例: it 20 IT7"); return 1
            _p(kb.it(rest[0], rest[1]))
            return 0

        if cmd == "conv":
            if not rest:
                _p(kb.conventions()); return 0
            _p(kb.convention(rest[0]))
            return 0

        if cmd == "clause":
            if not rest:
                print("用法: clause <标准号> [条款号]  例: clause 4458.4 4.1"); return 1
            _p(kb.clause(rest[0], rest[1] if len(rest) > 1 else None))
            return 0

        if cmd == "page":
            if not rest:
                print("用法: page <标准号> [页]  例: page 1182 17"); return 1
            _p(kb.page(rest[0], rest[1] if len(rest) > 1 else None))
            return 0

        if cmd == "search":
            if not rest:
                print("用法: search <关键词>"); return 1
            for h in kb.search(rest[0]):
                print("[%s] %-18s %s  (%s)" % (h["kind"], h["id"], h["text"], h["where"]))
            return 0

        print("未知命令：%s" % cmd)
        print(__doc__)
        return 1
    except KBError as e:
        print("查询失败：%s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
