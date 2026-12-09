# -*- coding: utf-8 -*-
"""DWG → DXF 批量转换（AutoCAD accoreconsole）。

纪律
----
- **只读** 留出集里的 DWG，产物写到独立目录，绝不回写原始目录。
- 失败必须逐个记录原因（超时/产物为空/日志报错），不许静默跳过。
- 本脚本不读几何内容，只做格式转换与"转换是否成功"的判定。

为什么用 accoreconsole 而不是 COM
--------------------------------
COM 会在用户正在使用的 AutoCAD 界面上打开 21 份文档，干扰操作；
accoreconsole 是独立进程，不抢界面。

踩过的坑（2026-11-26 实测）
--------------------------
1. bash 直接传参会吞掉反斜杠 → 必须用 Python subprocess 的**参数列表**形式。
2. `scr` 脚本必须 **CRLF** 行尾，否则整段被当一行。
3. `_.SAVEAS` 的交互顺序是：文件格式(`dxf`) → 小数位数(默认16，传 "" 接受默认) → 文件名。
   只给 ("dxf", path) 会卡在"小数位数"提示上直到超时。
4. stdout 是 **UTF-16LE**，直接读会看到每个字符间夹 \x00。

用法
----
    python scripts/dwg2dxf.py --manifest tests/validate/heldout_manifest.json \
        --outdir tests/validate/dxf
"""

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ACC = r"D:\cad\AutoCAD 2024\accoreconsole.exe"
PER_FILE_TIMEOUT = 180


def convert_one(acc, dwg, out_dxf, timeout=PER_FILE_TIMEOUT):
    """转换单个文件 → (ok, detail)。"""
    os.makedirs(os.path.dirname(out_dxf), exist_ok=True)
    if os.path.exists(out_dxf):
        try:
            os.remove(out_dxf)
        except OSError:
            pass

    fd, scr = tempfile.mkstemp(suffix=".scr", dir=tempfile.gettempdir())
    os.close(fd)
    # accoreconsole 的 SCR 脚本只吃 ASCII：目标路径含中文（本批样本文件名几乎全中文）
    # 直接写进脚本会 UnicodeEncodeError。所以先存到 ASCII 临时名，跑完再搬回目标。
    target = out_dxf
    ascii_tmp = None
    try:
        target.encode("ascii")
    except UnicodeEncodeError:
        ascii_tmp = os.path.join(tempfile.gettempdir(),
                                 "dwg2dxf_%s.dxf" % uuid.uuid4().hex[:8])
        out_dxf = ascii_tmp

    # 输入侧同理：accoreconsole `/i 中文名.dwg` 不报错但**打开的是空图**，
    # SAVEAS 出来的 DXF 只有 7 个 token（实测 2026-12-02，静默产出空结果最危险）。
    # 先复制成 ASCII 临时名再交给它。
    tmp_in = None
    try:
        dwg.encode("ascii")
    except UnicodeEncodeError:
        tmp_in = os.path.join(tempfile.gettempdir(),
                              "dwg2dxf_%s.dwg" % uuid.uuid4().hex[:8])
        shutil.copy2(dwg, tmp_in)
        dwg = tmp_in
    try:
        # 三参数：格式 dxf → 小数位数（""=接受默认16）→ 文件名
        lisp = '(command "_.SAVEAS" "dxf" "" "%s")\r\n' % out_dxf.replace("\\", "/")
        with open(scr, "wb") as f:
            f.write(lisp.encode("ascii"))

        try:
            r = subprocess.run([acc, "/i", dwg, "/s", scr],
                               capture_output=True, timeout=timeout)
            log = (r.stdout or b"").decode("utf-16-le", "ignore")
            code = r.returncode
            timed_out = False
        except subprocess.TimeoutExpired as e:
            log = (e.output or b"").decode("utf-16-le", "ignore")
            code, timed_out = None, True

        size = os.path.getsize(out_dxf) if os.path.exists(out_dxf) else 0
        if timed_out:
            return False, "超时 %ds（日志尾：%s）" % (timeout, _tail(log))
        if code != 0:
            return False, "退出码 %s（日志尾：%s）" % (code, _tail(log))
        if size < 2048:
            return False, "产物缺失或过小（%d 字节）" % size
        # 空图假象（2026-12-02 实测）：accoreconsole 偶尔"成功"退出但没加载图纸，
        # SAVEAS 出来的是 3~6KB 的空 DXF，**能过 size<2048 这道闸**，
        # 于是 7 个 token 的空结果被当成转换成功。小于 100KB 一律查实体数。
        if size < 100 * 1024:
            try:
                import ezdxf
                n = len(list(ezdxf.readfile(out_dxf).modelspace()))
            except Exception:                       # noqa: BLE001
                n = -1
            if n == 0:
                return False, "空图：accoreconsole 未加载图纸（%d 字节 / 0 实体）" % size
        if ascii_tmp:
            os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
            shutil.move(ascii_tmp, target)
        return True, "%d 字节" % size
    finally:
        try:
            os.remove(scr)
        except OSError:
            pass
        if ascii_tmp and os.path.exists(ascii_tmp):
            try:
                os.remove(ascii_tmp)
            except OSError:
                pass
        if tmp_in and os.path.exists(tmp_in):
            try:
                os.remove(tmp_in)
            except OSError:
                pass


