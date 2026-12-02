# 开发日志 — Enterprise Data Onboarding Workbench

> 记录真实推进过程：每个阶段做了什么、跑出了什么数据、踩了哪些坑、怎么修的。
> 不做"事后美化"：失败过的用例、改错过的判断都保留在下面。

时间：2026-12-01 ~ 2026-12-02（单次连续开发）
环境：Ubuntu 22.04 / Python 3.11.1 / Node 22.13 / PostgreSQL 16 / Docker 27.5

---

## Phase 0 — 设计先行（文档冻结）

产出 6 份设计文档：`PRD.md`、`HLD.md`（10 条 ADR）、`DATABASE_DESIGN.md`（18 表）、`API_DESIGN.md`、`DEVELOPMENT_PLAN.md`、`SECURITY.md`。

先定死三件事，避免后面反复返工：

1. **引擎与 AI 物理隔离**：AI 只能写 `ai_tasks` 与 `SUGGESTED` 映射，引擎只读 `APPROVED`。
2. **目标表是真实物理表**：`tgt_<industry>_<entity>` + 自然键唯一索引，下游可直接读。
3. **幂等与回滚都要能证明**：不是"应该没问题"，而是测试里有断言、演示里有数字。

## Phase 1 — 接入与画像

- 解析：编码探测（`charset-normalizer` + BOM）、表头归一与去重、类型推断（带列名提示：`phone/email/date/amount` 正则）、空行跳过。
- 上传：扩展名 + MIME + 魔数 + 大小 + 文件名清洗，落盘 `chmod 0444`，SHA-256 去重 + 版本递增。
- 画像：空值/唯一/重复/Top 值/长度分位/格式异常/样例，全部确定性统计，PII 掩码。

实测：61 行客户表，画像识别出 1 个空客户名、1 个七位手机号、1 个 `2024-13-45` 非法日期。

**踩坑 1**：画像 `format_anomalies` 全是 0。根因：`infer_type` 只看值不看列名，`联系电话` 被推断成 `string`，异常检测没有手机号规则。修复：`infer_type(values, name)` 增加列名提示，CRM 模板的 `phone` 字段类型随之正确。
**踩坑 2**：`mkdir -p backend/app/schemas` 后直接 `touch` 失败（目录未就绪），改为先 `mkdir` 再写文件。

## Phase 2 — 映射与清洗

- 映射基线：名称归一 + 同义词（行业模板 `synonyms`）+ 类型兼容矩阵 + 编辑距离，输出 `confidence` 与 `reason`。
- 清洗算子：15 类（`trim/lower/upper/default/regex_replace/enum_map/date_parse/number_parse/currency_parse/boolean_parse/phone_normalize/normalize_code/multi_value_split/concat/lookup/expression`），配置经 Pydantic 校验。
- 表达式沙箱：AST 白名单（禁属性访问/下标/lambda/推导式/关键字参数），函数白名单 24 个，`eval` 不可达。
- 规则版本：`transformation_rules.version`，明细里记录每条规则的 `rule_id + version`。

**踩坑 3**：`enum_map` 遇到未知值让整行转换失败，导致 27 行隔离里混入大量"本可修复"的行。修复：增加 `on_unknown`（默认 `keep`），CRM 模板改用 `default` 规则补 `STANDARD`。

## Phase 3 — 校验、迁移、核对

- 校验：8 类规则（required/unique/regex/range/enum/cross_field/foreign_key/expression），失败行进隔离区，`summary.failures_by_rule` 分组统计。
- 迁移：分片 + `SAVEPOINT` 逐行隔离 + `INSERT ... ON CONFLICT DO UPDATE ... RETURNING id, (xmax = 0) AS inserted`，`checkpoint {chunk_index,last_row_number}` 断点续跑。
- 核对：数量恒等式、主键 diff、字段级 diff、外键孤儿、Decimal 金额汇总、重复自然键。

实测：61 行 → 34 通过 / 27 隔离；金额源目标各 1,308,002.50，差异 0.00；联系人 80 行，48 条外键孤儿在迁移前被拦下。

