# -*- coding: utf-8 -*-
"""settings.py — 路径与样本清单的**唯一来源**（禁止在逻辑里写死）。

背景（用户 2026-11-25 明确要求）："你是通用逻辑，不要写死一些数据。"
实测踩到的坑：
  - regress_e2e 里写死两个绝对路径 → 换机器/换样本就断
  - engines.py 里写死 HunyuanOCR 模型路径 → 换部署位置就断
  - e2e 里写死某张图的核对字段（AL6063/外管）→ 换图后检查全是 ✗（已改自动）

约定：
  1. 所有路径来自 `config/paths.json`，可用环境变量覆盖
  2. 逻辑代码只 import 本模块，不出现盘符/绝对路径
  3. 样本清单（回归用）也在这里，加样本=改 JSON，不改代码
"""
import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CONFIG_PATH = os.path.join(ROOT, "config", "paths.json")
THRESHOLDS_PATH = os.path.join(ROOT, "config", "thresholds.json")
TEMPLATE_PATH = os.path.join(ROOT, "config", "template.json")
LEXICON_PATH = os.path.join(ROOT, "config", "lexicon.json")

# 默认值只用于"首次运行自动生成配置"，逻辑里不再依赖这些字面量
_DEFAULTS = {
    "ocr_root": "D:/work/projects/ocr",          # 公用能力根（只读，见 G5）
    "samples_root": "D:/work/projects/工程实例",   # 样本根目录
    "models_dir": "models",                       # 本仓库内模型目录（相对 ROOT）
    "samples": [
        {"name": "36111A00937-0101A", "path": "测试例子/需求/36111A00937-0101A.PDF"},
        {"name": "T01_矩形花键套-正确图纸", "path": "工程图审核/T01_矩形花键套-正确图纸.pdf"},
    ],
}

_cache = None


def _load():
    global _cache
    if _cache is not None:
        return _cache
    cfg = dict(_DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    else:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)

    # 环境变量覆盖（部署/CI 用，不改文件）
    if os.environ.get("REQ_PARSER_OCR_ROOT"):
        cfg["ocr_root"] = os.environ["REQ_PARSER_OCR_ROOT"]
    if os.environ.get("REQ_PARSER_SAMPLES_ROOT"):
        cfg["samples_root"] = os.environ["REQ_PARSER_SAMPLES_ROOT"]
    if os.environ.get("REQ_PARSER_MODELS_DIR"):
        cfg["models_dir"] = os.environ["REQ_PARSER_MODELS_DIR"]
    _cache = cfg
    return cfg


_thr_cache = None
_tpl_cache = None
_lex_cache = None
_meta_cache = None


