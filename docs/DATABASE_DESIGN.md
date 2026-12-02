# 数据库设计

数据库：PostgreSQL 16。所有表使用 `UUID` 主键（`gen_random_uuid()`），`created_at/updated_at` 为 `TIMESTAMPTZ`。
多租户：所有业务表带 `tenant_id`（FK → tenants），v1 默认单租户，索引均以 `tenant_id` 前置。

## 1. ER 概览

```
tenants 1─n users
tenants 1─n migration_projects
migration_projects 1─n source_files 1─n source_schemas 1─n source_rows
migration_projects 1─n target_schemas 1─n field_mappings
target_schemas 1─n transformation_rules
target_schemas 1─n validation_rules
migration_projects 1─n migration_batches 1─n migration_records
migration_projects 1─n validation_results
migration_projects 1─n ai_tasks
tenants 1─n audit_logs
industry_templates (全局字典，无 tenant)
```

## 2. 表清单

| # | 表 | 用途 |
|---|---|---|
| 1 | `tenants` | 租户 |
| 2 | `users` | 用户与角色 |
| 3 | `migration_projects` | 迁移项目 |
| 4 | `source_files` | 原始文件存档与版本 |
| 5 | `source_schemas` | 源 Schema（按文件+Sheet+版本） |
| 6 | `source_rows` | 源行集（JSONB，含原始行号与 record_id） |
| 7 | `target_schemas` | 目标 Schema（含物理表名与键定义） |
| 8 | `field_mappings` | 字段映射及审批状态、版本 |
| 9 | `transformation_rules` | 清洗规则（JSON 配置，版本） |
| 10 | `validation_rules` | 质量规则（版本） |
| 11 | `validation_results` | 逐行校验结果与隔离标记 |
| 12 | `migration_batches` | 迁移批次/状态机/checkpoint/报告 |
| 13 | `migration_records` | 行级迁移记录与 lineage 快照 |
| 14 | `audit_logs` | 操作审计（脱敏） |
| 15 | `ai_tasks` | AI 调用记录（provider/model/prompt 版本/用量） |
| 19 | `reconciliation_runs` | 一次数据核对：12 维度结果、结论、耗时 |
| 20 | `reconciliation_differences` | 逐条差异：维度/类型/源引用/目标引用/预期/实际 |
| 16 | `industry_templates` | 行业模板字典 |
| 17 | `schema_templates` | 可复用映射方案（按项目保存/套用） |
| 18 | `eval_runs` | AI 评测运行记录（指标 JSON） |

## 3. 关键表结构

### source_files
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| tenant_id / project_id | uuid FK | |
| original_filename | text | 原始名（已清洗路径穿越） |
| stored_path | text | 归档相对路径（只读） |
| content_sha256 | char(64) | 唯一 `(project_id, content_sha256, version)` |
| size_bytes | bigint | |
| mime_type / extension | text | |
| encoding | text | utf-8 / gbk / ... |
| encoding_confidence | numeric(5,4) | |
| sheet_names | jsonb | `["Sheet1", ...]` |
| version | int | 同名文件递增 |
| status | text | `STORED / PARSED / FAILED` |
| uploaded_by | uuid FK users | |
| meta | jsonb | 解析告警等 |

索引：`(project_id, content_sha256)`, `(project_id, original_filename, version desc)`

### source_schemas
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| source_file_id / project_id / tenant_id | uuid | |
| sheet_name | text | |
| version | int | 同文件同 Sheet 递增 |
| fields | jsonb | `[{name,index,inferred_type,nullable,samples,type_confidence,type_evidence}]` |
| row_count / column_count | int | |
| is_active | bool | 仅一个 active 版本 |
| profile | jsonb | 最近一次画像快照（可空） |

唯一：`(source_file_id, sheet_name, version)`；部分唯一索引 active。

### source_rows
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | 行记录 ID |
| source_file_id / source_schema_id / project_id / tenant_id | uuid | |
| record_id | uuid | 业务源记录 ID（= id，稳定） |
| sheet_name | text | |
| row_number | int | 原始 Excel/CSV 物理行号（1-based，含表头） |
| data | jsonb | `{列名: 原始字符串}` |
| row_hash | char(64) | 行内容 hash，用于重复检测 |
| is_empty | bool | 全空行 |