**踩坑 4**：`GET /migrations/{id}/target-rows` 只查本批，导致"幂等复跑"验证时读到 0 行，误判为数据被删。修复：新增 `GET /target-schemas/{id}/rows` 全量查询接口，演示脚本改用它。
**踩坑 5**：`uuid = character varying` —— 绑定参数传了 `str(uuid)`。修复：直接传 `uuid.UUID` 对象（涉及 `migrations.py`、`migration.py`、`reporting.py`）。
**踩坑 6**：审计日志 500：`audit_logs.entity_id varchar(80)` 被拼接的 9 个 UUID 撑爆。修复：`entity_id` 取首个 ID，完整列表放 `details`，并在 `audit.log` 里统一 `[:80]` 截断。
**踩坑 7**：故障注入重试不生效。根因：checkpoint 停在失败行，重试从下一行开始，失败行永远不再处理。修复：重试时回退到最早失败行前一位，且故障注入一次性（`injected_fault_at=None`）。

## Phase 4 — AI 层与评测

- Provider：OpenAI 兼容协议，`DeepSeek` / `Qwen` base_url 内置，Key 只读环境变量。
- 护栏：`<untrusted_samples>` 包裹、64 字符截断、控制字符清除、注入模式识别、JSON Schema 校验、置信度阈值 0.75、熔断（连续 3 次失败 60s 内降级）。
- 评测：人工标注 217 条，覆盖 8 类难例（同义、中英混合、缩写、模糊命名、类型冲突、一对多、多对一、不可判断）。

实测（确定性基线，无 LLM Key）：Top-1 92.63%、Top-3 92.63%、错误映射率 0.46%、不确定识别率 95.83%、失败率 0%、平均时延 0.11ms、Token 0。

> 明确说明：这是**规则基线**的成绩，不是大模型上限。接 Key 后同一脚本可直接对比，指标不会因为"换了 provider"而失去可比性。

## Phase 5 — 前端（8 页）

AntD 5 + TanStack Query + React Router；`AntApp.useApp()` 取消息实例（避免静态 `message` 警告），`styles={{body}}`（`bodyStyle` 已弃用）。

**踩坑 8**：仪表盘把已回滚批次算进"已迁移记录"。修复：只统计 `COMPLETED/PARTIAL_SUCCESS`；隔离数取每个 `target_schema` 最近一次 `validation_run`。
**踩坑 9**：报告页空白 —— `batch_detail` 没返回 `report` 字段。修复后报告页可直接渲染。
**踩坑 10**：批量替换脚本把 TSX 改坏（`Upload,, App as AntApp`、`required: true: "..."`），靠 `tsc --noEmit` 才暴露。教训：批量正则改代码必须逐文件 review + 类型检查。

## Phase 6 — 行业适配器

`crm`（customer/customer_contact）、`manufacturing`（material/product/bom/customer）、`ecommerce`（product/sku/order/order_item）、`marketing`（influencer/social_account/campaign/collaboration/performance）。

适配器只产出模板（字段/自然键/规则/同义词），引擎零改动。测试 `test_adapters.py` 用同一套 API 跑通制造与电商实体，并验证 BOM 外键规则。

## Phase 7 — 测试与工程化

### 7.1 自动化测试补齐

首轮 `pytest` 结果：**63 passed / 5 failed / 1 error**。逐个定位：

| 失败 | 根因 | 修复 |
|---|---|---|
| `test_transform::test_rule`（收集错误） | 测试文件 `from ... import test_rule` 让 pytest 把服务函数当用例收集 | 改别名 `import test_rule as simulate_rule` |
| `test_migration::test_fault_injection_then_checkpoint_retry` | 重试重复插入 `migration_records`，撞唯一约束 | 引入 `_persist_records`：本批已有记录原地更新（`attempt++`），只插入新行 |
| `test_migration::test_rollback_conflict_is_detected` | 测试里 `UPDATE ... WHERE _migration_id = :bid` 传字符串给 uuid 列 | 测试改传 `uuid.UUID`；语义上也改了：冲突判定改为"行被接管" |
| `test_migration::test_migration_requires_approved_mapping` | 返回 403 而非 422 | **产品缺陷**：`require_role` 用 `max()` 求下界，`("ENGINEER","ADMIN")` 实际只放行 ADMIN。改 `min()` |
| `test_migration::test_lineage_chain` | 用例间共享 `tgt_crm_customer`，前一用例的回滚/覆盖影响后一用例 | conftest 增加 autouse 清理：每例后 TRUNCATE 业务表 + 动态目标表 |
| `test_security::test_pii_is_masked_in_validation_details` | 断言本身写错（把 `138****0000` 去星号后比对） | 改为断言完整号码不出现 |

