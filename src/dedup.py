# -*- coding: utf-8 -*-
"""dedup.py — 入口去重四层指纹（D1 改造点 7）。

三条纪律（方案 §十九 / §二十三，违反任何一条都是事故）
--------------------------------------------------------
1. **不删不并**。本模块只产出 `duplicate` / `suspected_duplicate` 判定与证据，
   删件权在 KB 侧终闸。感知侧静默丢数据是不可接受的——图纸丢了没人知道。
2. **禁止 pHash 做相似聚类**。已实测证伪：`T05` 正确版与错误版 pHash 距离 **= 0**，
   5 对审计配对 aHash 距离全为 0。任何"图像相似即重复"的判定都会把错误图纸
   当重复丢掉 —— 那是**把错误留在库里、把正确删掉**的双重事故。
3. **双证才判真重复**。单 embedding / 单结构指纹只标 `suspected`，
   只有"字节强一致"这一层能判真重复。

四层（成本递增，命中即停）
--------------------------
  L1 `file_sha`           整件字节 SHA256          零误判，真重复唯一可靠口径
  L2 `image_shas`         内嵌图像字节 SHA + 尺寸   纯图像 PDF 必走（L3 在此塌陷）
  L3-lite `content_sig`   内容流字节数+摘要         15.3ms 级，比 get_drawings 快 62×
  L3-full `struct_fp`     8 元组结构指纹            68.9ms/页，仅在 lite 命中时复核
  L4 `text_suspect`       模板剥离后 embedding ≥0.75 需 bge-m3（未接，留接口）

L3 为什么只是 `suspected`：结构指纹有两副面孔——能区分 `T01~T05` 配对（矢量对象数不同），
但对纯图像 PDF **会塌陷**（3 件不同车型外管件指纹完全相同）。同指纹不等于同件。
"""
import hashlib
import os

# L4 阈值（方案 §十九 定稿：异类 max 0.706 / 同族 min 0.793，中间空档 0.087，取 0.75）
TEXT_SIM_THRESHOLD = 0.75


def file_sha(path, chunk=1 << 20):
    """L1：整件字节 SHA256。**唯一能判真重复的口径**（字节相同即同一件）。

    大文件分块读，不整份进内存 —— 图纸件可能几十上百 MB。
    """
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def image_shas(doc, page):
    """L2：[(sha16, ext, w, h)]。

    尺寸是判据的一部分：`DP13201-0178` 是 2480×3507 竖版，另两件是 3507×2480 横版，
    光看 SHA 不够时尺寸还能区分。
    """
    out = []
    for im in page.get_images(full=True) or []:
        try:
            info = doc.extract_image(im[0])
            out.append((hashlib.sha256(info["image"]).hexdigest()[:16],
                        info.get("ext", "?"),
                        int(info.get("width", 0)), int(info.get("height", 0))))
        except Exception:                       # noqa: BLE001
            out.append(("ERR", "?", 0, 0))
    return out


def content_sig(page):
    """L3-lite：内容流字节特征。**不做解码**，只取长度 + 摘要。

    方案 §二十二 实测：内容流字节数 15.3ms，`get_drawings` 946.6ms（62×）；
    且撞车组一致，可用于"先便宜地筛一遍，命中了再做贵的那一步"。
    """
    try:
        b = page.read_contents()
        return {"len": len(b), "sha8": hashlib.sha256(b).hexdigest()[:8]}
    except Exception:                           # noqa: BLE001
        return {"len": -1, "sha8": ""}


def struct_fp(page):
    """L3-full：8 元组结构指纹（尺寸 + paths/chars/imgs/fonts/curve）。

    **贵**（68.9ms/页）。只在 L3-lite 命中时才算，别在入口对每件无条件调。
    判别力有限（纯图像件塌陷），命中只标 `suspected`。
    """
    try:
        items = page.get_drawings()
    except Exception:                           # noqa: BLE001
        return {"fp": "", "paths": -1, "curve": -1}
    nc = sum(1 for it in items for x in it["items"] if x[0] == "c")
    nl = sum(1 for it in items for x in it["items"] if x[0] == "l")
    nre = sum(1 for it in items for x in it["items"] if x[0] == "re")
    try:
        chars = len("".join((page.get_text() or "").split()))
    except Exception:                           # noqa: BLE001
        chars = -1
    try:
        nimg = len(page.get_images(full=True) or [])
        nfont = len(page.get_fonts(full=True) or [])
    except Exception:                           # noqa: BLE001
        nimg = nfont = -1
    d = {"paths": len(items), "chars": chars, "imgs": nimg, "fonts": nfont,
         "curve": nc, "line": nl, "rect": nre,
         "w": round(page.rect.width, 1), "h": round(page.rect.height, 1)}
    # 与 scripts/m1b_dryrun.py 同口径（去掉 line/rect，保持 7 字段 + 尺寸 = 8 元组）
    s = "%s|%s|%d|%d|%d|%d|%d" % (d["w"], d["h"], d["paths"], d["chars"],
                                   d["imgs"], d["fonts"], d["curve"])
    d["fp"] = hashlib.sha256(s.encode()).hexdigest()[:10]
    return d


