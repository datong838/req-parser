# req-parser · 需求解析子项目（AI_CAD 蓝图 ① 多模态解析层）

> 建立：2026-11-24 ｜ 状态：**Phase 0 骨架就绪**
> 蓝图：`D:\work\projects\AI_CAD_草案.md` §四①（第 99~103 行）
> 宿主机：**16G 显卡机（Windows，本机）**——本子项目是蓝图明确分配给本机的阶段 1 职责。

---

## 一、职责边界（一图说清上下游）

```
用户（自然语言 + 图片 / PDF / DWG）
   │
   ▼
┌──────────────────────────────────────────────┐
│  req-parser（本子项目 = 蓝图①）              │
│  VLM 看图 + OCR + DWG 图元提取               │
│  → 输出 ParsedRequirement（结构化需求文本）   │
└──────────────────┬───────────────────────────┘
                   │ 结构化需求（低置信度字段标记"待确认"）
                   ▼
        Mac 知识库中枢（蓝图②③④⑤，不在本机）
                   │ 特征级建模计划 JSON
                   ▼
┌──────────────────────────────────────────────┐
│  cad_adepter（已封板 v1.0 = 蓝图⑥）          │
│  Adapter.run(task) → 操控三 CAD 施工          │
└──────────────────────────────────────────────┘
```

**本子项目只做"看懂需求"，不做规划（Mac 侧）、不碰 CAD（⑥已封板）。**

## 二、四大输入通道（蓝图定义）

| 通道 | 技术（蓝图原文） | 输出贡献 |
|---|---|---|
| 自然语言 | 文本规范化 | 需求文本 |
| 图片/照片 | VLM（Qwen-VL / DeepSeek-VL） | 几何形状、标注提取 |
| 扫描 PDF | PaddleOCR | 文字尺寸识别 |
| DWG/DXF | 图元提取（ezdxf 本机已验证；ODADGW/LibreDWG 备选） | 图元列表 + 尺寸表 |

**统一输出**：`ParsedRequirement` = 文本描述 + 图元列表 + 提取尺寸表；
低置信度字段必须标记"待确认"（交给 Mac 侧③缺口追问层处理）。

## 三、目录治理（沿用 cad_adepter 的铁律，2026-11-24 用户定）

> **可删的临时目录里绝不写入可复用的逻辑——包括测试脚本。**
> 判别法：删掉后再跑测试能不能自己长回来。

| 类别 | 路径 | 能否删 |
|---|---|---|
| **交付区** | `src/`（解析引擎代码）、`config/`（模型/通道配置） | ❌ 保留 |
| **回归区** | `tests/unit/`、`tests/integration/`、`tests/evidence/`、`scripts/*.py` | ❌ 保留（契约+套件） |
| **真·临时** | `tests/artifacts/`（解析中间产物）、`models/` 缓存 | ✅ 可删（自动重建/重下） |
| **参考资料** | `docs/`（设计笔记、与⑥的接口契约记录） | ❌ 保留 |
| **只读引用** | `../cad_adepter/`（封板项目，零写入） | ❌ 不可删不写入 |

## 四、与⑥（cad_adepter）的接口契约

- 本层**不直接调用** CAD；下游（Mac 侧④）产出的建模计划 JSON 才进 `Adapter.run(task)`。
- 若本层需要校验"我的输出最终能不能被⑥执行"（例如尺寸表字段名对齐 task_schema 的
  feature 参数名），**只读引用** `../cad_adepter/src/task_schema.json` 与
  `Adapter().resolved_schema(cad)`——别读留底区 schema（有已知漂移，见⑥ README）。
- 边界：蓝图⑤规则校验（尺寸链/公差合理性）在 Mac 侧；本层只做**结构化与置信度标记**，
  不做领域规则判断。

## 五、技术选型（Phase 0 待验证清单）

| 项 | 候选 | 验证方式 |
|---|---|---|
| VLM 看图 | Qwen-VL / DeepSeek-VL（本机 16G 显卡） | 先拿机械零件照片+手绘草图试提取 |
| OCR | PaddleOCR | 扫描图尺寸文字 |
| DWG/DXF | ezdxf（⑥已重度验证，含代理实体解码） | 复用⑥的 drawing_digest 经验 |
| 显存错峰 | 蓝图要求 VLM 与 CAD 错峰运行 | 解析时不启动 CAD 渲染任务 |

