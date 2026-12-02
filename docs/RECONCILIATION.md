# 数据核对与差异分析

> 迁移「看起来成功了」不等于数据对上了。核对模块把「对没对上」拆成 12 个可计算、可举证、可定位的维度：
> 每一项给预期值、实际值、差异、错误数与样本，差异落库后可筛选、可导出、可跳回源行与目标行。

## 1. 为什么独立成模块

之前核对报告是 `reporting.build_report` 里的一段 json，塞在批次报告里。问题：

- **口径会漂**：评测、报告、前端各自算一遍，改一处漏一处。
- **不可追**：差异只在 json 里，没有独立记录，无法筛「哪些行金额对不上」。
- **不可跳转**：看到差异回不到源文件那一行。

现在：`app/services/reconciliation.py` 是唯一计算出口，`reporting.build_report` 退化为它的兼容视图（字段重命名，口径不变），前端「数据核对」页直接消费 12 维度结果。

## 2. Expected 怎么来的（关键）

```text
源行数据
  → 已审批字段映射（FieldMapping.status = APPROVED）
  → 已审批转换规则链（TransformationRule.status = APPROVED，按 priority 依次 apply）
  → transform_row（与迁移执行完全同一个函数）
  → 预期目标值
```

**不是**拿源数据直接比目标数据：那样会把「单位换算、枚举映射、编码补零、日期解析」的误差当成通过。核对与迁移共用同一个 `transform_row`，所以「预期」就是「按当前已审批配置应当写入的值」。

只核对**本批次写过**的行（`migration_records.status ∈ SUCCESS/UPDATED`），跳过行单独计数（`skipped_not_written`），不会被误判成缺失。

## 3. 12 个核对维度

| # | name | 维度 | expected | actual | 判定 | 关联差异类型 |
|---|---|---|---|---|---|---|
| 1 | `row_count` | 目标行数 | 本批预期自然键数 | 目标表 `_migration_id=本批` 的自然键数 | 相等 | MISSING_IN_TARGET / EXTRA_IN_TARGET |
| 2 | `identity_accounting` | 计数恒等式 | 源行总数 | 成功+更新+失败+跳过+隔离 | 相等 | COUNT_MISMATCH |
| 3 | `primary_key_completeness` | 自然键完整性 | 预期行数 | 自然键各段非空的行数 | 相等 | NULL_VIOLATION |
| 4 | `unexpected_rows` | 非预期目标行 | 0 | 目标里归属本批但无预期数据的行数 | 等于 0 | EXTRA_IN_TARGET |
| 5 | `duplicate_natural_key` | 自然键唯一性 | 0 | 源侧折叠组数 + 目标侧重复组数 | 等于 0 | DUPLICATE_KEY |
| 6 | `required_field_null` | 必填字段空值 | 0 | 必填字段为空/空串的单元格数 | 等于 0 | NULL_VIOLATION |
| 7 | `type_conformance` | 字段类型一致性 | 行数×字段数 | 类型符合声明类型的单元格数 | 相等 | TYPE_MISMATCH |
| 8 | `field_value` | 字段值一致性 | 行数×字段数 | 与重算结果一致的单元格数 | 相等 | VALUE_MISMATCH |
| 9 | `transform_rule_compliance` | 转换规则符合性 | 生效规则数 | 输出形状符合规则的规则数 | 相等 | VALUE_MISMATCH |
| 10 | `amount_reconciliation` | 金额汇总 | 预期合计（Decimal） | 目标合计（Decimal） | 差额为 0 | COUNT_MISMATCH / TYPE_MISMATCH |
| 11 | `relationship_integrity` | 引用完整性 | 0 | 引用不存在的孤儿行数 | 等于 0 | ORPHAN_REFERENCE |
| 12 | `lineage_traceability` | 溯源可追溯性 | 行数 | 能追溯到 源文件+行号 的行数 | 相等 | NULL_VIOLATION / MISSING_IN_TARGET |

每项统一结构：`{name, label, status, expected, actual, difference, error_count, details, checked_at}`；`status ∈ PASS / FAIL / SKIP`（SKIP 仅用于「本 Schema 没有该维度可查对象」，例如无外键规则、无金额字段，不算通过也不算失败）。

## 4. 差异记录

### 字段（9 项核心 + 归属/时间）

| 字段 | 说明 |
|---|---|
| `dimension` | 属于哪个核对维度 |
| `difference_type` | 8 种类型之一 |
| `severity` | ERROR / WARN（如源侧自然键折叠记 WARN） |
| `source_ref` | `{source_file, sheet_name, row_number, lineage_row, source_record_id}`，用于跳回源行 |
| `target_ref` | `{table, natural_key, target_row_id, row_version, migration_id, field}`，用于定位目标行 |
| `expected` | `{value}`，已脱敏 |
| `actual` | `{value}`，已脱敏 |
| `detail` | 人类可读结论（含字段名、规则名、差额） |
| `status` | OPEN（预留给后续「标记已确认/已修复」） |
| 另含 | `run_id / batch_id / project_id / created_at` 用于归属与筛选 |