def fingerprint(path, deep=False):
    """一件的指纹集合。`deep=True` 才算 L3-full（贵）。

    返回：
      sha256      L1 整件字节
      pages       页数
      images      [(sha16, ext, w, h)]（首页全部内嵌图；纯图像件靠它区分）
      contents    [{"len","sha8"}] 每页内容流特征（L3-lite）
      structs     [{"fp", ...}] 每页结构指纹（仅 deep=True）
      chars       文本字符数（首页，用于判断"是否纯图像"）
    """
    import pymupdf
    out = {"file": os.path.abspath(path), "sha256": file_sha(path),
           "pages": 0, "images": [], "contents": [], "structs": [],
           "chars": 0, "error": ""}
    try:
        doc = pymupdf.open(path)
        try:
            out["pages"] = len(doc)
            if not out["pages"]:
                out["error"] = "零页"
                return out
            pg0 = doc[0]
            out["images"] = image_shas(doc, pg0)
            out["chars"] = len("".join((pg0.get_text() or "").split()))
            out["contents"] = [content_sig(p) for p in doc]
            if deep:
                out["structs"] = [struct_fp(p) for p in doc]
        finally:
            doc.close()
    except Exception as e:                      # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, e)
    return out


def compare(a, b, deep=False):
    """两件比对。返回 {"level","duplicate","suspect","why"}。

    level:
      EXACT    L1 字节相同 → **真重复**（唯一可靠判真）
      IMAGE    L2 图像字节+尺寸+页数全同 → 判重复（纯图像件的主力口径）
      STRUCT   L3 结构指纹相同 → **只标疑似**（纯图像件会塌陷，同指纹≠同件）
      CONTENT  L3-lite 内容流相同 → 只标疑似（同源重导出的一种迹象）
      NONE     以上都不命中
    """
    if a.get("error") or b.get("error"):
        return {"level": "NONE", "duplicate": False, "suspect": False,
                "why": "有件读不了，不做判定（fail-open，宁可不判也不误删）"}

    # —— L1：字节强一致 ——
    if a["sha256"] == b["sha256"]:
        return {"level": "EXACT", "duplicate": True, "suspect": False,
                "why": "整件字节 SHA256 相同"}

    # —— L2：内嵌图像字节 + 尺寸 + 页数全同 ——
    ia = sorted(a.get("images") or [])
    ib = sorted(b.get("images") or [])
    if ia and ia == ib and a["pages"] == b["pages"]:
        return {"level": "IMAGE", "duplicate": True, "suspect": False,
                "why": "内嵌图像字节+尺寸+页数全同（%d 张）" % len(ia)}

    # —— L3-full：结构指纹 ——
    if deep and a.get("structs") and a["structs"] == b.get("structs"):
        return {"level": "STRUCT", "duplicate": False, "suspect": True,
                "why": "结构指纹相同（**不判重复**：纯图像件指纹会塌陷）"}

    # —— L3-lite：内容流 ——
    ca = [c["sha8"] for c in (a.get("contents") or []) if c.get("sha8")]
    cb = [c["sha8"] for c in (b.get("contents") or []) if c.get("sha8")]
    if ca and ca == cb:
        return {"level": "CONTENT", "duplicate": False, "suspect": True,
                "why": "内容流字节相同（同源重导出迹象，仍需双证）"}

    return {"level": "NONE", "duplicate": False, "suspect": False, "why": ""}


def text_suspect(sim):
    """L4 阈值判定：模板剥离后的 embedding 相似度 → 是否疑似。

    **未接模型**（需 bge-m3 ONNX int8 + 模板剥离，方案 §十九 已定标定方法）。
    这里只把判据固化，避免以后有人凭感觉改阈值。
    """
    return {"suspect": sim >= TEXT_SIM_THRESHOLD, "sim": sim,
            "why": "模板剥离后相似度 %.4f %s 阈值 %.2f"
                   % (sim, "≥" if sim >= TEXT_SIM_THRESHOLD else "<",
                      TEXT_SIM_THRESHOLD)}


def group(fps, deep=False):
    """批量分组：返回 (dups, suspects)。

    dups     [[i, j, why], ...]   —— 可判真重复的对
    suspects [[i, j, why], ...]   —— 只疑似，**不许据此删件**
    """
    dups, suspects = [], []
    for i in range(len(fps)):
        for j in range(i + 1, len(fps)):
            r = compare(fps[i], fps[j], deep=deep)
            if r["duplicate"]:
                dups.append([i, j, "%s: %s" % (r["level"], r["why"])])
            elif r["suspect"]:
                suspects.append([i, j, "%s: %s" % (r["level"], r["why"])])
    return dups, suspects
