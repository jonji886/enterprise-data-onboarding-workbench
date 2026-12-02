# API 设计

- Base：`/api/v1`
- 认证：`Authorization: Bearer <token>`（`POST /auth/login` 获取；HMAC-SHA256 签名，默认 12h 过期）
- 内容：`application/json`（上传为 `multipart/form-data`）
- 错误统一：
```json
{"error": {"code": "VALIDATION_FAILED", "message": "映射未完成", "details": {"unmapped_required": ["customer_code"]}}}
```
- 分页：`?page=1&page_size=20`，响应 `{"items": [], "total": 0, "page": 1, "page_size": 20}`
- 幂等：迁移创建支持 `Idempotency-Key` 头，等价于 body.idempotency_key
- 所有写操作记录审计；响应头 `X-Request-Id`

## 1. Auth

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/auth/login` | `{email,password}` → `{access_token, token_type, expires_at, user}` |
| GET | `/auth/me` | 当前用户与角色 |
| POST | `/auth/logout` | 客户端丢弃 token，服务端写审计 |

角色：`ADMIN`（全部）、`ENGINEER`（项目读写+迁移）、`VIEWER`（只读）。

## 2. Dashboard

`GET /dashboard/summary`
```json
{
  "projects": 3, "batches_total": 12, "records_migrated": 8421,
  "quarantined_records": 137, "success_rate": 0.981,
  "recent_batches": [{"id":"...","project_name":"CRM 客户迁移","status":"COMPLETED","succeeded":950,"failed":0,"finished_at":"..."}],
  "status_distribution": {"COMPLETED": 8, "PARTIAL_SUCCESS": 2, "FAILED": 1, "ROLLED_BACK": 1}
}
```

## 3. Projects

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/projects` | 列表，含统计 |
| POST | `/projects` | `{name, description, industry, source_system, target_system}` |
| GET | `/projects/{id}` | 详情 |
| PATCH | `/projects/{id}` | 更新 |
| DELETE | `/projects/{id}` | 软删除（v1 仅 ADMIN） |

## 4. 行业模板与目标 Schema

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/industry-templates` | 三个行业模板及实体列表 |
| POST | `/projects/{id}/target-schemas` | `{template_code, entity}` 或自定义 fields |
| GET | `/projects/{id}/target-schemas` | 列表 |
| GET | `/target-schemas/{id}` | 详情（含字段、自然键、物理表） |

## 5. 文件接入

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/projects/{id}/files` | multipart `file`；返回 file + sheets + version + duplicate 标记 |
| GET | `/projects/{id}/files` | 文件列表 |
| GET | `/files/{file_id}` | 文件详情（hash、编码、大小、版本） |
| POST | `/files/{file_id}/ingest` | `{sheets:["Sheet1"], header_row:1}` → 解析入库，返回 source_schemas |
| GET | `/files/{file_id}/preview?sheet=&limit=20` | 原始预览（不入库） |
| GET | `/source-schemas/{sid}/rows?page=&page_size=` | 行集分页 |
| GET | `/source-schemas/{sid}/profile` | 确定性数据画像 |
| GET | `/source-schemas/{sid}` | 字段列表与类型证据 |

限制：单文件 ≤ `MAX_UPLOAD_MB`（默认 50）；扩展名白名单 `xlsx/xlsm/csv/json`；魔数校验；文件名 `secure_filename`。

**画像响应示例**
```json
{
  "source_schema_id": "...", "total_rows": 1000, "column_count": 6,
  "columns": [{
    "name": "customer_phone", "inferred_type": "phone",
    "null_count": 120, "null_ratio": 0.12, "unique_count": 870,
    "duplicate_count": 10, "top_values": [{"value":"138****5678","count":12}],
    "length": {"min": 8, "p50": 11, "p95": 11, "max": 16},
    "format_anomalies": {"count": 43, "samples": ["+86 138-0000-0000"]},
    "samples": ["138****5678"], "type_confidence": 0.97
  }]
}
```

