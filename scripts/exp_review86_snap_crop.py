# -*- coding: utf-8 -*-
"""exp_review86_snap_crop.py — 语义单元裁剪框「自动外扩」后重读受影响的 86 条（2026-12-16）。

背景（用户指出 3 G68_L2_I0032）：
  语义单元 bbox 顶/右边界切到了非成员标注（`192.5±0.3` 下半截、`15.7±0.3` 的 15）→
  VLM 把残字读成 `92.5±0.5` / `2.5±0.3` / `15±0.5`。
修法：scripts/make_review_pack.snap_crop_to_items（裁剪框外扩到包住被切到的邻项，迭代闭包）。
本脚本只重读「裁剪框变了」的条目：qwen 描述式(带卡) / qwen 照抄式 / 旋90(原有才跑) / hunyuan，
把结果写回 out/exp_review86_harness.json 与 out/exp_review86_v2_raw.json（旧文件先备份）。
"""
import glob
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import make_review_pack as V1      # noqa: E402
import semantic_unit as SU         # noqa: E402
import vision_harness as VH        # noqa: E402
import read_checks as RC           # noqa: E402

DEMAND = r"D:/work/projects/工程实例/测试例子批次2/需求客户图纸"
HARN_JSON = os.path.join(ROOT, "out", "exp_review86_harness.json")
RAW_JSON = os.path.join(ROOT, "out", "exp_review86_v2_raw.json")
BAK_DIR = os.path.join(ROOT, "out", "_bak_snap_crop")
HARN = os.path.join(ROOT, "out", "harness86")
COPY_PROMPT = "这是机械图纸的一个局部。图中有哪些文字、数字和符号？照抄，一行写完。"
NEUTRAL = "这是一个机械图纸标注（已转横排）。从左到右把所有内容照实读出来，一行写完。"

# 外扩后读数反而变差的条目 → 保留原裁剪（2026-12-16 实测）：
#   10 L97 I0013/I0015：外扩把竖长 `Ø0.6`（bbox 93×324）整个包进来 → qwen 描述式把三角内读数粘成 "38"（T5 红；
#                      原来读到三角内 "3"，copy 的 `38-∅5.8±0.2` 本来就 T1 红）→ 回退
#   3 G68  I0056/I0060：外扩把 `C`（bbox 292×432）包进来后 copy 才分开读 `24 5-6.5+0.3`，旧读数的
#                      `245-6.5+0.3` 正是 S1 确证（=24+5-6.5）的实例，结论一致 → 回退保持原结论
REVERT_KEYS = {("10 L97", "I0013"), ("10 L97", "I0015"),
               ("3 G68", "I0056"), ("3 G68", "I0060")}


