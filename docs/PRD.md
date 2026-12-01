# PRD — Enterprise Data Onboarding Workbench

> 版本：v1.0（Phase 0 基线）
> 状态：已确认，作为后续实现的验收依据
> 关联文档：HLD.md / DATABASE_DESIGN.md / API_DESIGN.md / SECURITY.md / DEVELOPMENT_PLAN.md

## 1. 背景与问题定义

企业系统实施（CRM / ERP / 电商中台 / 营销系统）中，历史数据接入通常由 FDE 或实施工程师手工完成：

1. 客户给来 3~30 个 Excel/CSV，字段命名各不相同（`cust_name` / `客户名称` / `CUSTOMER`）。
2. 需要人工逐列判断业务含义，再与目标系统 Schema 对齐。
3. 清洗规则散落在几十个一次性脚本里，无法复用、无法回溯。
4. 数据质量靠肉眼抽查，异常数据混入生产库后才发现。
5. 迁移出错无法定位是哪一行、哪条规则、哪次批次的产物。
6. 项目结束后没有可交付的核对报告，验收靠"数量对上了"。

**核心矛盾**：字段语义理解是非结构化问题（适合 LLM），而数据搬运、金额计算、幂等、事务必须绝对确定（必须由程序完成）。市面上要么是纯 ETL（要求人先把 Schema 想清楚），要么是纯 AI Agent（不可审计、不可回滚）。

**产品判断**：把"理解"和"执行"彻底分开。LLM 只在"建议层"工作，所有建议都以 `SUGGESTED` 状态落库，必须人工审批后才可能进入"执行层"；执行层是纯确定性引擎，规则可版本化、可测试、可回滚。

## 2. 产品定位

面向 FDE / 实施工程师 / 系统集成团队的自助式数据接入与迁移工作台。

- 不是通用 ETL 平台（不做调度编排、不做流批一体）。
- 不是 AI Agent（LLM 不持有数据库写权限，不生成可执行代码）。
- 是"迁移项目的作业系统"：把一次性人肉工程变成有状态、可审计、可复用的标准流程。

## 3. 目标用户与场景

| 角色 | 诉求 | 本产品提供 |
|---|---|---|
| FDE / 实施工程师 | 3 天内完成客户历史数据接入 | 画像 → 映射 → 清洗 → 校验 → 迁移 → 报告 的闭环 |
| 数据治理 / 交付经理 | 证明迁移正确、可验收 | 字段级核对、金额汇总核对、审计日志、可导出报告 |
| 客户 IT | 数据不被污染、可回滚 | 原始文件只读存档、隔离区、批次级回滚、租户隔离 |
| 开发 | 新行业复用 | 通用引擎 + 行业适配器（Schema/规则/模板） |

## 4. 核心工作流

```
数据接入 → 数据画像 → 业务语义理解(AI 建议) → Schema 映射(人工审批)
→ 清洗规则(建议+审批) → 数据清洗(确定性执行) → 质量校验 → 异常隔离
→ 人工处理 → 迁移(事务+幂等) → 结果核对 → 审计/追溯 → 报告
```

状态机（迁移批次）：

```
CREATED → VALIDATING → READY → RUNNING → COMPLETED
                                   ├→ PARTIAL_SUCCESS →（重试/回滚）
                                   └→ FAILED →（重试/回滚）→ ROLLED_BACK
```

映射状态机：`PENDING → SUGGESTED → APPROVED | REJECTED | NEEDS_REVIEW`。
规则状态机：`DRAFT → APPROVED | REJECTED`（仅 APPROVED 参与执行）。

## 5. 功能需求（含验收口径）

### FR-1 多源接入
- 支持 xlsx / csv / json；大小上限可配置（默认 50MB）；扩展名 + MIME + magic 头三重校验。
- xlsx 多 Sheet 识别，用户可选择 Sheet 建立数据集。
- 编码识别（UTF-8 / UTF-8-BOM / GBK / GB18030 / Latin-1），记录识别结果与置信度。
- 原始文件按 content hash 存档到对象目录，**只读**，永不改写；同项目同 hash 重复上传返回已有文件并标记 `duplicate_upload`。
- 文件版本：同一逻辑文件（同名）多次上传生成递增 `version`，旧版本保留。
- 解析结果写入 `source_rows`（JSONB），保留原始行号与原始单元格文本，供追溯。

**验收**：上传含 3 个 Sheet 的 xlsx，能列出 Sheet、字段、类型推断、行数与预览；原始文件 hash 前后一致。

### FR-2 数据画像
确定性 Python 生成，字段级指标：类型分布、空值数与比例、唯一值数、重复值数、Top 高频值、字符串长度分布（min/p50/p95/max）、格式异常计数（日期/数字/手机号/邮箱候选）、样例值（脱敏）。
**AI 只能读取画像结果做解释，不得生成任何统计数字。**
**验收**：同一文件重复画像结果完全一致（可 diff）。

### FR-3 AI 业务语义理解
输入：字段名、类型、样例、分布、用户业务描述、目标 Schema 候选字段。
输出严格 JSON（Pydantic + JSON Schema 双校验），字段：`source_field, suggested_target_field, business_meaning, confidence, reason, requires_confirmation`。
- 置信度 < 阈值（默认 0.75）或字段无法判断 → `requires_confirmation=true`，映射状态 `NEEDS_REVIEW`，不得自动 APPROVED。
- 记录 provider / model / prompt_version / 请求（脱敏）/ 响应 / 延迟 / token / 错误。
- AI 失败（超时、非法 JSON、5xx）→ 任务 `FAILED`，前端显式提示"AI 不可用，请人工映射"，流程不阻塞。

