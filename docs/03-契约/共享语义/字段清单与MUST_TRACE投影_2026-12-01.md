# 字段清单与 MUST_TRACE 投影（v0.1）

> 性质：A 区字段登记清单（`items[].path` 只允许取此清单内的路径）。
> 接缝纪律：MUST_TRACE 11 字段**权威定义在 B 区** `../适配层接口方案/契约机读/data-dictionary.json → requirement_trace`，本文件只标投影关系，**不复制定义**。
> 状态：v0.1 为初始清单，**随真实语料扩充**；扩字段 = 本文件升版 + 评测记录留痕，不许解析时现场造字段名。

## 一、投影标记说明

- ⛓ = MUST_TRACE 投影成员（11 个，路径逐字引用 B 区）
- ○ = A 区自有字段（超集增量）

## 二、几何与特征

| path | 名称 | 标记 | 值类型 |
|---|---|---|---|
| `feature.kind` | 特征类型（值域=词典 §1b 需求特征词表，参照 B 区 plan_ops 对齐；rib/step 为增量） | ○ | 枚举 |
| `profile.shape` | 轮廓形状 | ○ | 枚举 |
| `profile.diameter` | 直径 | ⛓ | number |
| `profile.depth` | 深度 | ⛓ | number |
| `profile.through` | 通孔与否 | ⛓ | boolean |
| `profile.through_mode` | 贯穿方式 | ⛓ | 枚举（经 B 区 MAP_TABLE：通孔→through:true / up_to_last） |
| `profile.depth_mode` | 深度方式 | ⛓ | 枚举（经 B 区 MAP_TABLE：盲孔→through:false / depth_override） |
| `pattern.kind` | 孔阵排布 | ⛓ | 枚举（经 B 区 MAP_TABLE：圆周均布→circular / 矩形阵列→rect） |
| `pattern.count` | 孔数 | ⛓ | integer |
| `pattern.pcd` | 分布圆直径 | ⛓ | number |
| `geometry.position` | 位置引用（文字描述，非坐标） | ○ | string |

> 投影成员的**契约值域**（如 `circular` / `rect` / `internal` / `external`）以 B 区 MAP_TABLE 为唯一映射路径——A 区提示词只教"识别措辞"，措辞→契约值的映射表逐字引用 B 区，A 区副本仅限提示词内嵌的只读快照并标注来源与版本。

## 三、螺纹

| path | 名称 | 标记 | 值类型 |
|---|---|---|---|
| `thread.gender` | 内/外螺纹 | ⛓ | 枚举（经 B 区 MAP_TABLE：内螺纹→internal / 外螺纹→external） |
| `thread.spec` | 螺纹规格 | ⛓ | string（如 M8、Tr20×4） |
| `thread.pitch` | 螺距 | ○ | number |

## 四、材料与热处理

| path | 名称 | 标记 | 值类型 |
|---|---|---|---|
| `material.grade` | 牌号（45 / Q235 / 6061-T6…） | ○ | string |
| `material.heat_treatment` | 热处理要求 | ○ | string |
| `material.hardness` | 硬度要求 | ○ | string |

## 五、公差与表面

| path | 名称 | 标记 | 值类型 |
|---|---|---|---|
| `tolerance.grade` | 尺寸公差等级（如 H7/g6） | ○ | string |
| `tolerance.geo[]` | 形位公差（类型+基准+值） | ○ | array |
| `surface.roughness` | 粗糙度 Ra | ○ | number |

## 六、工艺与数量

| path | 名称 | 标记 | 值类型 |
|---|---|---|---|
| `process.finish` | 表面处理（镀锌/氧化/发黑…） | ○ | string |
| `process.remark` | 其他工艺约束 | ○ | string |
| `quantity.total` | 数量 | ○ | integer |

## 七、交付与文档

| path | 名称 | 标记 | 值类型 |
|---|---|---|---|
| `deliverable.format` | 交付格式（值域复用 B 区 `enums.output_format`：prt/step/CATPart；dwg 为 A 区增量，登记于词典，待 B 区扩表后收编） | ○ | 枚举 |
| `deliverable.drawing_req` | 图幅/比例/图框要求 | ○ | string |

## 八、头部直传字段

`units` 在头部与 trace 双落位（⛓；值域复用 B 区 `enums.units`=mm/deg，措辞映射走 MAP_TABLE「单位」组；inch 等契约外表述→need_confirm 不产值）。`tenant` / `project` 为头部 ASCII 代号，不进 items（脱敏纪律，见 `_语料/README.md`）。

## 八·补、标识符语法（对接 B 区溯源链）

`item_id` 强制小写 `i001` 起（schema pattern `^i[0-9]{3}$`）——产出后可直挂 B 区 `field_grammar.source` 锚点 `req:<item_id>`，**同一个语义、同一套表达**：A 区拆解字段进 B 区计划零转译、全程可溯。

## 九、投影核对表（A 区自检用）

B 区 `requirement_trace.MUST_TRACE.fields`（引用路径，非复制定义）：

```
profile.through / profile.through_mode / profile.depth_mode
thread.gender / thread.spec
pattern.kind / pattern.count / pattern.pcd
profile.diameter / profile.depth
units
```

自检规则：schema `trace` 的 required 键集与本表逐字相等（schema 文件已内置 required）；本清单中 ⛓ 数量必须恒为 11，多或少都算本文件违规。
