# -*- coding: utf-8 -*-
"""fetch_model.py — 大模型权重下载器（分段并行 + 断点续传 + 大小校验）。

为什么不用 huggingface_hub.snapshot_download：
  2026-12-02 实测 HF 直连 502 / 镜像单连接 261 kB/s（4.68GB 要 5 小时）；
  ModelScope 同源单连接 1.35 MB/s 且**支持 Range(206)**，8 段并行可压到分钟级。

设计纪律：
  1. 每一段是独立文件（`*.partNNN`），中断后只补缺的段，不从头再来
  2. 合并前**逐段校验字节数**，少一段都不合并（避免"下载完成"的假象）
  3. 合并后校验总大小 == Content-Length，不符就删目标文件重来
  4. 源 URL / 预期大小写在 config/model_sources.json，换机改 JSON 不改代码

用法：
  python scripts/fetch_model.py qwen_vl25            # 下载该组所有文件
  python scripts/fetch_model.py qwen_vl25 --jobs 12  # 指定并发数
  python scripts/fetch_model.py --status             # 只看进度
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "config", "model_sources.json")
PART_MB = 16


def _cfg():
    with open(SRC, encoding="utf-8") as f:
        return json.load(f)


def _head(url):
    """拿最终大小。HEAD 跟随重定向；拿不到 Content-Length 就返回 None。"""
    p = subprocess.run(["curl", "-sIL", "--max-time", "30", url],
                       capture_output=True)
    txt = p.stdout.decode("utf-8", "ignore")
    size = None
    for ln in reversed(txt.splitlines()):
        if ln.lower().startswith("content-length:"):
            try:
                size = int(ln.split(":", 1)[1].strip())
            except ValueError:
                pass
            break
    return size


def _parts_dir(dest):
    return dest + ".parts"


def _plan(dest, size):
    step = PART_MB << 20
    n = (size + step - 1) // step
    return [(i, i * step, min((i + 1) * step, size) - 1) for i in range(n)]


def fetch_one(item, jobs):
    dest = os.path.join(ROOT, item["dest"])
    url = item["url"]
    expect = item.get("bytes") or _head(url)
    if not expect:
        print("!! 拿不到大小，跳过（请在 config/model_sources.json 填 bytes）:", item["dest"])
        return False
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    pd = _parts_dir(dest)
    os.makedirs(pd, exist_ok=True)
    plan = _plan(dest, expect)
    todo = []
    for i, a, b in plan:
        pp = os.path.join(pd, "%s.part%04d" % (os.path.basename(dest), i))
        want = b - a + 1
        if os.path.exists(pp) and os.path.getsize(pp) == want:
            continue
        todo.append((i, a, b, pp, want))

    done_mb = sum(os.path.getsize(os.path.join(pd, "%s.part%04d" % (os.path.basename(dest), i)))
                  for i, _, _ in plan
                  if os.path.exists(os.path.join(pd, "%s.part%04d" % (os.path.basename(dest), i)))) / 1e6
    print("[%s] %.0f/%.0f MB（%d/%d 段已就位，本轮补 %d 段）"
          % (item["dest"], done_mb, expect / 1e6, len(plan) - len(todo), len(plan), len(todo)))
    if not todo:
        pass
    else:
        # 一个 curl 进程跑一段：失败只影响该段，重跑会跳过已完成的段
        cmds = []
        for i, a, b, pp, want in todo:
            tmp = pp + ".tmp"
            cmds.append((i, pp, tmp,
                         ["curl", "-fsSL", "--retry", "6", "--retry-delay", "2",
                          "--max-time", "2400", "-r", "%d-%d" % (a, b),
                          "-o", tmp, url]))

        from concurrent.futures import ThreadPoolExecutor, as_completed
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            futs = {ex.submit(subprocess.run, c, capture_output=True, timeout=2500): (i, pp, tmp)
                    for i, pp, tmp, c in cmds}
            for fut in as_completed(futs):
                i, pp, tmp = futs[fut]
                try:
                    p = fut.result()
                    rc = p.returncode
                except Exception as e:
                    rc = -1
                if rc != 0:
                    print("  段 %d 失败(rc=%s)，下轮重试" % (i, rc))
                    if os.path.exists(tmp):
                        os.remove(tmp)
                    continue
                got = os.path.getsize(tmp)
                want = plan[i][2] - plan[i][1] + 1
                if got != want:
                    print("  段 %d 大小不符 %d≠%d，丢弃" % (i, got, want))
                    os.remove(tmp)
                    continue
                os.replace(tmp, pp)
        print("  下载用时 %.0fs" % (time.time() - t0))

    # 逐段校验后合并
    missing = []
    for i, a, b in plan:
        pp = os.path.join(pd, "%s.part%04d" % (os.path.basename(dest), i))
        want = b - a + 1
        if not os.path.exists(pp) or os.path.getsize(pp) != want:
            missing.append(i)
    if missing:
        print("!! 缺 %d 段未合并：%s" % (len(missing), missing[:8]))
        return False

    tmp = dest + ".merging"
    with open(tmp, "wb") as out:
        for i, _, _ in plan:
            pp = os.path.join(pd, "%s.part%04d" % (os.path.basename(dest), i))
            with open(pp, "rb") as f:
                while True:
                    b = f.read(1 << 20)
                    if not b:
                        break
                    out.write(b)
    got = os.path.getsize(tmp)
    if got != expect:
        print("!! 合并大小 %d ≠ 预期 %d，删除重来" % (got, expect))
        os.remove(tmp)
        return False
    os.replace(tmp, dest)

    h = hashlib.sha256()
    with open(dest, "rb") as f:
        while True:
            b = f.read(4 << 20)
            if not b:
                break
            h.update(b)
    print("[OK] %s  %.2f GB  sha256=%s" % (item["dest"], got / 1e9, h.hexdigest()[:16]))
    if item.get("sha256") and h.hexdigest() != item["sha256"]:
        print("!! sha256 与登记不符！")
        return False
    return True


def status():
    cfg = _cfg()
    for group, items in cfg["groups"].items():
        print("== %s ==" % group)
        for it in items:
            dest = os.path.join(ROOT, it["dest"])
            pd = _parts_dir(dest)
            got = os.path.getsize(dest) if os.path.exists(dest) else 0
            parts = 0
            if os.path.isdir(pd):
                parts = sum(os.path.getsize(os.path.join(pd, f)) for f in os.listdir(pd)
                            if f.endswith(".part") or (".part" in f and not f.endswith(".tmp")))
            want = it.get("bytes") or 0
            print("  %-46s %7.0f / %7.0f MB  段缓存 %.0f MB" %
                  (it["dest"], got / 1e6, want / 1e6, parts / 1e6))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("group", nargs="?", help="config/model_sources.json 里的组名")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()
    cfg = _cfg()
    if a.status or not a.group:
        status()
        return 0
    items = cfg["groups"].get(a.group)
    if not items:
        print("没有这个组：", a.group, "可选：", list(cfg["groups"]))
        return 2
    ok = True
    for it in items:
        ok = fetch_one(it, a.jobs) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