## 六、Roadmap

- [ ] P0：README 本文件 + 骨架（✅ 2026-11-24）
- [ ] P1：自然语言通道（输入规范化 → ParsedRequirement 文本部分）
- [ ] P2：L0 分流 + PDF 通道 + DWG/DXF 图元通道（复用⑥经验，输出图元列表+尺寸表）
- [ ] P3：三引擎在岗——L1 PaddleOCR + L2 HunyuanOCR(GGUF) + **L3 TeleOCR（必选）** + 三票互证
- [ ] P4：L4 仲裁（可插拔后端：rule / local_vlm / codebuddy_cli / openai_compat）
- [ ] P5：四通道融合 + 置信度标记 + 交付 Mac 的序列化契约

> **文档总入口**：`docs/README.md`——哪份是现行方案、哪份是底稿、哪份只是归档，一页说清。
> 详细设计见 `docs/01-方案/感知层技术方案-v2_定稿整理版_2026-12-01.md`（**v2-final，唯一权威**）；
> 其底稿在 `docs/01-方案/需求解析方案_v1_底稿.md`（M1~M8、三票制规则、显存预算，**仅供追溯，不得据此实施**）。

## 〇、先读这一页

交付物是**需求文档的解析**（`ParsedRequirement`），审图只是它的质检消费者。
判据准入三条（来源正当 / 可泛化 / 不造数据）与每波自问清单见 **`docs/99-archive/任务方向.md`**。
阈值与模板依赖分别在 `config/thresholds.json`、`config/template.json`（逐条标来源）。

## 五、怎么跑（2026-11-26 更新）

```bash
# 单份图纸：契约 JSON + 自包含复核页 + 纯文本 + 复核清单 CSV
python scripts/run_audit.py <dxf> [--truth tests/truth/t01_t05_truth.json]

# 一整个目录：每份一份报告 + 汇总索引（失败标红、跳过项显式计数）
python scripts/batch_audit.py <目录> [--outdir out/batch_x]

# 闸门 1：VER 与 VAL 并排（VER=单元 912 条；VAL=留出集）
python scripts/ci_all.py
python scripts/ci_all.py --strict   # 发布前：VAL 也必须过

# 闸门 2：CLI 冒烟（留出集 3 张，成功 或 明确拒绝，不许假成功）
python scripts/smoke_cli.py

# 闸门 3：静默吞异常清单（当前 22 处 / 白名单 10 / 债务 12）
python scripts/lint_silent.py

# 闸门 4：确定性（配置锁 + 同输入三次同哈希）
python scripts/check_determinism.py --dry

# 闸门 5：指标回归 + 显存
python scripts/regress_e2e.py
python scripts/watchdog.py
```

单份产出（`out/audit_<名>/`）：

| 文件 | 给谁用 |
|---|---|
| `audit.html` | 设计/工艺：自包含报告（结论分级 + 能力边界 + 真值对照） |
| `findings.csv` | 工艺复核：一行一条，可直接透视筛选（UTF-8 BOM） |
| `audit.json` | 下游程序：结构化结果 |
| `audit.txt` | 邮件/日志：纯文本 |

批量产出（`out/batch_<目录>/`）：`index.html` / `index.csv` / `summary.json` + 每份的子目录。

## 六、留出集（VAL）

开发集（`工程图审核`）已被反复使用、**不能再当尺**。留出集是
`工程实例/测试例子批次2` 的第 2~10 组（9 组 40 件），MD5 封存在
`tests/validate/heldout_manifest.json`，第 1 组因与开发集重复已剔除。

```bash
python scripts/register_heldout.py "<批次2 目录>"   # 登记 + 封存（只在新增批次时跑）
python scripts/dwg2dxf.py                          # DWG→DXF（accoreconsole）
python scripts/run_validate.py                     # VAL：哈希校验 + 结构可用性
python scripts/ci_all.py                           # VER/VAL 并排
```

**纪律**：留出集只用一次。跑出的分数如实记录，**不据此修改判据**；
要改只能回开发集改，改完换新的一批。详见 `docs/99-archive/任务方向.md` 第八部分。
