# 安全设计

## 1. 威胁模型

| 资产 | 威胁 | 控制 |
|---|---|---|
| 客户原始文件 | 篡改、越权下载、路径穿越 | 只读归档 + 租户校验 + 安全文件名 + 目录外拒绝 |
| 目标业务表 | SQL 注入、误删、脏数据写入 | 参数化查询 + 标识符白名单 + 必过校验 + 批次回滚 |
| API Key | 泄露到仓库/日志 | 仅环境变量、启动校验、日志脱敏、`.gitignore` |
| 个人信息 | 审计日志/AI 请求泄露明文 | 字段识别 + 值掩码 + AI 请求最小化 |
| LLM 输出 | Prompt Injection、恶意代码 | 数据/指令隔离、输出仅结构化建议、禁执行生成代码 |
| 会话 | Token 伪造、重放 | HMAC 签名 + 过期 + 用户绑定 + 审计 |

## 2. 认证与授权

- 口令：PBKDF2-HMAC-SHA256，120k 迭代，16 字节 salt，格式 `pbkdf2_sha256$iter$salt$hash`，`compare_digest` 校验。
- Token：`base64url(payload).hmac_sha256(secret)`，payload 含 `sub/tenant/role/exp/iat/jti`；默认 12h。
- RBAC：
  | 能力 | ADMIN | ENGINEER | VIEWER |
  |---|---|---|---|
  | 读项目/报告 | ✅ | ✅ | ✅ |
  | 上传/映射/规则/校验/迁移 | ✅ | ✅ | ❌ |
  | 回滚/删除项目/用户管理 | ✅ | ❌ | ❌ |
- 依赖注入 `require_role(...)` 在路由层强制；服务层再校验 `tenant_id` 归属（双重防护）。

## 3. 上传安全