### 8 种 difference_type

`MISSING_IN_TARGET`、`EXTRA_IN_TARGET`、`VALUE_MISMATCH`、`TYPE_MISMATCH`、`DUPLICATE_KEY`、`NULL_VIOLATION`、`ORPHAN_REFERENCE`、`COUNT_MISMATCH`。

写入前做断言校验（不在枚举内直接 `AssertionError`），避免以后随手加类型导致前端漏展示。

### 脱敏与上限

- `expected/actual` 落库前过 `mask_value`：手机号 → `139****9999`、邮箱 → `a***@example.com`，身份证/银行卡/地址同理。库里有明文（迁移本身需要），核对结果不外泄。
- 每次核对最多保留 500 条差异明细，超出只累计计数（`summary.truncated = true`），防止一次核对把表写爆；计数仍然准确。

## 5. 存储与 API

| 表 | 用途 |
|---|---|
| `reconciliation_runs` | 一次核对：12 维度结果 `checks`、`summary`、结论、耗时、执行人 |
| `reconciliation_differences` | 逐条差异，带源/目标引用，可按维度/类型筛选 |

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/migrations/{batch_id}/reconciliation` | 运行核对并落库（ENGINEER+），返回 12 维度 + 差异 |
| GET | `/api/v1/migrations/{batch_id}/reconciliation` | 最近一次核对结果（含各维度差异条数）；未核对返回 200 + `status=NOT_RUN` |
| GET | `/api/v1/reconciliation/runs/{run_id}` | 指定运行结果 |
| GET | `/api/v1/reconciliation/runs/{run_id}/differences` | 差异分页，支持 `dimension` / `difference_type` / `severity` |
| GET | `/api/v1/reconciliation/runs/{run_id}/export.csv` | 导出差异 CSV（含公式注入防护） |

## 6. 前端

「数据核对」页（`/reconciliation`）：

- 批次选择 + 运行核对 + 刷新 + 导出差异 CSV；
- 顶部结论条与 4 个统计卡（结论 / 通过维度 / 差异记录 / 不适用维度）；
- **12 个维度表格**：结论标签、预期、实际、差异、错误数，展开看明细 json；
- 差异明细分页表：维度 / 类型 / 字段 / 自然键 / 源行号 / 预期 / 实际 / 说明，行尾「查看追溯」跳转到 `/lineage?record=<自然键>&table=<表>`；
- 不再用一句绿色「迁移成功」代替核对：只有 12 个维度全 PASS 才显示通过。

## 7. 验收证据

`backend/tests/test_reconciliation.py`（9 项，全部通过）：

| 用例 | 验证点 |
|---|---|
| `test_checks_structure_and_pass_on_clean_batch` | 12 维度齐全、结构统一；干净批次 0 差异（防误报） |
| `test_missing_target_row_is_detected` | 删行 → `row_count` FAIL、MISSING_IN_TARGET，`source_ref.row_number` 可定位 |
| `test_tampered_value_is_detected` | 改值 → `field_value` FAIL、VALUE_MISMATCH、字段名正确 |
| `test_extra_target_row_is_detected` | 插行 → EXTRA_IN_TARGET |
| `test_blank_required_field_is_detected` | 必填写空串 → NULL_VIOLATION |
| `test_amount_tamper_is_detected` | 金额 +100 → 汇总差额 `100.00`、COUNT_MISMATCH |
| `test_lineage_tamper_is_detected` | 溯源指向不存在的源记录 → MISSING_IN_TARGET |
| `test_pii_values_are_masked_in_differences` | 手机号差异为 `139****9999`，明文不出现在结果里 |
| `test_differences_api_and_csv_export` | 维度/类型筛选、分页、CSV 导出与 `=1+1` 公式注入防护 |

同时 `demo_influencer.py` 第 16 步仍走兼容报告结构（恒等式差异 0、主键缺失 0、字段差异 0），说明重构没有改变原有口径。

## 8. 已知边界（不夸大）

- **金额只做同币种求和**：跨币种不隐式换算（需要汇率来源与时间），多币种实体的 `amount_reconciliation` 会按字段分别求和不做折算。
- **类型一致性是「存储类型」检查**：数据库列类型正确时几乎恒真，主要用于发现 `text` 列里混入 JSON/数组等异常以及 Schema 漂移。
- **差异明细上限 500 条**：超大差异场景只有计数是全量的，明细需要按维度筛选后重跑或直接查库。
- **核对是快照**：核对完成后再改目标数据，旧 run 不会自动失效；需要重新运行核对（同一批次可多次核对，历史 run 保留）。
- **RELATIONSHIP 维度依赖外键规则配置**：没配 `foreign_key` 规则的 Schema 该项为 SKIP，不是「已通过」。
