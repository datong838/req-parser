# -*- coding: utf-8 -*-
"""从 schema/reason_codes.json 生成人读文档 docs/03-契约/原因码注册表_v1.md。

**文档由注册表生成，不手改** —— 保证「代码用的码」与「文档写的码」永不漂移。
改原因码 → 改 JSON → 跑本脚本。

  python scripts/gen_reason_codes_doc.py [--check]
  --check 只比对不写盘（CI/单测用），不一致则退出码 1
"""
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import reason_codes as rc  # noqa: E402

OUT = os.path.join(ROOT, "docs", "03-契约", "原因码注册表_v1.md")

HEAD = """# 原因码注册表 v1（`{version}`）

> **本文档由 `schema/reason_codes.json` 自动生成，禁止手改。**
> 改原因码 = 改 JSON → 跑 `python scripts/gen_reason_codes_doc.py`。
> 校验：`python src/reason_codes.py`（含编号格式/重复/字段完整性/段位一致）。
>
> ⚠ **禁止用 Markdown 编辑器（Obsidian/Prettier 等）对此文件"格式化表格"**。
> 2026-12-09 实测：Obsidian 自动对齐了 D 段表格的填充空格，
> 导致 `test_reason_codes` 5.1「生成文档与注册表一致」误报不一致（24→23）。
> 本文件只需纯文本；格式化请关掉，或先关 vault 再跑生成器。

## 为什么要有这张表

方案 §6.2 明文要求「入口拦截（M1b）+ 显存（§6.1）+ 协议拒收三处**同一套机制**维护，
禁止各起各的」。建档前盘了一遍代码：**这套机制一条都不存在** ——
`grep 'reason_code|REASON|原因码'` 在 `src/` `scripts/` 下**零命中**。
现有的只有两样东西，都不是原因码：

| 现有的 | 位置 | 是什么 | 为什么不能当原因码用 |
|---|---|---|---|
| `DisciplineViolation(code, msg)` | `src/guards.py` | **守卫纪律码**（G1~G8），拦"自己人犯错" | 它描述**流程违规**，不描述**对象为什么失败**。混用会让"文件坏了"和"我违规了"统计到一栏 |
| `DeliverRefused(reasons)` | `src/deliver.py` | 自由文本拒收理由列表 | **自由文本**，不可聚合、不可归因、无法做 rejected 率趋势 |
| `manifest.skipped` | `src/manifest.py` | 静默点计数器 | 只有**数量**没有**原因**，审计时无法回答"为什么跳过" |

所以本表是三段合流后的**唯一权威**。守卫纪律码保留独立（`G*` 命名空间），
两者在字段上分开：`reason_code` vs `discipline_code`。

## 三段 + 一段的划分

| 段 | 名字 | 判什么 | 谁产生 | 落点 |
|---|---|---|---|---|
| **A** | 文件级（M1b 入口） | 整件进不进队列、以什么身份进 | 入口拦截 / 去重 | `failed/` `duplicate/` `quarantine/` / 标记 |
| **B** | 页级（处理中） | 单页 failed / 降级 / 跳过 | 渲染、OCR、互证、GPU | `failed/` / 重试 / 复用 |
| **C** | 字段级（四态归因） | 一个 field 为什么是 `need_confirm` / `conflict` | 投票、L4、契约映射 | 该 field 的 `reasons` |
| **D** | 协议级（回执/校验） | 为什么拒收 / 为什么不算数 | 本仓 schema 校验器、KB 回执 | 回执 / `rejected` |

## 五条使用纪律

1. **原因是审计凭据，不是日志文本。** `reason_code` 字段只准放本表的编号，
   不准放 `"渲染失败了"` 这种自由文本。
2. **多原因 + 单 primary。** 一个对象可同时命中多个（假文本层 **且** 内嵌图解码失败），
   但上报只能有一个 `primary_reason`，其余进 `secondary_reasons`——
   否则"失败原因分布"永远算不出比例。
   `primary` 的挑选规则已固化在代码里：**终态优先 → 段位 A>B>C>D → 编号小优先**。
3. **编号永不复用。** 废弃就 `deprecated: true` 保留在原位，删除行会让历史数据无法解释。
4. **改语义必升版本。** `reason-codes/1.x` 内只允许新增编号与新字段；
   任何编号的**含义**变化必须升 minor 版本并在本节记变更日志。
5. **`terminal` 与 `retryable` 不互斥。** `terminal=true, retryable=true` 的语义是
   "可以先重试，重试耗尽后进终态"（如 `B001_RENDER_FAIL`）。
   `terminal` 回答"最终落到哪"，`retryable` 回答"能不能先再试一次"。

## 编号规则

`[ABCD][3位数字]_[大写下划线描述]`

- 段位字母必须与所在段一致（校验器强制）
- 数字在段内递增，废弃保号（允许缺口，校验器只告警不报错）
- 新增一律追加到段末，**不要插空**（插空会让编号与时间序脱钩，审计对不上）

---
"""

TAIL = """
---

## 与「四态」的对应关系

四态是**结论**，原因码是**结论的来由**。一个 `need_confirm` 有多种来由，
必须能区分——因为处置动作完全不同：

| 四态 | 可能的原因码 | 处置差异 |
|---|---|---|
| `extracted` | 无（或仅 `A007`/`A009` 这类非阻断标记） | 正常交付 |
| `need_confirm` | `C001` 单源 / `C002` 两家未仲裁 / `C003` 仲裁判都不对 / `C005` OCR 缺口 / `C006` 螺纹推断 / `C010` 公差解析失败 | 进人工/复核队列 |
| `conflict` | `C004` | 进 L4 工单 |
| `missing` | `A012` 孤件 / 该字段完全无证据 | 反问客户或标缺口 |

## 变更日志

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-02 | `reason-codes/1.0` | 建档。A=12 / B=12 / C=12 / D=5，共 41 条。三处合流（M1b 入口 / 显存 / 协议拒收）+ L0 四类分流 + 四态归因 |
"""


def render():
    reg = rc.load()
    return HEAD.format(version=reg["version"]) + rc.as_table() + TAIL


def main():
    body = render()
    check = "--check" in sys.argv
    if check:
        if not os.path.exists(OUT):
            print("缺失: %s" % OUT)
            return 1
        cur = io.open(OUT, encoding="utf-8").read()
        if cur != body:
            print("不一致：文档已被手改，或注册表变更后未重新生成 → %s" % OUT)
            return 1
        print("一致 ✓")
        return 0
    tmp = OUT + ".tmp"
    # newline="\n"：Windows 下 io.open 默认把 \n 转成 \r\n，会让整份文档在
    # git diff 里变成"全文重写"（153 行假改动把真实变更埋掉）。行尾必须钉死 LF。
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(body)
    os.replace(tmp, OUT)
    print("写入 %s（%d 字符）" % (OUT, len(body)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
