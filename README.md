# Enterprise Data Onboarding Workbench

**企业级 AI 辅助数据接入与迁移平台**：把客户给的一堆脏 Excel / CSV，变成**可核对、可回滚、可追溯**的目标库表。LLM 只做语义建议，所有数据变更由确定性引擎执行并经人工审批。

<p>
<a href="https://github.com/jonji886/enterprise-data-onboarding-workbench/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/jonji886/enterprise-data-onboarding-workbench/actions/workflows/ci.yml/badge.svg"></a>
<img alt="backend tests" src="https://img.shields.io/badge/backend%20tests-98%20passed-brightgreen">
<img alt="frontend tests" src="https://img.shields.io/badge/frontend%20tests-14%20passed-brightgreen">
<img alt="ai top1" src="https://img.shields.io/badge/AI%20Top--1-92.63%25-blue">
<img alt="license" src="https://img.shields.io/badge/license-internal-lightgrey">
</p>

![仪表盘](docs/screenshots/dashboard.png)

---

## 1. 它解决什么问题

企业数据迁移的现实：源文件脏、字段名五花八门、业务规则藏在人脑里、迁移完没人敢说"数据对得上"。

这个系统把过程切成可验收的 9 个环节，每一步都有产物、有证据、有退路：

```
数据接入 → 数据画像 → 业务语义理解 → Schema 映射 → 清洗 → 质量校验
        → 人工审核 → 迁移（幂等/断点续跑）→ 核对报告 → 追溯与回滚
```

| 传统做法 | 本系统 |
|---|---|
| 写一次性脚本，跑完就没人敢动 | 配置化规则链 + 版本化 + 可回放 |
| LLM 直接生成 SQL 改库 | LLM 只出建议，人工审批后由引擎执行 |
| 迁移失败靠人肉排查 | 行级隔离区 + 故障定位到行号 + 断点重试 |
| 出问题只会删表重来 | 批次级回滚：删新增 + 按快照还原覆盖行 |
| "应该对吧" | 数量恒等式 + 主键/字段/外键/金额四重核对 |

## 2. 快速开始

```bash
git clone https://github.com/jonji886/enterprise-data-onboarding-workbench.git
cd enterprise-data-onboarding-workbench

# 一条命令起全栈（PostgreSQL + API + nginx/前端）
cp .env.example .env        # 改 AUTH_SECRET、POSTGRES_PASSWORD
docker compose up -d --build
# 打开 http://localhost:8080 ，用 admin@demo.local / Demo1234! 登录
```

本地开发：

```bash
cd backend && pip install -r requirements.txt
alembic upgrade head && python -m app.seed
uvicorn app.main:app --port 8000

cd frontend && pnpm install && pnpm dev   # http://localhost:5173
```

跑一遍完整验收（27 步、真实脏数据、真实断言）：

```bash
DATABASE_URL="postgresql+psycopg://edow:edow_dev_pwd@localhost:5432/edow" \
  python3 scripts/demo_e2e.py --reset
# === DEMO PASSED ===
```

详见 [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md)。

## 3. 核心能力

| 能力 | 实现要点 |
|---|---|
| 接入 | xlsx/xlsm/csv/json，多 Sheet，GBK/BOM 自动探测，魔数校验，SHA-256 去重，原始文件只读归档 |
| 画像 | 确定性统计：空值率/唯一值/重复/Top 值/长度分位/格式异常，PII 自动掩码 |
| 语义映射 | 名称归一 + 行业同义词 + 类型兼容 + 编辑距离基线；可选 LLM（DeepSeek/通义千问，OpenAI 兼容），输出强校验 JSON |
| 清洗 | 15 类确定性算子 + 表达式沙箱（AST 白名单，禁属性访问/导入/反射），规则版本化，只执行 `APPROVED` |
| 校验 | 8 类规则（必填/唯一/格式/范围/枚举/跨字段/外键/表达式），失败行隔离，支持人工豁免 |
| 迁移 | 分片 + SAVEPOINT 行级隔离 + UPSERT 幂等 + checkpoint 断点续跑 + 故障注入演示 |
| 回滚 | 新增行删除、覆盖行按 `pre_image` 快照还原、被接管则 409 拒绝 |
| 核对 | 数量恒等式、主键 diff、字段级 diff、外键孤儿、Decimal 金额汇总、重复自然键 |
| 追溯 | 目标值 → 源文件/Sheet/行号/规则版本/校验批次，双向可查 |
| 审计 | 全量写操作留痕（含 IP/UA/request_id），detail 脱敏，无删除接口 |
| 行业 | CRM / 制造（BOM）/ 电商（SKU/订单）/ 营销（达人合作），适配器只出模板，引擎复用 |