## 6. Schema 映射

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/projects/{id}/mappings?target_schema_id=` | 映射列表 |
| POST | `/mappings/suggest` | `{source_schema_id,target_schema_id,use_ai:true}`；生成/刷新建议，返回映射与 AI 状态 |
| PATCH | `/mappings/{id}` | `{target_field?, status?, review_note?}` 人工调整 |
| POST | `/mappings/decisions` | `{ids:[...], status:"APPROVED"\|"REJECTED"\|"NEEDS_REVIEW", note}` 批量审批 |
| GET | `/mappings/coverage?source_schema_id=&target_schema_id=` | 必填覆盖、未映射、冲突统计 |
| POST | `/projects/{id}/mapping-templates` | 保存当前映射方案（命名+版本） |
| POST | `/projects/{id}/mapping-templates/{tid}/apply` | 套用到另一源 Schema |

**AI 建议请求/响应**
```json
POST /mappings/suggest
{"source_schema_id":"...","target_schema_id":"...","use_ai":true,"business_context":"客户主数据迁移到新 CRM"}

200
{"ai_status":"OK","provider":"heuristic","mappings":[
 {"id":"...","source_field":"cust_type","target_field":"customer_tier","status":"SUGGESTED",
  "method":"AI","confidence":0.93,"business_meaning":"客户等级",
  "reason":"字段名称与样例 KA/NORMAL/VIP 符合客户分级特征","requires_confirmation":true}]}
```
`ai_status ∈ OK | DISABLED | FAILED | PARTIAL`，失败时 `mappings` 仍返回规则基线结果（`method=NAME_MATCH`）。

## 7. 清洗规则

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/target-schemas/{id}/transform-rules` | 规则链（按 target_field 分组、priority 排序） |
| POST | `/target-schemas/{id}/transform-rules` | 新建（DRAFT） |
| PATCH | `/transform-rules/{rid}` | 修改（自动 version+1，回到 DRAFT） |
| POST | `/transform-rules/{rid}/approve` | 审批通过（APPROVED） |
| POST | `/transform-rules/{rid}/test` | `{values:[...]}` 单规则测试，返回 before/after/error |
| POST | `/target-schemas/{id}/transform-preview` | 对前 N 行执行整链预览（不落库） |
| POST | `/target-schemas/{id}/transform-rules/suggest` | AI 生成候选规则（全部 DRAFT，必须审批） |

## 8. 质量校验

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/target-schemas/{id}/validation-rules` | 规则列表 / 新建 |
| PATCH/DELETE | `/validation-rules/{rid}` | 修改（version+1）/ 停用 |
| POST | `/projects/{id}/validation-runs` | `{target_schema_id}` 执行校验，返回 run 统计 |
| GET | `/projects/{id}/validation-results?run_id=&severity=&status=&page=` | 结果 |
| GET | `/projects/{id}/quarantine` | 隔离区（未豁免 ERROR） |
| POST | `/validation-results/{id}/waive` | `{reason}` 人工豁免（写审计） |
| POST | `/projects/{id}/validation-runs/{run_id}/recheck` | 修复后重跑 |

响应统计：
```json
{"run_id":"...","rows":1000,"passed":957,"failed":43,"quarantined":37,
 "by_severity":{"ERROR":37,"WARNING":6,"INFO":0},"duration_ms":1840}
```

## 9. 迁移

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/projects/{id}/migrations` | `{target_schema_id, chunk_size?, idempotency_key?, dry_run?, inject_fault_at?}` |
| GET | `/projects/{id}/migrations` | 批次列表 |
| GET | `/migrations/{mid}` | 状态、计数、checkpoint、error_summary |
| POST | `/migrations/{mid}/retry` | 从 checkpoint 重试（attempt++） |
| POST | `/migrations/{mid}/rollback` | `{confirm:true}`；新增行删除、覆盖行按快照还原；冲突返回 409 |
| GET | `/migrations/{mid}/records?status=` | 行级记录（含 lineage 摘要） |
| GET | `/migrations/{mid}/report` | 核对报告 JSON（按当前库内状态重算并回写；已回滚批次返回快照） |
| GET | `/migrations/{mid}/report.md` | Markdown 下载 |