补齐后 **98 passed / 0 failed**，其中新增 `test_validation_rules.py`(15)、`test_reporting_lifecycle.py`(7)、`test_profiling.py`(5)。

### 7.2 回滚语义升级（本阶段最重要的设计修正）

跑第二遍演示时回滚 409：33 行 `_row_version=2`。根因：目标表是全局物理表，第二次演示的批次**覆盖**了上次的行，`_row_version` 递增，旧逻辑把"版本 >1"一律当冲突。

三种选择：

1. 只删新增行，覆盖行保留 → 回滚不彻底；
2. 全部删除 → 会删掉别的批次的历史数据；
3. 记录覆盖前的原值，回滚时还原 → 正确但要多存一份快照。

选 3。实现：`migration_records.pre_image jsonb`（Alembic `67b119dcc22d`），迁移前按自然键一次性查原值（`_load_pre_images`，整片一条 SQL），回滚时按字段类型 `coerce_value` 还原，并把 `_migration_id/_row_version` 一并还原。

新的回滚判定：新增行→删；覆盖行→还原；行被接管（`_migration_id` 不再指向本批，或存在更晚批次同键明细）→ 409。演示输出变为 `deleted=33 restored=0`，测试新增 `test_rollback_restores_updated_rows_from_pre_image` 验证还原路径。

### 7.3 其他真实缺陷

- 报告"核对了但没核对"：`GET /report` 直接返回落库快照，目标表被改后仍显示 OK。修复：读取时按当前状态重算并回写（已回滚批次保留快照）。
- 归档项目仍可改：`PATCH /projects`、上传、建 Schema、迁移都放行。修复：`PROJECT_ARCHIVED` 409 守卫。
- 沙箱异常未转译：危险表达式在创建校验规则时抛 `RuleSandboxError` → 500。修复：`_compile()` 统一转 `ValidationRuleError` → 422。
- **映射唯一性缺失（数据正确性级）**：联系人数据里「是否主联系人」被建议映射到 `contact_name`，与「联系人姓名」同时审批通过，两条映射都写入同一列，导致 16 行联系人姓名变成空值/布尔值。修复三处：
  1. `assert_target_uniqueness`：同一目标字段只允许一条 APPROVED 映射（单条与批量审批都拦截，409 `MAPPING_CONFLICT`）；
  2. 类型亲和修正：值全是 是/否/Y/N 的列按布尔比较兼容性，而不是按列名当文本；
  3. 相似度按覆盖率加权（`是否主联系人` 与 `主联系人` 的匹配强于与 `联系人`）。
  修复后联系人表 8 个字段一对一映射，隔离行数从 57 回到 51，联系人姓名不再为空。
- 清洗页 `rowKey="id"`（数据无 id）→ React key 警告。修复：`rowKey="field"`。
- 映射/清洗/质量页进入时没有默认选中数据集，页面空白。修复：数据加载后自动选第一个数据集/目标 Schema。

### 7.4 前端测试与 E2E

- Vitest 14 个用例（API 客户端 7 + UI 组件 7），`tsc --noEmit` 0 error，`vite build` 成功（gzip 395 kB，已按 react/antd/query 分包）。
- Playwright `scripts/ui_e2e.py`：19 条断言覆盖 8 个页面 + 追溯查询，要求控制台零 error。首轮就抓到上面的 `rowKey` 警告和映射页空表问题。

### 7.5 容器化