1. 扩展名白名单：`.xlsx/.xlsm/.csv/.json`（大小写不敏感）。
2. MIME 白名单：`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`、`text/csv`、`application/json`、`application/octet-stream`。
3. 魔数：xlsx 必须 `PK\x03\x04`；csv/json 前 4KB 不得含 NUL；xlsx 额外校验 zip 内 `[Content_Types].xml`。
4. 文件名：仅保留 basename，剥离 `..`、`/`、`\`、控制字符，长度 ≤ 120；存储名使用 `uuid + 扩展名`。
5. 大小：`MAX_UPLOAD_MB`（默认 50），流式写入并累计计数，超限即中断删除临时文件。
6. 归档目录不在静态资源根下，接口下载需鉴权 + 租户校验。

## 4. 数据访问

- 全部 ORM/`text()` 使用绑定参数；动态标识符（表名/列名）经 `^[a-z][a-z0-9_]{2,62}$` 校验并用 `quote_ident` 包装。
- 禁止字符串拼接用户值构造 SQL；`ORDER BY` 字段来自白名单枚举。
- 目标表写入仅 `INSERT ... ON CONFLICT (nk) DO UPDATE`，DDL 仅允许 `CREATE TABLE/INDEX IF NOT EXISTS` 与 `ADD COLUMN IF NOT EXISTS`。
- 事务：一个 chunk 一个事务；失败整块回滚，checkpoint 不推进。

## 5. 敏感数据

字段级 PII 判定：名称命中 `phone|mobile|tel|email|id_card|身份证|passport|bank|card_no|address` 或值模式命中。
掩码规则：
- 手机：保留前 3 后 4 → `138****5678`
- 邮箱：首字符 + `***` + 域名
- 身份证：前 4 后 2
- 银行卡：后 4 位
应用位置：审计 `detail`、AI 请求样例、画像 `samples`、报告异常样例、前端表格（可配置关闭，仅 ADMIN）。
原始数据区（`source_rows`）保留明文以支持真实迁移；访问受鉴权与租户隔离约束。

## 6. AI 安全

- Prompt 结构固定：System（角色+约束+输出 schema）→ 用户上下文（业务描述）→ `<untrusted_samples>` 包裹的数据。
- 样例截断 64 字符、去控制字符、检测注入模式（`ignore previous|system:|忽略以上指令|you are now`）→ 剔除并标记。
- 输出必须通过 Pydantic + JSON Schema；字段名必须存在于目标 Schema 白名单，否则丢弃该建议。
- AI 不返回 SQL/Python；即使返回也仅作为文本展示，绝不执行。
- 超时 20s，重试 2 次（指数退避 1s/2s），熔断：连续 3 次失败后 60s 内直接降级。
- 记录 `prompt_version`，Prompt 变更需升版本并跑回归评测。

## 7. 审计

记录动作：登录、上传、解析、映射变更/审批、规则变更/审批、校验、豁免、迁移创建/重试/回滚、AI 调用、报告导出、项目删除。
审计字段：操作人、角色、IP、UA、实体、变更前后摘要（脱敏）、请求 ID、时间。
审计不可由业务接口修改或删除（无 DELETE 路由）。

## 8. 配置与密钥

`.env`（不入库，仓库只提交 `.env.example` 占位符）：
```
APP_ENV=prod
AUTH_SECRET=<32 位以上随机串>
SEED_DEMO_DATA=false
ALLOW_FAULT_INJECTION=false
AI_API_KEY=
```
- 日志过滤器屏蔽 `api_key|authorization|password|token`。
- 仓库仅提交 `.env.example`；CI 增加 secret 扫描（grep 关键词 + gitleaks 可选）。

### 8.1 生产启动自检（拒绝启动，而不是打印警告）

`core/config.py: assert_safe_settings()` 在进程启动阶段执行，任一条件命中直接 `RuntimeError`：

| 条件 | 原因 |
|---|---|
| `APP_ENV` 为 `prod`/`production` 且 `AUTH_SECRET` 少于 32 位或以 `dev-`/`please-`/`change-me` 开头 | 防止示例密钥进生产 |
| prod 且 `SEED_DEMO_DATA=true` 且未设 `ALLOW_DEMO_SEED_IN_PROD=true` | 演示种子会写入固定演示账号 |
| prod 且开启种子但未给 `DEMO_ADMIN_PASSWORD` | 不允许内置默认管理员口令 |
| prod 且 `ALLOW_FAULT_INJECTION=true` | 故障注入是演示后门 |

> 修复记录：旧实现只判断 `app_env == "production"`，而 compose 写的是 `APP_ENV=prod`，
> 导致上述护栏在生产实际**全部失效**（典型「有代码没生效」）。现已统一 `is_prod` 属性并加回归测试
> `test_prod_and_production_are_treated_the_same`。

### 8.2 管理员初始化

- 容器入口**不再自动建号**：`entrypoint.sh` 只跑 `alembic upgrade head`，并打印初始化命令。
- 首次管理员必须显式执行：
  ```bash
  echo '<口令>' | python -m app.cli.create_admin --tenant Acme --email admin@acme.com --password-stdin
  ```
  口令只从 stdin 或 `INITIAL_ADMIN_PASSWORD` 读取（避免进 shell history），最短 12 位；用户已存在默认拒绝，重置需 `--reset-password`；操作写审计 `admin.created` / `admin.password_reset`。
- 演示种子口令：dev/demo 使用文档化口令（README 标明「仅演示」）；prod 必须显式 `DEMO_ADMIN_PASSWORD`。

## 9. 部署基线

编排拆成三个文件，**生产基线只对外暴露 web**：

| 文件 | 用途 | db 端口 | api 端口 | 演示开关 |
|---|---|---|---|---|
| `docker-compose.yml` | 生产基线 | 不发布（仅 `expose`） | 不发布（仅 `expose`） | `SEED_DEMO_DATA=false`、`ALLOW_FAULT_INJECTION=false` |
| `docker-compose.demo.yml` | 演示机 | 发布 | 发布 | 全开，`APP_ENV=demo` |
| `docker-compose.dev.yml` | 本地开发 | 发布 | 发布 | 全开 + 代码挂载 |

- 容器非 root（uid 10001）运行；Nginx 统一入口，API 与数据库不映射主机端口。
- 响应头：`X-Content-Type-Options:nosniff`、`X-Frame-Options:DENY`、`Referrer-Policy:no-referrer`、`Permissions-Policy`；`APP_ENV=prod` 额外加 HSTS。
- 请求体上限：中间件按 `Content-Length` 直接 413（`MAX_REQUEST_MB`，默认 60），上传接口再按 `MAX_UPLOAD_MB` 二次校验。
- 登录失败限流：同一 `IP + 邮箱` 在窗口内失败 `LOGIN_MAX_ATTEMPTS`（默认 5）次后锁定 `LOGIN_LOCKOUT_SECONDS`（默认 300s），期间返回 429 + `retry_after_seconds`；成功登录清零。**进程内实现，单实例语义**，多实例需换共享存储。
- 备份：`pg_dump` 每日 + 归档目录快照（`deploy/backup.sh`，调度不进代码）。
- 不提供原始文件下载接口：文件只经租户校验的列表/预览访问，减少「下载即外泄」面。
- 已知限制（README 同步声明）：单租户演示形态，未接 SSO、无字段级加密、限流为单实例内存版。

## 10. 安全检查清单（发布前）

- [ ] 仓库无 `.env`、无真实 Key、无客户数据
- [ ] `APP_ENV=prod` 启动自检四条件全部生效（弱密钥 / 演示种子 / 无口令 / 故障注入）
- [ ] 首次管理员通过 `app.cli.create_admin` 显式创建，日志里没有口令
- [ ] 生产编排未发布 db / api 端口
- [ ] 所有写接口鉴权 + 租户校验
- [ ] 动态标识符全部白名单校验
- [ ] 上传类型/大小/文件名测试通过
- [ ] 审计无明文手机号/邮箱
- [ ] AI 请求无未脱敏 PII
- [ ] 回滚需 ADMIN + `confirm=true`
- [ ] `docker compose config` 无明文密钥

## 11. 控制项与测试的对应关系（真实执行）

| 控制项 | 代码位置 | 自动化验证 |
|---|---|---|
| 上传扩展名/魔数/大小拦截 | `services/ingestion.py: validate_upload` | `test_api_ingest.py::test_reject_bad_extension_and_fake_xlsx`、`test_reject_empty_file` |
| 文件名路径穿越 | `services/ingestion.py: sanitize_filename` | `test_api_ingest.py::test_filename_traversal_is_sanitized` |
| 只读归档 + SHA-256 + 去重 | `services/ingestion.py: store_file` | `test_api_ingest.py::test_duplicate_upload_returns_existing` |
| 动态标识符白名单 | `services/parsing.py: sanitize_identifier`、`services/migration.py: qident` | `test_security.py::test_foreign_key_rule_rejects_bad_identifier` |
| 表达式沙箱 | `services/expression.py: validate_expression` | `test_transform.py::test_sandbox_rejects_dangerous_expressions`（7 种攻击） |
| 字段注入（规则只能引用目标字段） | `services/transform.py: validate_config` | `test_security.py::test_rule_field_injection_rejected` |
| RBAC（VIEWER 只读 / 回滚仅 ADMIN） | `api/deps.py: require_role` | `test_security.py::test_viewer_is_readonly`、`test_migration.py::test_rollback_requires_confirm_and_admin` |
| 租户隔离 | 所有查询带 `tenant_id` | `test_security.py::test_cross_tenant_isolation` |
| PII 掩码 | `core/masking.py` | `test_security.py::test_pii_is_masked_in_validation_details`、`test_audit_log_contains_no_raw_phone`、`test_mask_helpers` |
| Prompt 注入识别与清洗 | `ai/prompts.py: INJECTION_PATTERNS / sanitize_sample` | `test_ai_eval.py::test_prompt_injection_detection_and_sanitization` |
| AI 输出结构化校验 | `ai/service.py` + `jsonschema` | `test_ai_eval.py::test_mapping_schema_rejects_bad_output` |
| 归档项目只读 | `api/projects.py / api/files.py / services/migration.py` | `test_reporting_lifecycle.py::test_archived_project_is_read_only_for_engineer` |
| 回滚前冲突校验 | `services/migration.py: rollback_batch` | `test_migration.py::test_rollback_conflict_is_detected` |
| 密钥不入库 | `.gitignore`、`.env.example` | 仓库扫描：`git ls-files | grep -c "^.env$"` = 0 |
| 生产配置自检 | `core/config.py: assert_safe_settings` | `test_deploy_security.py`（6 个拒绝启动用例，含 prod/production 等价回归） |
| 演示种子与默认口令 | `app/seed.py`、`app/cli/create_admin.py` | `test_seed_refuses_to_write_demo_accounts_in_prod` |
| 登录失败限流 | `core/ratelimit.py` + `api/auth.py` | `test_login_lockout_after_repeated_failures`、`test_throttle_window_resets_on_success` |
| 请求体上限 | `main.py: body_limit_middleware` | `test_oversized_request_is_rejected` |
| 安全响应头 | `main.py: request_id_middleware` | `test_security_headers_present` |
| 编排端口收敛 | `docker-compose*.yml` | `test_compose_does_not_expose_db_and_api_in_prod_baseline` |
| 环境变量样例无真实口令 | `.env.example` | `test_env_example_has_no_real_credentials` |
| 首次管理员不被自动创建 | `backend/entrypoint.sh` | `test_entrypoint_does_not_seed_by_default` |
| 导出公式注入 | `api/reconciliation.py: _csv_safe` | `test_reconciliation.py::test_differences_api_and_csv_export` |

## 12. 本轮安全相关修复记录

1. **RBAC 角色下界计算错误**：`require_role("ENGINEER","ADMIN")` 使用 `max()` 求下界，实际只放行 ADMIN，工程师被误判越权（403）。改为 `min()` 后由测试锁定。该类缺陷说明"权限拒绝"也可能来自实现错误，必须有正向用例（工程师应当能迁移）与反向用例（工程师不能回滚）同时存在。
2. **规则表达式沙箱异常未转译**：危险表达式在创建校验规则时抛出 `RuleSandboxError`，未转换成 422，导致 500。现统一在 `validate_rule_config` 中捕获为配置错误，返回 `VALIDATION_FAILED`。
3. **审计日志越界**：`audit_logs.entity_id varchar(80)` 曾因拼接多个 UUID 超长导致 500，现截断并保留完整 ID 于 `details`。

## 13. 生产前待补（明确声明，不做假装）

- SSO / OIDC、会话吊销列表（当前 Token 无状态，登出仅前端清除）；
- 分布式限流（当前登录限流是进程内字典，多副本部署不共享计数）；
- 接口级通用速率限制（当前只做了登录爆破防护）；
- 字段级加密（当前仅掩码展示，落库明文以支持迁移）；
- 目标表触发器或 CDC（检测业务侧静默改数，提升回滚冲突识别率）；
- 安全扫描进 CI（gitleaks / bandit / npm audit）。
