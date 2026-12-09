# 输出 Schema 说明 v0.1（req-parse/0.1）

> 权威机器文件：`req-parse.0.1.schema.json` ｜ 本文件只讲设计取舍，不改字段定义。
> 决议依据：`待定清单六问定案_2026-12-01.md`。

## 一、顶层结构一句话

```
{
  schema_version / doc_id / tenant / project / units / parsed_at / parser / source   ← 头部
  items            ← 逐条需求事实（一条 item 只承载一个字段）
  trace            ← MUST_TRACE 11 字段投影（引用 B 区，不定义）
  unmapped_phrases ← MAP_TABLE 接不住的候选措辞（A 区暴露，不判定）
  open_questions   ← 反问话术（喂给草案 ③ 缺口追问层）
}
```

## 二、关键设计取舍

| 设计 | 取舍 | 理由 |
|---|---|---|
| `items` 一条一个字段 | 拆细不拆粗 | 出处三元组（page/locator/quote）只有在字段粒度上才能逐条对质；合并条目会让冲突定位失效 |
| `trace` 11 键 `required` | 允许 `null`、禁止缺键 | 缺键 = 模型"忘了想"，null = "文档确实没有"——两种情况必须可区分（B 区 `null ≠ 0` 同族纪律） |
| `trace.*.item_ids` 强制回指 | 空数组违规（minItems 1） | trace 无条款回指 = 翻译自造，是 B 区"拒发"情形的 A 区前兆，必须在源头拦 |
| `unmapped_phrases` 只暴露不判定 | A 不产 `UNTRACED_DECISION` | 判定权在 B 区接收侧；A 区越权判定会造成两个事实源（2026-11-30 全天教训） |
| `path` 必须在登记清单内 | 字段名不许现场造 | 措辞可多样，字段名必须收敛，否则评测无从对账、投影无法机读 |
| `quote ≤40 字` 逐字摘录 | 不许改写 | 改写过的"原文"无法当证据用 |

## 三、状态四态语义（问 4 定案的落点）

| status | 含义 | value | 附加义务 |
|---|---|---|---|
| `extracted` | 解析且置信 | 必填 | evidence 齐全 |
| `need_confirm` | 有线索但模糊/低置信 | 可 null | 进 `open_questions` |
| `conflict` | 文档内部矛盾 | 必填（可 null，但须 note 说明） | `conflict_with` + 双方 evidence |
| `missing` | 文档没有 | null | 不造默认值 |

## 四、校验与失败路径

1. VLM 原始输出 → jsonschema 校验（`additionalProperties: false`，多一个键即违规）。
2. 语义复核（脚本，随评测工具一并出）：trace.item_ids 全部存在于 items；conflict_with 互指成立；quote 能在 raw_text 定位。
3. 重试 ≤3 次仍不合格 → 顶层整体 `FAILED_PARSE`（解析产物不入下游），记录进 `_过程记录/`，禁止降级为自由文本输出。

## 五、版本纪律

- Schema 变更 = 版本号变更（req-parse/0.2…），旧版文件永不原地改（快照式演进，与 B 区契约包同思路）。
- `parser.prompt_version` 必须与 `_提示词与评测/` 内提示词文件版本一致，评测记录按 (schema_version, prompt_version, 模型) 三元组登记。
