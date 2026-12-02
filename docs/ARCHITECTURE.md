# 架构设计 — Enterprise Data Onboarding Workbench

> 本文是可直接用于评审/面试讲解的架构说明：先讲清"为什么这样切"，再给图，最后给关键决策与失败模式。
> 详细设计文档见 `docs/HLD.md`（10 条 ADR）、`docs/DATABASE_DESIGN.md`、`docs/API_DESIGN.md`、`docs/SECURITY.md`。

---

## 1. 一句话定位

把"客户给的一堆脏 Excel/CSV"变成"可核对、可回滚、可追溯的目标库表"，中间所有判断都可解释、所有变更都可审计，**LLM 只做语义建议，不碰数据**。

## 2. 架构约束（第一性原理）

| 约束 | 落地方式 |
|---|---|
| 数据正确性不能依赖概率模型 | 清洗/校验/迁移全部由确定性算子与 SQL 完成；LLM 输出只写入 `ai_tasks` 与 `SUGGESTED` 映射 |
| 原始数据不可变 | 上传即落盘只读（`chmod 0444`）+ SHA-256 + 版本号，解析结果写 `source_rows`，永不改写源文件 |
| 未确认的数据不得进入正式区 | 映射必须 `APPROVED`、规则必须 `APPROVED`、校验不通过的行进隔离区，迁移引擎只读已审批配置 |
| 出了问题必须能退回去 | 批次级回滚：新增行删除、覆盖行按 `pre_image` 快照还原；被接管则 409 拒绝 |
| 每一步都要能解释 | `migration_records.lineage` 记录源文件/行号/规则版本/校验批次；`audit_logs` 记录所有写操作 |
| 不能只支持一个行业 | 行业适配器只产出"模板数据"（字段、自然键、规则、同义词），引擎完全复用 |

## 3. 系统上下文

```mermaid
flowchart LR
    FDE["FDE / 实施工程师"] -->|浏览器| WEB["React SPA<br/>8 个页面"]
    WEB -->|/api/v1| API["FastAPI 应用<br/>模块化单体"]
    API --> PG[("PostgreSQL 16<br/>业务元数据 + 动态目标表")]
    API --> FS[("本地文件存储<br/>只读原始文件")]
    API -.可选.-> LLM["LLM Provider<br/>DeepSeek / 通义千问<br/>OpenAI 兼容协议"]
    FDE -->|CLI| SCRIPTS["scripts/*.py<br/>演示 / 评测 / UI 验收"]
    SCRIPTS --> API
```

## 4. 分层与依赖规则

```mermaid
flowchart TD
    subgraph API["api/ 接口层（无业务计算）"]
        A1["auth / projects / files / mappings"]
        A2["rules / validation / migrations / ai"]
    end
    subgraph SVC["services/ 领域层（不依赖 FastAPI）"]
        S1["ingestion 接入"]
        S2["profiling 画像"]
        S3["mapping 映射建议"]
        S4["transform 清洗算子"]
        S5["validation 质量校验"]
        S6["migration 迁移/回滚"]
        S7["reporting 报告适配视图"]
        S8["reconciliation 12 维核对"]
        S9["migration 批次执行/回滚"]
        S8["audit 审计"]
    end
    subgraph AI["ai/ 语义层（与被迁移数据物理隔离）"]
        AI1["providers"]
        AI2["prompts + 注入防护"]
        AI3["service 编排/降级"]
        AI4["evaluation 评测"]
    end
    subgraph INFRA["core / models / adapters"]
        C1["config / db / security / masking / errors"]
        C2["ORM 18 张表"]
        C3["行业模板：crm / manufacturing / ecommerce / marketing"]
    end

    A1 --> S1 & S3
    A2 --> S4 & S5 & S6 & S7 & AI3
    S6 --> S4 & S5 & S7
    S3 --> AI3
    S1 & S2 & S4 & S5 & S6 & S7 --> C2
    AI1 --> LLM[("外部 LLM")]
    S1 & S4 & S5 & S6 --> C1
    S6 --> C3
```