## 4. 架构一览

```mermaid
flowchart LR
    U["FDE / 实施工程师"] --> W["React + AntD<br/>8 个页面"]
    W --> A["FastAPI 模块化单体"]
    A --> DB[("PostgreSQL 16<br/>18 张元数据表 + 动态目标表")]
    A --> FS[("只读文件归档")]
    A -.可选.-> AI["LLM Provider<br/>仅产出建议"]
```

- **模块化单体**：单租户日均十万行量级，微服务会把事务一致性与追溯链路变成分布式问题。
- **AI 与引擎物理隔离**：AI 只写 `ai_tasks` / `SUGGESTED`，引擎只读 `APPROVED`。
- **目标表是真实物理表**：`tgt_crm_customer` + 自然键唯一索引，下游系统可直接读写。

完整设计（含 12 张 Mermaid 图、10 条 ADR、权衡表、失败模式）见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 5. 技术栈

| 层 | 选型 |
|---|---|
| 前端 | React 18 · TypeScript · Vite 5 · Ant Design 5 · TanStack Query · React Router |
| 后端 | FastAPI · Pydantic v2 · SQLAlchemy 2.0（同步）· psycopg3 · Alembic |
| 数据 | PostgreSQL 16 · Pandas / OpenPyXL · Decimal 金额 |
| AI | OpenAI 兼容协议（DeepSeek / 通义千问），JSON Schema 校验 + 熔断 + 基线降级 |
| 工程 | pytest（98）· Vitest（14）· Playwright（19 断言）· Docker Compose · GitHub Actions |

## 6. 目录结构

```
backend/
  app/
    api/          # 路由层（不含计算）
    services/     # 领域层：ingestion/profiling/mapping/transform/validation/migration/reporting/audit
    ai/           # providers / prompts / service / evaluation
    adapters/     # 行业模板：crm / manufacturing / ecommerce / marketing
    core/         # config / db / security / masking / errors
    models/       # 18 张表的 ORM
  alembic/        # 两个版本：初始 18 表 + pre_image
  eval/           # 217 条人工标注评测集
  tests/          # 98 个用例（含工程属性测试）
frontend/src/
  pages/          # 8 个业务页面
  components/     # 布局与通用 UI
  api/            # 类型安全的 fetch 客户端
scripts/          # demo_e2e / ui_e2e / generate_demo_data / run_ai_eval
docs/             # PRD、架构、库表、API、安全、测试、评测、演示、日志
deploy/           # 部署辅助
```

## 7. 质量与数据（全部来自真实运行）

| 指标 | 实测值 | 证据 |
|---|---|---|
| 后端测试 | 98 passed / 0 failed（37 s） | [docs/TEST_REPORT.md](docs/TEST_REPORT.md) |
| 前端测试 | 14 passed，类型检查 0 error，构建成功 | 同上 |
| UI 端到端 | 19 条断言通过，控制台 0 error | `docs/screenshots/` |
| 演示数据 | 61 行源数据 → 34 迁移 / 27 隔离 | `docs/artifacts/demo_run.json` |
| 核对结果 | 金额 1,308,002.50 对 1,308,002.50，差 0.00 | `docs/artifacts/migration_report_customer.md` |
| 幂等 | 34 → 34 行，`skipped=34` | `docs/artifacts/demo_run.json` |
| AI 评测 | Top-1 92.63%，错误映射率 0.46%，失败率 0% | [docs/AI_EVALUATION_REPORT.md](docs/AI_EVALUATION_REPORT.md) |
| 容器化 | 3 服务 healthy + 容器环境跑通 20 步 | `docs/artifacts/deployment_check.txt` |

