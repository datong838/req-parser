# I0396 · 9 761外管 · `6dmmediately after this `

> 桶：**03-待人工 · C023_OCR_NOISE_FRAGMENT** ｜ 需求：**9 761外管** ｜ 条目 id：`I0396`
> 本文档由 `scripts/issue_dossier.py` 生成，**所有读数原样取自 contract.json**，未手写。

## 一、定位（客观）

| 项 | 值 |
|---|---|
| 需求 | 9 761外管 |
| 原始 PDF | [`../../_原始图纸/9 761外管/26111A00262-0101.pdf`](../../_原始图纸/9 761外管/26111A00262-0101.pdf) |
| 契约目录 | `26111A00262-0101` |
| 页 | 4 |
| bbox（px@300） | `[628.7, 2010.1, 954.6, 2041.2]` |
| bbox 宽 | 325.9 px（27.6 mm） |
| bbox 高 | 31.1 px（2.6 mm） |
| 裁剪图像素 | 1158 × 274（含 pad 30、zoom 3） |
| 裁剪图墨迹占比 | **17.00%** |


| 中心位置（mm，粗算） | 67.0, 171.5 |
| 问题处裁剪 | ![crop](img/I0396_6dmmediately_after_thi_crop.png) |
| 整页定位（红框） | ![page](img/I0396_6dmmediately_after_thi_page.png) |

## 二、客观事实（契约原样，未改动）

| 字段 | 值 |
|---|---|
| 交付读数 `token` | `6dmmediately after this te` |
| `domain` | `dimension` |
| `status` | `OCR_NOISE` |
| `review_required` | `True` |
| `l4.reason_code` | `C023_OCR_NOISE_FRAGMENT` |
| `l4.decision` | `not_required` |
| `sources`（读到它的引擎） | `["hunyuan_l2"]` |
| `votes`（逐引擎原始读数） | `{"hunyuan_l2": "6dmmediately after this te"}` |
| `dimension` | `{"nominal": null, "mode": "none", "upper": null, "lower": null, "raw": "6dmmediately after this te", "anchor": null, "form_sym": null, "datum": null}` |
| `dup_of` | `-` |
| `conf` | `None` |
| `note` | 单源且形态不可信（不含任何有效数字/文字（疑似 OCR 碎片））→ 记为 OCR 碎片，仍占人工队列 |
| `extra` | `null` |

## 三、同位置旁证（IoU > 0.35 的其它条目）

（同页无 IoU>0.35 的其它条目）

## 四、推导：它为什么是现在这个样子

**成因分类：OCR 碎片（形态非法）**

形态上不构成一条尺寸（如数量后接裸零、残片），`legal()` 判为噪声片段 → 交人工确认是否判废。

## 五、破坏形态

- `parse_dimension` 对整串给不出名义值（`mode='none'`）→ 交付的是「没有数值的尺寸」。

## 六、需你确认

- 小图（`img/I0396_6dmmediately_after_thi_crop.png`）是否确实是该标注？
- 该处的真实读数是什么？（契约给不出，需看图或真值）

## 七、备注

- 契约 note：单源且形态不可信（不含任何有效数字/文字（疑似 OCR 碎片））→ 记为 OCR 碎片，仍占人工队列
