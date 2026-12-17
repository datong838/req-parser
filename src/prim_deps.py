# -*- coding: utf-8 -*-
"""prim_deps.py — prim_container 的外部依赖适配层（2026-12-17 通道隔离优化）。

## 为什么要有这一层

prim_container 是「第 5 路读数」的**纯视觉 CPU 通道**，但它过去直接 import：
  - `ocr_l1._engine`（① 渲染通道的行级 det+rec 引擎私有符号）
  - `pdf_channel.render_clip`（① 通道的局部超采样渲染）

两条都是跨通道依赖：改 ocr_l1 的私有引擎或 pdf_channel 的裁剪签名，
就会牵动 prim_container——正是"改一个通道不影响其他通道"要消掉的耦合。

## 做法

具体引擎/通道的 import 只在本适配层出现，且**惰性**（首次调用才 import，
不增加启动依赖）。prim_container 只认下面两个中立入口：

  prim_deps.ocr_engine()    → 一个 paddle 行级引擎实例（带 .predict）
  prim_deps.render_clip(...) → {"png","width","height","dpi","scale"}

外部可在运行时注入替代实现（测试替身 / 换渲染后端 / 换引擎），不必改 prim_container：

  prim_deps.set_ocr_factory(lambda: my_engine)
  prim_deps.set_render_clip(my_fn)

不注入时走惰性默认，行为与拆分前**完全一致**。
"""
_OCR_FACTORY = None      # () -> 引擎实例（.predict(img_path)）
_RENDER_CLIP = None      # (path,page_no,rect_px,src_dpi,dpi,outdir) -> dict


def set_ocr_factory(fn):
    """注入行级 OCR 引擎工厂；传 None 恢复惰性默认（ocr_l1._engine）。"""
    global _OCR_FACTORY
    _OCR_FACTORY = fn


def set_render_clip(fn):
    """注入局部超采样渲染函数；传 None 恢复惰性默认（pdf_channel.render_clip）。"""
    global _RENDER_CLIP
    _RENDER_CLIP = fn


def ocr_engine():
    """返回行级 det+rec 引擎实例。默认惰性取 ocr_l1._engine()。"""
    global _OCR_FACTORY
    if _OCR_FACTORY is None:
        from ocr_l1 import _engine
        _OCR_FACTORY = _engine
    return _OCR_FACTORY()


def render_clip(path, page_no, rect_px, src_dpi=300, dpi=900, outdir=None):
    """局部超采样渲染。默认惰性委托 pdf_channel.render_clip（签名/返回值不变）。"""
    global _RENDER_CLIP
    if _RENDER_CLIP is None:
        import pdf_channel
        _RENDER_CLIP = pdf_channel.render_clip
    return _RENDER_CLIP(path, page_no, rect_px, src_dpi=src_dpi, dpi=dpi, outdir=outdir)