**硬规则**：`services/*` 不得 `import fastapi`；`api/*` 不得写 SQL 计算逻辑；`ai/*` 不得直接写业务表（只写 `ai_tasks`）。

**核对口径单点**：`services/reconciliation.py` 是 12 个核对维度的唯一计算出口，
`reporting.build_report` 只是它的字段兼容视图（历史 markdown/前端不变），避免「多处各算一遍、改一处漏一处」。
预期目标值由**已审批映射 + 已审批转换规则**经 `transform_row` 重算，与迁移执行同源，
不允许直接拿源数据比目标数据。详见 `docs/RECONCILIATION.md`。

## 5. 主流程数据流（20 步验收对应）

```mermaid
sequenceDiagram
    autonumber
    participant U as FDE
    participant A as API
    participant P as 画像/推理
    participant M as 映射与规则
    participant V as 校验
    participant T as 迁移引擎
    participant R as 核对报告

    U->>A: 创建项目 / 上传文件
    A->>P: 解析（编码探测、表头归一、类型推断）
    P-->>A: source_schemas + source_rows + profile
    A->>M: 生成映射建议（基线 + 可选 LLM）
    M-->>U: SUGGESTED / NEEDS_REVIEW（含置信度与依据）
    U->>M: 人工审批映射 + 规则
    M-->>T: 只暴露 APPROVED 配置
    A->>V: 执行质量校验（8 类规则）
    V-->>U: 通过/隔离 + 异常明细（PII 掩码）
    U->>T: 执行迁移（可注入故障、可 dry-run）
    T->>T: 分片 + SAVEPOINT + UPSERT + 快照
    T-->>R: 批次结果
    R-->>U: 数量恒等式/主键/字段/关联/金额
    U->>T: 回滚（删除新增 + 还原覆盖）
    U->>T: 重迁 + 幂等复跑
```

## 6. 迁移引擎（核心 500 行）

```mermaid
flowchart TD
    S["create_batch"] --> C1{"映射全部审批?"}
    C1 -- 否 --> E1["422 MAPPING_INCOMPLETE"]
    C1 -- 是 --> C2{"校验已完成?"}
    C2 -- 否 --> E2["422 MIGRATION_NOT_READY"]
    C2 -- 是 --> C3{"规则全部审批?"}
    C3 -- 否 --> E3["422 待审批规则"]
    C3 -- 是 --> C4{"idempotency_key 已存在?"}
    C4 -- 是 --> R0["返回原批次（幂等）"]
    C4 -- 否 --> RUN["execute_batch"]
    RUN --> LOOP["按 row_number 分片（chunk_size）"]
    LOOP --> SKIP{"已隔离 / 本批已成功?"}
    SKIP -- 是 --> LOOP
    SKIP -- 否 --> TR["transform_row（APPROVED 规则链）"]
    TR --> FAULT{"注入故障行?"}
    FAULT -- 是 --> FAIL["记 FAILED + 记录行号"]
    FAULT -- 否 --> PRE["查 pre_image 快照"]
    PRE --> UPS["INSERT ... ON CONFLICT DO UPDATE<br/>RETURNING id, (xmax = 0) AS inserted"]
    UPS --> CP["更新 checkpoint + 明细 + 计数"]
    FAIL --> CP
    CP --> LOOP
    LOOP --> DONE["COMPLETED / PARTIAL_SUCCESS / FAILED"]
    DONE --> REP["build_report（恒等式 + 主键 + 字段 + 金额 + 外键）"]
```

**幂等的三层保证**

1. `migration_batches.idempotency_key` 唯一 → 同一请求键只生成一个批次；
2. 目标表自然键唯一索引 + `ON CONFLICT DO UPDATE` → 重复写入是更新而非新增；
3. `migration_records(batch_id, source_record_id)` 唯一 → 重试复用明细，`attempt` 递增。