- 后端镜像 `python:3.11-slim` + 非 root（uid 10001）+ `entrypoint.sh`（`alembic upgrade head` → 可选 seed → uvicorn×2），镜像 367 MB。
- 前端镜像多阶段构建 `node:22-alpine` → `nginx:1.27-alpine`，镜像 49.5 MB，`/api` 反代 + SPA fallback + gzip + 安全响应头。
- `docker compose up -d` 三服务全部 healthy，通过 nginx 调登录接口 200，并对容器环境完整跑通 20 步演示（`DEMO PASSED`）。

**踩坑 11**：Dockerfile 里 `apt-get install curl` 在沙箱内无法访问 Debian 源 → 健康检查改用 `python -c urllib`，去掉 apt 依赖。
**踩坑 12**：`corepack enable && pnpm install` 在容器内被 pnpm 10 的 `minimumReleaseAge` 策略拒绝 → 固定 `corepack prepare pnpm@9.15.0`。

---

## 当前状态

| 项 | 状态 |
|---|---|
| P0/P1 改造（Phase 0-7） | 全部完成 |
| 后端测试 | 149 / 149 通过 |
| 前端测试 | 14 / 14 通过，类型检查 0 error，构建成功；UI 端到端 22 条断言通过 |
| 演示 | 19 步红人营销 + 20 步 CRM 验收各跑通 |
| AI 评测 | 319 条；基线通道 Top-1 78.68%，LLM 通道未配置 Key 时 NOT RUN |
| 容器化 | 生产基线只暴露 web；demo/dev 叠加文件分别验证 `compose config` |

## P0/P1 改造记录（本轮）

| Phase | 内容 | 关键结论 |
|---|---|---|
| 0 | 代码审计与实施计划 | 先看清现状再改，未重写项目骨架 |
| 1 | AI 评测双通道 | 基线（规则）与 LLM（真实调用）彻底分开；无 Key 显式 `LLM Evaluation: NOT RUN`，不产出任何模型数字；319 条 9 类标注集，confidence 不充当 accuracy |
| 2 | 红人营销数据集与演示 | 5 实体建模（达人/账号/活动/合作/效果），12 类真实异常，19 步演示；隔离而非自动修复 |
| 3 | 迁移并发与故障恢复 | 6 类竞态（FOR UPDATE 抢批次、SAVEPOINT 建批、部分唯一索引含 VALIDATING、ROLLING_BACK 中间态）+ 8 类故障注入，断言数据库最终状态；断点回退到最早失败行之前 |
| 4 | 数据核对与差异分析 | 独立 `reconciliation` 模块：12 维度统一结构、Expected 由映射+规则重算、8 种差异类型落库、PII 脱敏、差异跳转与 CSV 导出 |
| 5 | 部署安全 | 修掉 `APP_ENV=prod` 与 `production` 不一致导致生产护栏失效的缺陷；种子默认关闭、无内置管理员口令、`create_admin` 显式初始化、编排三分、请求体上限、登录限流 |
| 6 | 单租户边界 | 明确「单租户、tenant_id 只是分区键」，补跨租户 5 条路径 404 断言与角色边界断言，不宣称多租户隔离 |
| 7 | 回归与文档 | 全量后端/前端回归、演示复跑、文档同步 |

## 待办 / 已知限制

1. 未接真实 LLM Key：当前成绩是确定性基线，需在目标环境配 Key 后复跑同一评测脚本对比（脚本已支持 `--output` 与 provider 切换）。
2. 无 SSO / 速率限制 / 字段级加密：已在 `SECURITY.md` 明确列为生产前必补项。
3. 人工直接改库不增加 `_row_version`，无法识别"业务侧静默改数"；需目标表触发器或 CDC。
4. 前端首屏 1.2 MB（gzip 395 kB），路由级懒加载可进一步优化。
5. 同实体多项目共享一张目标表是刻意设计（主数据收敛），代价是后迁移项目会覆盖同键记录——已用快照 + 接管检测保证可回滚，若要项目级隔离需改为 `tgt_<project>_<entity>`。