唯一：`(source_schema_id, row_number)`；索引 `(project_id, row_hash)`

### target_schemas
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| project_id / tenant_id | uuid | |
| industry / entity | text | `crm/customer`, `manufacturing/material` … |
| name / version | text / int | |
| physical_table | text | `tgt_crm_customer`（白名单校验） |
| fields | jsonb | `[{name,type,required,max_length,precision,scale,description,pii,enum}]` |
| natural_key | jsonb | `["customer_code"]` |
| is_active | bool | |

### field_mappings
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| project_id / source_schema_id / target_schema_id | uuid | |
| source_field | text (nullable for constant) | |
| target_field | text | |
| status | text | PENDING/SUGGESTED/APPROVED/REJECTED/NEEDS_REVIEW |
| method | text | AI / NAME_MATCH / MANUAL / TEMPLATE |
| confidence | numeric(4,3) | 模型估计值 |
| business_meaning / reason | text | |
| ai_task_id | uuid FK ai_tasks | 可空 |
| mapping_group | text | 多对一/一对多分组 |
| transform_hint | jsonb | 建议规则（未审批） |
| version | int | |
| reviewed_by / reviewed_at / review_note | uuid / timestamptz / text | |

唯一：`(source_schema_id, target_schema_id, target_field, version)`；部分唯一 active per target_field。

### transformation_rules
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| project_id / target_schema_id | uuid | |
| target_field | text | |
| name | text | |
| rule_type | text | trim/date_parse/currency_parse/enum_map/expression/... |
| config | jsonb | 算子参数（enum_map 映射表、date formats 等） |
| priority | int | 升序执行 |
| version | int | |
| status | text | DRAFT/APPROVED/REJECTED |
| sample_input / sample_output | jsonb | 规则自测样例 |
| created_by / approved_by / approved_at | | |

### validation_rules
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| project_id / target_schema_id | uuid | |
| code | text | `REQ-CUSTOMER-CODE` |
| name | text | |
| rule_type | text | required/unique/regex/range/enum/cross_field/foreign_key/expression |
| target_fields | jsonb | `["customer_code"]` |
| config | jsonb | `{pattern,min,max,left,right,op,ref_table,ref_column,expression}` |
| severity | text | ERROR/WARNING/INFO |
| version / status / is_active | | |
| message_template | text | |

### validation_results
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| project_id / batch_id (nullable) / source_row_id / rule_id | uuid | |
| rule_version | int | 执行时规则版本 |
| severity | text | |
| status | text | PASS/FAIL/WAIVED |
| is_quarantined | bool | ERROR 且未豁免 |
| message | text | |
| details | jsonb | `{field, value_masked, expected}` |
| executed_at | timestamptz | |
| waived_by / waived_reason | uuid / text | |

索引：`(project_id, is_quarantined)`, `(source_row_id)`；唯一 `(run_id? )` 采用 `run_id uuid` 分组一次校验运行。

### migration_batches
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK (= migration_id) | |
| project_id / target_schema_id / tenant_id | uuid | |
| batch_no | int | 项目内递增，唯一 |
| status | text | 状态机：VALIDATING/READY/RUNNING/COMPLETED/PARTIAL_SUCCESS/FAILED/ROLLING_BACK/ROLLED_BACK |
| idempotency_key | text | 唯一 `(project_id, idempotency_key)` |
| total_records / succeeded / updated / failed / skipped / quarantined | int | |
| chunk_size | int | |
| checkpoint | jsonb | `{chunk_index,last_row_number}`；批次未全部成功时断点回退到最早失败行之前 |
| retry_count | int | |
| injected_fault_at | int | 演示用故障注入行号（审计可见） |
| started_at / finished_at | timestamptz | |
| report | jsonb | 核对报告快照 |
| error_summary | jsonb | |
| created_by | uuid | |

并发控制索引（关键）：

```sql
CREATE UNIQUE INDEX uq_batch_active_target ON migration_batches (target_schema_id)
  WHERE status IN ('VALIDATING', 'READY', 'RUNNING');
```