**回滚的判定表**

| 目标行状态 | 判定依据 | 动作 |
|---|---|---|
| 本批新增 | `_migration_id = batch` 且 `_row_version = 1` | `DELETE` |
| 本批覆盖 | `_migration_id = batch` 且 `_row_version > 1` 且有 `pre_image` | `UPDATE` 还原快照 |
| 被其他批次接管 | `_migration_id != batch` 或存在更晚批次的同键明细 | `409 ROLLBACK_CONFLICT` |
| 无快照（历史数据） | `_row_version > 1` 但 `pre_image` 为空 | `409`，要求人工处理 |

## 7. AI 语义层（与被迁移数据隔离）

```mermaid
flowchart LR
    IN["源字段名 + 类型 + 样例（脱敏、截断 64 字符、控制字符清除）"] --> SAN["sanitize + <untrusted_samples> 包裹"]
    SAN --> PROMPT["System Prompt<br/>只输出 JSON、禁止解释性文字、Unmappable 优先"]
    PROMPT --> LLM["LLM（可配置 base_url/model）"]
    LLM --> PARSE["extract_json（容忍 ```json 围栏/前后缀）"]
    PARSE --> SCHEMA{"JSON Schema 校验"}
    SCHEMA -- 失败 --> FALL["失败计数 + 熔断 + 回退基线"]
    SCHEMA -- 成功 --> NORM["置信度阈值 0.75 → SUGGESTED / NEEDS_REVIEW"]
    FALL --> BASE["确定性基线：名称归一 + 同义词 + 类型兼容 + 编辑距离"]
    NORM --> OUT[("field_mappings（仅建议）")]
    BASE --> OUT
    OUT --> HUMAN["人工审批 → APPROVED"]