**前置校验失败（422）**
```json
{"error":{"code":"MIGRATION_NOT_READY","message":"存在未审批映射或未处理 ERROR",
 "details":{"pending_mappings":2,"unresolved_errors":37}}}
```

**回滚冲突（409）**
```json
{"error":{"code":"ROLLBACK_CONFLICT","message":"3 行已被后续批次修改，拒绝回滚",
 "details":{"conflicts":[{"target_record_id":"C0001","later_batches":1,"row_version":2},
                          {"target_record_id":"C0002","reason":"ROW_TAKEN_OVER","row_version":0}]}}
```

**回滚成功（200）**：`deleted` 为新增行删除数，`restored` 为覆盖行按 `pre_image` 还原数。
```json
{"deleted":33,"restored":0,"conflicts":[],"message":"回滚完成：删除新增 33 行，还原更新 0 行"}
```

**幂等复跑**：同一 `idempotency_key` 直接返回原批次（201），不重复执行；不同键但数据已迁移时 `succeeded=0`、`skipped=N`，目标表行数不变。

## 10. 追溯与审计

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/lineage/target/{target_record_id}?table=` | 完整链路 |
| GET | `/lineage/source/{source_row_id}` | 反查目标记录与批次 |
| GET | `/projects/{id}/audit-logs?action=&page=` | 审计（已脱敏） |

## 11. 报告

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/projects/{id}/reports` | 批次报告列表 |
| GET | `/projects/{id}/reports/summary` | 项目级汇总（多批次） |
| GET | `/migrations/{mid}/report/export?format=json\|md` | 导出 |

## 12. AI

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/ai/config` | 当前 provider/model/可用性（不含 key） |
| POST | `/ai/field-mapping` | 单字段语义理解（调试入口） |
| POST | `/ai/explain-anomaly` | `{validation_result_id}` → 解释/原因/建议/风险 |
| GET | `/projects/{id}/ai-tasks` | 调用记录（脱敏请求、用量、延迟） |
| POST | `/ai/eval/runs` | 触发评测 `{provider?, limit?}` → 指标 |
| GET | `/ai/eval/runs` | 历史评测 |

## 13. 健康检查

`GET /healthz` → `{"status":"ok","db":"ok","version":"..."}`（不鉴权，用于 compose healthcheck）

## 14. 错误码

| code | HTTP | 含义 |
|---|---|---|
| UNAUTHORIZED | 401 | 未登录/过期 |
| FORBIDDEN | 403 | 角色不足 |
| NOT_FOUND | 404 | 资源不存在或跨租户 |
| VALIDATION_FAILED | 422 | 入参校验失败 |
| UNSUPPORTED_FILE_TYPE | 415 | 类型不允许 |
| FILE_TOO_LARGE | 413 | 超过上限 |
| DUPLICATE_FILE | 409 | 同 hash（返回已有文件） |
| MIGRATION_NOT_READY | 422 | 前置条件不满足 |
| MAPPING_CONFLICT | 409 | 同一目标字段存在多条待审批映射，需人工决策 |
| ROLLBACK_CONFLICT | 409 | 回滚冲突（行被接管/无快照/行数不一致） |
| MIGRATION_NOT_READY | 422 | 批次状态不允许该操作（执行/回滚/核对） |

## 数据核对

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/migrations/{batch_id}/reconciliation` | 运行 12 维度核对并落库，返回 checks + differences |
| GET | `/migrations/{batch_id}/reconciliation` | 最近一次核对；未核对返回 200 + `status=NOT_RUN`（不是错误） |
| GET | `/reconciliation/runs/{run_id}` | 指定运行结果 |
| GET | `/reconciliation/runs/{run_id}/differences` | 差异分页，支持 dimension / difference_type / severity |
| GET | `/reconciliation/runs/{run_id}/export.csv` | 差异导出（CSV 公式注入防护） |
| PROJECT_ARCHIVED | 409 | 项目已归档，禁止继续变更数据 |
| AI_UNAVAILABLE | 503 | AI 不可用（前端降级提示） |
| RULE_SANDBOX_VIOLATION | 422 | 表达式越权 |