def _tail(s, n=120):
    s = " ".join((s or "").split())
    return s[-n:] if len(s) > n else s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=os.path.join("tests", "validate",
                                                      "heldout_manifest.json"))
    ap.add_argument("--outdir", default=os.path.join("tests", "validate", "dxf"))
    ap.add_argument("--only", nargs="*", default=None, help="只处理这些组号")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 个（调试用）")
    args = ap.parse_args()

    if not os.path.exists(ACC):
        raise SystemExit("找不到 accoreconsole：%s" % ACC)
    if not os.path.exists(args.manifest):
        raise SystemExit("找不到 manifest：%s" % args.manifest)

    with io.open(args.manifest, encoding="utf-8") as f:
        man = json.load(f)

    root = man["root"]
    jobs = []
    for g in man["groups"]:
        if args.only and g["id"] not in set(args.only):
            continue
        for side in ("demand", "internal"):
            for fmeta in g.get(side) or []:
                if fmeta.get("ext") != "dwg":
                    continue
                src = os.path.join(root,
                                   {"demand": "需求客户图纸", "internal": "结果内部图纸"}[side],
                                   g["names"].get(side) or g["id"],
                                   fmeta["rel"])
                # 输出路径必须全 ASCII：LISP 脚本按 ASCII 写入（中文会让
                # AutoCAD 因脚本编码问题解析失败）。原文件名→新路径的映射
                # 记在 convert_report.json 里，人看报告时按 src 对回去。
                seq = 1 + sum(1 for x in jobs if x["group"] == g["id"]
                              and x["side"] == side)
                dst = os.path.join(args.outdir, "g%s" % str(g["id"]).zfill(2),
                                   side, "%02d.dxf" % seq)
                jobs.append({"group": g["id"], "side": side,
                             "src": src, "dst": dst, "md5_src": fmeta.get("md5")})
    if args.limit:
        jobs = jobs[:args.limit]

    print("待转换 %d 个 DWG" % len(jobs))
    results = []
    t0 = time.time()
    for i, j in enumerate(jobs, 1):
        if not os.path.exists(j["src"]):
            ok, detail = False, "源文件不存在"
        else:
            ok, detail = convert_one(ACC, j["src"], j["dst"])
        results.append({**{k: j[k] for k in ("group", "side", "src", "dst", "md5_src")},
                        "ok": ok, "detail": detail,
                        "out_size": os.path.getsize(j["dst"]) if ok else 0})
        print("  [%d/%d] %s 组%s %-8s %s  %s"
              % (i, len(jobs), "✅" if ok else "❌", j["group"], j["side"],
                 os.path.basename(j["src"])[:34], detail))

    n_ok = sum(1 for r in results if r["ok"])
    print("\n完成：成功 %d / 失败 %d ｜ 耗时 %.1f 分钟"
          % (n_ok, len(results) - n_ok, (time.time() - t0) / 60))
    if n_ok != len(results):
        print("失败明细：")
        for r in results:
            if not r["ok"]:
                print("  ❌ 组%s %s %s — %s" % (r["group"], r["side"],
                                            os.path.basename(r["src"]), r["detail"]))

    os.makedirs(args.outdir, exist_ok=True)
    rep = os.path.join(args.outdir, "convert_report.json")
    with io.open(rep, "w", encoding="utf-8") as f:
        json.dump({"total": len(results), "ok": n_ok,
                   "failed": len(results) - n_ok, "results": results},
                  f, ensure_ascii=False, indent=2)
    print("报告：%s" % rep)
    return 0 if n_ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