def _read_json(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def thresholds():
    """阈值配置（config/thresholds.json）。缺失时返回空结构，调用方用自己的默认值。

    返回 {"values": {...}, "sources": {...}}
    """
    global _thr_cache
    if _thr_cache is None:
        cfg = _read_json(THRESHOLDS_PATH) or {}
        _thr_cache = {"values": dict(cfg.get("values") or {}),
                      "sources": dict(cfg.get("sources") or {})}
    return _thr_cache


def threshold(name, default=None):
    return thresholds()["values"].get(name, default)


def threshold_sources():
    return dict(thresholds()["sources"])


def thresholds_meta():
    """阈值的来源与生命周期（config/thresholds.json 的 meta 段，方案 §6.3）。

    与 `thresholds()` 分开：`values` 是代码要的数，`meta` 是给人审计的账。
    这两者混在一起时，改数的人看不见来源，改来源的人碰不到数。
    """
    global _meta_cache
    if _meta_cache is None:
        cfg = _read_json(THRESHOLDS_PATH) or {}
        _meta_cache = dict(cfg.get("meta") or {})
    return _meta_cache


def assumed_or_measured():
    """需要回显给下游的阈值（assumed/measured）→ {key: meta}。

    方案 §6.3：「标 assumed 的必须同时在契约输出里回显该阈值，让下游和客户
    看得见『这个数是我们拍的』。静默的假设比错误的假设更贵。」
    """
    return {k: v for k, v in thresholds_meta().items()
            if (v or {}).get("source") in ("assumed", "measured")}


_DEFAULT_TEMPLATE = {
    "frame": {
        "layer": "图框层",
        "block_keywords": ["landscape"],
        "exclude_keywords": ["标题栏", "图样代号", "附加栏"],
        "paper": {"A4": [297.0, 210.0], "A3": [420.0, 297.0]},
        "default_paper": "A3",
    },
    "title_block": {"keyword": "标题栏"},
}


def template():
    """企业模板依赖（config/template.json）：图框图层/块名关键字/纸张尺寸。"""
    global _tpl_cache
    if _tpl_cache is None:
        cfg = _read_json(TEMPLATE_PATH) or {}
        merged = {}
        for sec, defaults in _DEFAULT_TEMPLATE.items():
            merged[sec] = dict(defaults)
            merged[sec].update(cfg.get(sec) or {})
        _tpl_cache = merged
    return _tpl_cache


_DEFAULT_LEXICON = {
    "heat_terms": ["淬火", "调质", "调制", "正火", "回火", "时效", "渗碳", "渗氮",
                   "硬度", "HRC", "HRB", "HBW", "HBS"],
    "heat_typo_map": {"调制": "调质"},
    "surface_mark_pattern": "Ra\\s*\\d",
    # 2026-12-13 按 GB/T 1182-2018 表1 对齐（依据卡 KB-002）：
    # 删 ⌗⌚⌐（不是形位公差符号）、补 ⏥平面度 ○圆度 ↗圆跳动
    "gt_symbols": ["⏤", "⏥", "○", "⌭", "⌒", "⌓", "∥", "⊥",
                   "∠", "⌖", "◎", "⌯", "↗", "⌰"],
}


def lexicon():
    """词表（config/lexicon.json）：热处理词、表面结构正则、形位公差符号。

    为什么外置：这些是**行业/企业词表**，不是代码逻辑。换一家企业、换一个行业
    （塑料件/铸件/焊接件）词表就变；写死在代码里等于把模板依赖又塞回逻辑（A④）。
    缺文件时用内置默认，保证单测与首次运行可用。
    """
    global _lex_cache
    if _lex_cache is None:
        cfg = _read_json(LEXICON_PATH) or {}
        # 以配置文件为准，默认值只补缺的键——**不许只挑默认里有的键**。
        # 第一版就踩了：新加的 material_prefixes 不在 _DEFAULT_LEXICON 里，
        # 被静默丢掉（词表更新了，代码看不见）。
        merged = dict(cfg)
        for k, v in _DEFAULT_LEXICON.items():
            merged.setdefault(k, v)
        _lex_cache = merged
    return _lex_cache


def get(key, default=None):
    return _load().get(key, default)


def ocr_root():
    return _load()["ocr_root"]


def models_dir():
    """返回绝对路径：仓库内模型目录。"""
    d = _load()["models_dir"]
    return d if os.path.isabs(d) else os.path.join(ROOT, d)


def model_path(*parts):
    """取仓库内模型文件绝对路径（如 model_path("teleocr", "x.gguf")）。"""
    return os.path.join(models_dir(), *parts)


def ocr_model_path(*parts):
    """取公用能力根下的模型路径（如 ocr_model_path("HunyuanOCR","gguf","x.gguf")）。"""
    return os.path.join(ocr_root(), *parts)


def samples():
    """回归样本清单：返回 [{name, path(绝对)}]，只保留存在的文件。"""
    root = _load()["samples_root"]
    out = []
    for s in _load().get("samples", []):
        p = s["path"]
        ap = p if os.path.isabs(p) else os.path.join(root, p)
        if os.path.exists(ap):
            out.append({"name": s.get("name") or os.path.splitext(os.path.basename(ap))[0],
                        "path": ap})
    return out


def describe():
    """打印当前生效配置（排障用）。"""
    c = _load()
    return {
        "config_file": CONFIG_PATH,
        "ocr_root": c["ocr_root"],
        "samples_root": c["samples_root"],
        "models_dir": models_dir(),
        "samples_found": len(samples()),
    }


if __name__ == "__main__":
    print(json.dumps(describe(), ensure_ascii=False, indent=2))