同一目标表同一时刻只允许一个活跃批次。谓词包含 `VALIDATING`：批次插入时就是该状态，
若只覆盖 `READY/RUNNING`，两个并发创建会各自插入 `VALIDATING` 行、直到转 `READY` 才冲突，
窗口内数据库里已经出现两条批次。

### migration_records
| 列 | 类型 | 说明 |
|---|---|---|
| id | uuid PK | |
| batch_id / project_id / source_row_id | uuid | |
| source_record_id | uuid | |
| target_record_id | text | 目标表主键/自然键 |
| target_table | text | |
| status | text | SUCCESS/UPDATED/FAILED/SKIPPED_DUPLICATE/ROLLED_BACK |
| attempt | int | |
| error | text | |
| lineage | jsonb | 快照：文件/Sheet/行/映射版本/规则版本/校验摘要 |
| pre_image | jsonb | 覆盖写入前的目标行原值（回滚还原用）；新增行为 NULL |
| duration_ms | int | |
| migrated_at | timestamptz | |

唯一：`(batch_id, source_record_id)`（保证同一批次同一源行只有一条明细，重试原地更新 `attempt`）；
索引 `(project_id, target_record_id)`（回滚时按目标键判定接管）、`(batch_id, status)`。

`pre_image` 由迁移引擎在 UPSERT 前按自然键一次性查询得到（`_load_pre_images`），
回滚时按字段类型 `coerce_value` 还原，因此"覆盖已有行"的批次也能安全退货。

迁移版本：`c87f3693c18c`（初始 18 表）→ `67b119dcc22d`（新增 `pre_image`）
→ `2bbdeaada0ef`（活跃批次部分唯一索引）→ `f0d2d2fd4401`（状态机允许 `ROLLING_BACK`）
→ `9c1a4f7b2e83`（活跃索引纳入 `VALIDATING`）→ `b4d7c1e9a502`（核对运行与差异明细两张表）。

### audit_logs
`id, tenant_id, project_id, actor_id, actor_email, action, entity_type, entity_id, detail jsonb, ip, user_agent, created_at`
索引 `(project_id, created_at desc)`, `(entity_type, entity_id)`。detail 已脱敏。

### ai_tasks
`id, tenant_id, project_id, task_type, provider, model, prompt_version, request jsonb (masked), response_raw text, parsed jsonb, status, error, latency_ms, prompt_tokens, completion_tokens, injection_suspected bool, created_at`

### 目标业务表（动态）
```sql
CREATE TABLE tgt_crm_customer (
  id BIGSERIAL PRIMARY KEY,
  customer_code TEXT NOT NULL,
  customer_name TEXT,
  customer_tier TEXT,
  phone TEXT,
  email TEXT,
  credit_limit NUMERIC(20,4),
  _source_record_id UUID NOT NULL,
  _migration_id UUID NOT NULL,
  _row_version INT NOT NULL DEFAULT 1,
  _loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  _updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_tgt_crm_customer_nk ON tgt_crm_customer (customer_code);
CREATE INDEX ix_tgt_crm_customer_mig ON tgt_crm_customer (_migration_id);
```
`_row_version` 在 `ON CONFLICT DO UPDATE` 时 +1，用于回滚冲突检测。

## 4. 约束与索引原则

1. 所有 FK `ON DELETE RESTRICT`（禁止误删父记录导致孤儿）。
2. 状态字段用 `text + CHECK`（可读性优先，v1 不建 enum type，便于迁移演进）。
3. 唯一索引承载幂等语义；其余为查询索引（`project_id` 前置）。
4. 金额列 `NUMERIC(20,4)`；比率 `NUMERIC(6,4)`。
5. 大 JSONB 列（`source_rows.data`）不建 GIN，避免写放大；仅 `row_hash` B-tree。

## 5. 版本与迁移

Alembic 单一 head；`0001_initial.py` 建全部元数据表 + 默认租户 + 演示用户 + 行业模板种子。
动态目标表由迁移引擎在批次 `VALIDATING` 阶段 `CREATE TABLE IF NOT EXISTS` 创建（不在 Alembic 中，因 Schema 由用户配置驱动）；表结构变更走新 `target_schemas.version` + 新增列 DDL。