## 8. 文档索引

| 文档 | 内容 |
|---|---|
| [docs/PRD.md](docs/PRD.md) | 产品定位、用户、状态机、13 类需求与验收口径、明确不做清单 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 架构图、迁移引擎、AI 边界、数据模型、部署、权衡、失败模式 |
| [docs/HLD.md](docs/HLD.md) | 10 条 ADR 与详细设计决策 |
| [docs/DATABASE_DESIGN.md](docs/DATABASE_DESIGN.md) | 18 张表结构、索引、目标表 DDL、迁移版本 |
| [docs/API_DESIGN.md](docs/API_DESIGN.md) | 全量 REST 端点、错误码、幂等与回滚语义 |
| [docs/TENANT_BOUNDARY.md](docs/TENANT_BOUNDARY.md) | 单租户定位声明、权限矩阵、资源 ID 边界、升级为多租户的最小清单 |
| [docs/RECONCILIATION.md](docs/RECONCILIATION.md) | 12 个核对维度、8 种差异类型、Expected 计算路径、差异跳转与导出 |
| [docs/CONCURRENCY_AND_RECOVERY.md](docs/CONCURRENCY_AND_RECOVERY.md) | 6 类并发竞态的选型取舍、幂等语义、8 类故障注入矩阵、回滚保护规则 |
| [docs/SECURITY.md](docs/SECURITY.md) | 威胁模型、控制项与测试映射、生产前待补 |
| [docs/TEST_REPORT.md](docs/TEST_REPORT.md) | 全量测试数据、并发/故障注入结果、工程属性验证、已知限制 |
| [docs/AI_EVALUATION_REPORT.md](docs/AI_EVALUATION_REPORT.md) | 319 条评测集、9 类难例、双通道（基线 / LLM）指标与口径 |
| [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) | 20 步演示脚本、页面路径、预期输出、FAQ |
| [docs/DEVELOPMENT_LOG.md](docs/DEVELOPMENT_LOG.md) | 分阶段开发记录、12 个真实缺陷与修复、待办 |

## 9. 生产使用前必读

- `AUTH_SECRET` 至少 32 位随机串；`APP_ENV=prod` 下弱密钥 / 示例密钥会**拒绝启动**。
- `SEED_DEMO_DATA` 生产默认 `false`；`APP_ENV=prod` 且开启种子时，必须额外 `ALLOW_DEMO_SEED_IN_PROD=true` 并提供 `DEMO_ADMIN_PASSWORD`，否则拒绝启动。
- `ALLOW_FAULT_INJECTION` 生产必须 `false`（prod 开启会拒绝启动）。
- 首次管理员**不会自动创建**：`echo '<口令>' | python -m app.cli.create_admin --tenant <租户> --email <邮箱> --password-stdin`。
- 生产基线编排只对外暴露 `web`（Nginx），`db` / `api` 不映射主机端口；演示/开发用 `docker-compose.demo.yml` / `.dev.yml` 叠加。
- 登录失败限流为**单实例内存实现**（`LOGIN_MAX_ATTEMPTS` / `LOGIN_LOCKOUT_SECONDS`），多副本需换共享存储。
- 当前是**单租户**交付形态（见 [docs/TENANT_BOUNDARY.md](docs/TENANT_BOUNDARY.md)）：未接 SSO、无字段级加密、不宣称多租户隔离；数据落库明文以支持真实迁移，展示与审计层做掩码。
- 目标表按实体全局共享（主数据收敛），后迁移项目会覆盖同自然键记录，已用快照 + 接管检测保证可回滚。

## 10. 演示账号

| 账号 | 口令 | 角色 |
|---|---|---|
| `admin@demo.local` | `Demo1234!` | ADMIN（含回滚） |
| `engineer@demo.local` | `Engineer1234!` | ENGINEER（日常实施） |
| `viewer@demo.local` | `Viewer1234!` | VIEWER（只读） |