```

**为什么 LLM 不能直接改数据**：模型输出是概率性的，且输入来自不可信文件；一旦允许生成 SQL/Python 并执行，等价于把数据库权限交给外部文本。本系统的边界是：LLM 只能产出"候选映射 + 置信度 + 依据"，由确定性引擎在人工审批后执行。

## 8. 数据模型（核心实体）

```mermaid
erDiagram
    TENANTS ||--o{ USERS : has
    TENANTS ||--o{ MIGRATION_PROJECTS : owns
    MIGRATION_PROJECTS ||--o{ SOURCE_FILES : contains
    SOURCE_FILES ||--o{ SOURCE_SCHEMAS : parsed_into
    SOURCE_SCHEMAS ||--o{ SOURCE_ROWS : holds
    MIGRATION_PROJECTS ||--o{ TARGET_SCHEMAS : defines
    SOURCE_SCHEMAS ||--o{ FIELD_MAPPINGS : mapped_by
    TARGET_SCHEMAS ||--o{ FIELD_MAPPINGS : receives
    TARGET_SCHEMAS ||--o{ TRANSFORMATION_RULES : cleans
    TARGET_SCHEMAS ||--o{ VALIDATION_RULES : validates
    MIGRATION_PROJECTS ||--o{ VALIDATION_RUNS : runs
    VALIDATION_RUNS ||--o{ VALIDATION_RESULTS : produces
    MIGRATION_PROJECTS ||--o{ MIGRATION_BATCHES : migrates
    MIGRATION_BATCHES ||--o{ MIGRATION_RECORDS : details
    MIGRATION_RECORDS }o--|| SOURCE_ROWS : traces
    MIGRATION_PROJECTS ||--o{ AUDIT_LOGS : audits
    TENANTS ||--o{ AI_TASKS : calls
    TENANTS ||--o{ EVAL_RUNS : evaluates
```

动态目标表（不在 ORM 里，按模板建）：

```sql
CREATE TABLE tgt_crm_customer (
  id BIGSERIAL PRIMARY KEY,
  customer_code VARCHAR(40) NOT NULL,
  customer_name VARCHAR(120) NOT NULL,
  credit_limit NUMERIC(18,2),
  _source_record_id UUID NOT NULL,   -- 溯源：源行 record_id
  _migration_id    UUID NOT NULL,    -- 归属批次（回滚依据）
  _row_version     INTEGER NOT NULL DEFAULT 1,
  _created_at TIMESTAMPTZ DEFAULT now(),
  _updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE UNIQUE INDEX ux_tgt_crm_customer_nk ON tgt_crm_customer (customer_code);
```

## 9. 部署形态

```mermaid
flowchart LR
    B["浏览器"] -->|:8080| N["nginx<br/>静态资源 + /api 反代"]
    N -->|/api| API["api 容器<br/>alembic upgrade head → uvicorn x2"]
    API --> DB[("postgres:16<br/>volume pgdata")]
    API --> VOL[("volume filedata<br/>原始文件只读")]
```

- 单机 `docker compose up -d` 即可跑通；`SEED_DEMO_DATA=true` 会在首次启动时写入演示账号与行业模板。
- 无状态 API（除文件卷外），可横向扩容；文件存储是唯一有状态依赖，落对象存储即可分布式部署。
- 生产加固：`AUTH_SECRET` 强制非默认值、`ALLOW_FAULT_INJECTION=false`、`APP_ENV=prod`。

## 10. 关键权衡（面试可讲）

| 决策 | 选择 | 放弃的方案 | 原因 |
|---|---|---|---|
| 架构形态 | 模块化单体 | 微服务 + K8s | 单租户日均 10 万行量级，拆分会把事务一致性、追溯链路变成分布式问题 |
| 目标表 | 每实体一张真实物理表 | 全 EAV / 全 JSONB | 下游系统要直接读，必须给标准列与唯一键 |
| 清洗执行 | 15 类算子 DSL + AST 白名单 | 允许用户写 Python | 沙箱可控、可版本化、可回放；写 Python 等于开放执行权限 |
| 回滚 | 删除 + 快照还原 | 只删除 / 只标记 | 只删会丢历史批次数据，只标记会让目标库脏 |
| AI 接入 | 建议 + 人工审批 | 端到端自动映射 | 错误映射的代价远高于人工确认成本 |
| 幂等 | 唯一键 + UPSERT 三层 | 应用层去重 | 应用层锁在并发/重试下不可靠 |
| 前端 | AntD + TanStack Query | 自研组件 | FDE 场景重表格与表单，AntD 交付最快 |

## 11. 失败模式与应对

| 失败模式 | 表现 | 应对 |
|---|---|---|
| 源文件编码错乱 | 中文变乱码 | `charset-normalizer` 探测 + BOM 处理 + 显式编码回退 |
| 表头重复/空列 | 列名冲突 | 归一化 + 去重后缀 + 跳过全空行 |
| 类型混杂 | 金额列出现 `¥1,000.00` / `USD 2,000.00` | `currency_parse` + `number_parse` + 逐值失败隔离 |
| 分片中途失败 | 部分写入 | `SAVEPOINT` 逐行隔离 + `checkpoint` 断点续跑 |
| 并发重复提交 | 目标表重复行 | 幂等键 + 唯一索引 + `ON CONFLICT` |
| 回滚误删他人数据 | 数据丢失 | 接管检测 + 快照还原 + 409 |
| LLM 超时/返回非 JSON | 流程中断 | 重试 + 熔断 + 回退确定性基线（不阻塞主流程） |
| Prompt 注入 | 模型被样例文本劫持 | `<untrusted_samples>` 隔离 + 注入模式识别 + 输出 Schema 校验 |

## 12. 可观测性

- 结构化日志 + `SecretFilter` 屏蔽 `AUTH_SECRET`/`AI_API_KEY`；
- 每个请求可带 `X-Request-Id`，审计日志落 `request_id` 与 `ip`；
- `/healthz` 返回 DB 连通性与 AI 模式；
- 批次明细含 `duration_ms`，报告含生成时间，便于定位慢分片。