def main():
    dry = "--dry" in sys.argv
    har = json.load(open(HARN_JSON, encoding="utf-8"))
    hrows = har["rows"]
    rrows = json.load(open(RAW_JSON, encoding="utf-8"))

    ctrs = {}
    for cp in glob.glob(os.path.join(DEMAND, "*", "解析", "*", "contract.json")):
        ctrs[os.path.basename(os.path.dirname(cp))] = cp

    # 计算新裁剪框，挑出变了的行
    changed = []
    for r in hrows:
        if (r["req"], r["id"]) in REVERT_KEYS:
            continue
        cp = ctrs.get(r["ctr"])
        if not cp:
            continue
        d = json.load(open(cp, encoding="utf-8"))
        items = d.get("items") or []
        u = next((x for x in SU.build_units(items)
                  if any(m.get("id") == r["id"] for m in x["members"])), None)
        if not u:
            continue
        mem = [m.get("id") for m in (u.get("members") or [])]
        ub = u["bbox"]
        old = [ub[0] - 30, ub[1] - 30, ub[2] + 30, ub[3] + 30]
        new = V1.snap_crop_to_items(ub, items, mem, pad=30)
        if [round(v, 2) for v in new] != [round(v, 2) for v in old]:
            changed.append({"r": r, "cp": cp, "items": items, "crop": new,
                            "old_crop": old, "mem": mem})
    print("changed rows:", len(changed))
    for c in changed:
        r = c["r"]
        print("  %-8s %-6s %-16s crop %s -> %s (%.0fx%.0f)" % (
            r["req"], r["id"], (r["token"] or "")[:16], c["old_crop"], [round(x, 1) for x in c["crop"]],
            c["crop"][2] - c["crop"][0], c["crop"][3] - c["crop"][1]))
        # 记录供参考（不改 row）
        r["_snap_crop"] = [round(x, 1) for x in c["crop"]]
    if dry:
        return

    os.makedirs(BAK_DIR, exist_ok=True)
    for fn in (HARN_JSON, RAW_JSON):
        b = os.path.join(BAK_DIR, os.path.basename(fn) + ".before_snap")
        if not os.path.exists(b):
            shutil.copy2(fn, b)

    # 渲染新裁剪图（600dpi）
    for c in changed:
        r, cp = c["r"], c["cp"]
        d = json.load(open(cp, encoding="utf-8"))
        items = d.get("items") or []
        c0 = items[0].get("coord") or {}
        psize = (int(c0.get("page_w") or 3507), int(c0.get("page_h") or 2480))
        ctr_dir = os.path.dirname(cp)
        reqd = os.path.basename(os.path.dirname(os.path.dirname(ctr_dir)))
        src = V1.find_source(reqd, ctr_dir)
        page = next((x.get("page") or 1 for x in items if x.get("id") == r["id"]), 1)
        png = os.path.join(HARN, r["ctr"].replace(" ", "_")[:28] + "_" + r["id"] + ".png")
        ok = V1.render(src, page, c["crop"], png, pad_px=0, dpi=600, page_size=psize)
        if not ok:
            print("  render fail", r["id"])
            continue
        from PIL import Image
        w, h = Image.open(png).size
        r["png"] = png
        r["w"], r["h"] = w, h
        r["vertical"] = h > w * 1.6

    import gpu_lease
    card = VH.kb_card()
    active = [c for c in changed if os.path.exists(c["r"].get("png") or "")]

    # A. qwen 描述式 + 全量卡
    rs = gpu_lease.run_batch("qwen_l2b", [{"image": c["r"]["png"], "prompt": VH.read_prompt_for("qwen_l2b"),
                                           "max_tokens": 320, "system": card} for c in active])
    for c, x in zip(active, rs):
        c["r"]["qwen_read"] = (x.get("text") or "").strip()
        c["r"]["qwen_fails"] = [f["test"] for f in RC.check_reading(c["r"]["qwen_read"])]

    # B. qwen 照抄式（Q0 一行）
    rs = gpu_lease.run_batch("qwen_l2b", [{"image": c["r"]["png"], "prompt": COPY_PROMPT,
                                           "max_tokens": 160} for c in active])
    for c, x in zip(active, rs):
        c["r"]["copy_read"] = (x.get("text") or "").strip()
        c["r"]["copy_fails"] = [f["test"] for f in RC.check_reading(c["r"]["copy_read"])]

    # C. 旋 90°（原来有 rot_read 或竖排才跑）
    rot_rows = [c for c in active if c["r"].get("rot_read") or c["r"].get("vertical")]
    if rot_rows:
        rq = []
        for c in rot_rows:
            rp = c["r"].get("rot_png") or os.path.join(HARN, c["r"]["id"] + "_rot.png")
            VH.rotate_image_90(c["r"]["png"], rp)
            # make_pack 优先找 <png>_rot.png，保持两处一致
            alt = c["r"]["png"][:-4] + "_rot.png"
            if alt != rp:
                VH.rotate_image_90(c["r"]["png"], alt)
            c["r"]["rot_png"] = rp
            rq.append({"image": rp, "prompt": NEUTRAL, "max_tokens": 160})
        rr = gpu_lease.run_batch("qwen_l2b", rq)
        for c, x in zip(rot_rows, rr):
            c["r"]["rot_read"] = (x.get("text") or "").strip()

    # D. hunyuan OCR 式
    rs = gpu_lease.run_batch("hunyuan_l2", [{"image": c["r"]["png"], "prompt": VH.read_prompt_for("hunyuan_l2"),
                                             "max_tokens": 220} for c in active])
    for c, x in zip(active, rs):
        c["r"]["hunyuan_read"] = (x.get("text") or "").strip()

    for c in active:
        r = c["r"]
        r["grade_verdict"] = RC.surface_grade_verdict(
            (r.get("rot_read") or r.get("qwen_read") or ""), [r.get("hunyuan_read") or ""])

    # 写回 raw + harness
    changed_keys = {(c["r"]["req"], c["r"]["id"], c["r"]["ctr"]) for c in active}
    hk = {(r["req"], r["id"], r["ctr"]): r for r in hrows}
    for r in rrows:
        k = (r["req"], r["id"], r["ctr"])
        if k in changed_keys and k in hk:
            src = hk[k]
            for f in ("png", "w", "h", "vertical", "qwen_read", "qwen_fails", "copy_read",
                      "copy_fails", "rot_png", "rot_read", "hunyuan_read", "grade_verdict"):
                if f in src:
                    r[f] = src[f]
        r.pop("_snap_crop", None)
    for r in hrows:
        r.pop("_snap_crop", None)
    json.dump(har, open(HARN_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(rrows, open(RAW_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("updated rows:", len(active))


if __name__ == "__main__":
    main()