**验收**：断网/无 API Key 场景下，映射页面仍可 100% 手工完成迁移；AI 输出非法 JSON 时不入正式映射表。

### FR-4 Schema Mapping
- 名称规范化匹配（下划线/驼峰/中英混合/缩写词典）+ 类型兼容 + 样例模式；仅名称相似不得直接 APPROVED。
- 一对一映射为主；多对一/一对多显式建模（`mapping_group` + 转换规则），不允许隐式覆盖。
- 必填目标字段未映射 → 阻断进入迁移（`READY` 校验失败）。
- 映射方案可保存为模板、按版本复用（`field_mappings.version`，旧版本保留）。

### FR-5 清洗与转换引擎
内置确定性算子：`trim / lower / upper / date_parse / number_parse / currency_parse / enum_map / regex_replace / multi_value_split / concat / default / lookup / expression`。
- `expression` 为受控 AST 白名单表达式（禁止 import、属性访问、下标赋值、lambda、任意函数调用）。
- 支持按目标字段配置有序规则链；每条规则有版本、状态、测试用例。
- 规则必须"先预览（dry-run）→ 人工审批 → 再执行"；执行记录规则 ID + 版本。
- **不执行 LLM 生成的 Python / SQL。**

### FR-6 数据质量校验
规则类型：`required / unique / regex / range / enum / cross_field / foreign_key / custom_expression`。
级别：`ERROR / WARNING / INFO`。
- 校验结果逐行落 `validation_results`，ERROR 记录进入隔离区（`is_quarantined`）。
- 隔离记录不可迁移；支持 `WAIVED`（人工豁免，必须填写理由与操作人）。
- 规则修改产生新版本，历史校验结果保留（记录 rule_version）。

### FR-7 迁移引擎
- `migration_id` = 批次 UUID；`source_record_id` = 源行 UUID（同文件同 Sheet 同物理行恒定）。
- 幂等：目标表对自然键建唯一索引；`migration_records(batch_id, source_record_id)` 唯一；重复执行 `SKIPPED_DUPLICATE`。
- 事务：单批分块提交（默认 500/块），每块一个事务；块内失败整块回滚并记录失败行。
- 断点恢复：`checkpoint` 记录已处理 offset；重试从 checkpoint 继续。
- 回滚：按 `migration_id` 删除本批写入且未被后续批次修改的目标行；检测到后续变更 → 返回 `ROLLBACK_CONFLICT`，要求人工决策，**不做级联删除**。
- 迁移前强制校验：批次状态必须 `READY` 且无未处理 ERROR；未审核映射不得迁移。

### FR-8 可追溯
目标记录 → 源文件/Shel/行号/record_id → 映射版本 → 规则版本 → 校验结果 → 审核记录 → 批次 → 目标记录 ID。
`migration_records.lineage` 存快照，`/lineage/target/{id}` 返回实时链路；敏感字段脱敏。

### FR-9 核对报告
数量核对：源行数 = 有效 + 隔离 + 重复 + 失败 + 成功（恒等式校验）。
内容核对：主键集合差异（缺失/多余）、字段级差异（逐字段不一致计数 + 样例）、关联完整性（外键孤儿数）、金额汇总差异（`Decimal` 精度，容差可配置）。
报告 JSON + Markdown 导出。

### FR-10 AI 异常解释
输入脱敏后的异常样本 + 规则定义，输出 `explanation / likely_cause / suggested_fix / risk`。
仅解释，不落规则；建议的修复必须以 `transformation_rules(DRAFT)` 形式由人确认。

### FR-11 行业适配器
制造业（Customer/Material/Product/BOM）、电商（Product/SKU/Order/OrderItem）、营销（Influencer/SocialAccount/Campaign/Collaboration/Performance）。
适配器 = 目标 Schema 定义 + 默认校验规则 + 字段同义词 + 示例数据；**共用同一迁移引擎**。

### FR-12 前端
8 个页面（仪表盘/导入/映射/清洗/质量/迁移/追溯/报告），不依赖 Swagger 完成全流程。

### FR-13 AI 评测
≥100 条人工标注映射样例，覆盖同义/中英混合/缩写/模糊/类型冲突/一对多/多对一/不可判断。
指标：Top-1、Top-3、人工修改率、错误映射率、不确定识别率、失败率、平均时延、平均 token。Ground truth 计算，不采信模型 confidence。

## 6. 非功能需求

| 维度 | 要求 |
|---|---|
| 性能 | 10 万行 CSV 画像 < 60s；1 万行迁移 < 120s（本机 4C8G 基准，报告实测值） |
| 安全 | 见 SECURITY.md；API Key 仅环境变量；审计不含敏感明文 |
| 可用性 | 单实例可启动；AI 不可用时核心流程降级可用 |
| 可维护 | 模块化单体；引擎与行业解耦；规则 JSON 化 |
| 可测试 | pytest 覆盖单元+集成+边界；Playwright 覆盖核心路径 |
| 合规 | 敏感字段可配置脱敏；数据不出租户 |

## 7. 明确不做（v1）

Kubernetes、Kafka、Spark、Airflow、微服务拆分、多 Agent 协作、跨库分布式事务、实时 CDC、可视化拖拽 ETL。

## 8. 成功标准

用 `demo_data/` 中三个真实生成的脏数据文件，通过 Web 界面或 API 完整走完 20 步验收场景，产出：
1. 可核对的数量恒等式与字段级差异报告；
2. 可回滚的迁移批次；
3. 完整追溯链路；
4. 真实执行的测试报告与 AI 评测报告（标明 provider 与是否使用真实模型）。
