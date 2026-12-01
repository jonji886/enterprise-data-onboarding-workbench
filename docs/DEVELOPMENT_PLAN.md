# 开发计划与验收标准

## 0. 实施策略

- 8 个 Phase 串行，每个 Phase 完成后必须运行真实测试并更新 `DEVELOPMENT_LOG.md`，不通过不进入下一阶段。
- 先打通"一条真实数据从上传到目标表"的纵向切片，再横向扩展行业与页面。
- 不使用 Mock 替代业务逻辑；唯一允许的 Mock 是外部 LLM 网络调用（且以 `provider=heuristic` 的**真实本地基线**提供降级路径，而非伪造 AI 结果）。

## Phase 0 设计与代码库检查（本次）

| 任务 | 产出 | 验收 |
|---|---|---|
| 检查工作目录/环境 | 环境结论 | 空项目，Python 3.11 + Node 22 + PG16 可用 |
| 产品与架构设计 | PRD/HLD/DB/API/SECURITY/PLAN | 六份文档互相一致，字段名与后续代码一致 |
| 目录结构 | 骨架 | 可被 `docker compose config` 解析 |

## Phase 1 核心后端（接入 + 画像 + Schema）

任务：
1. 配置系统（`pydantic-settings`）、日志、统一错误、请求 ID。
2. SQLAlchemy 模型 + Alembic 初始迁移 + 种子（租户/用户/行业模板）。
3. 认证（PBKDF2 + HMAC token）与 RBAC 依赖。
4. 项目管理 CRUD。
5. 文件上传：扩展名/MIME/魔数/大小校验，sha256 归档，版本与重复检测。
6. 解析器：xlsx（openpyxl，多 Sheet，header 行）、csv（编码探测 + 分隔符嗅探）、json（数组/对象）。
7. 类型推断 + 行集入库（批量，含原始行号）。
8. 数据画像服务（确定性）。
9. API：files / source-schemas / profile / preview / target-schemas。

验收：
- 上传真实 xlsx（3 Sheet）→ 列出 Sheet → ingest 指定 Sheet → 画像字段数、行数、空值率与人工核对一致。
- 同一文件重复上传返回 `duplicate=true` 且不产生新版本。
- GBK 编码 CSV 正确解析且 `encoding=gb18030`。
- 单测：解析器、类型推断、画像、文件名安全、大小限制。

## Phase 2 数据治理引擎

任务：映射建议（名称+同义词+类型兼容）、映射审批、转换 DSL（12 算子 + AST 沙箱）、规则版本/审批/测试/预览、校验规则 8 类、隔离与豁免、规则版本追溯。

验收：
- `cust_type` 的 `KA/NORMAL/VIP` 经 `enum_map` 转为 `KEY_ACCOUNT/STANDARD/VIP`。
- `USD 1,000.00` → `Decimal('1000.00')`；`2024/13/45` 触发 ERROR 并隔离。
- 表达式 `__import__('os')` 被拒绝（`RULE_SANDBOX_VIOLATION`）。
- 修改规则后 version+1，历史校验结果仍指向旧版本。

## Phase 3 迁移引擎

任务：目标表 DDL 生成、批次状态机、分块事务、自然键 upsert、幂等键、checkpoint 重试、故障注入、回滚冲突检测、lineage 快照、核对报告（数量/主键/字段/FK/金额）。

验收（自动化测试）：
- 1000 行迁移成功；重复执行 0 新增（`SKIPPED_DUPLICATE`）。
- 注入第 300 行失败 → `PARTIAL_SUCCESS`，失败位置准确，重试后补齐。
- 回滚后目标表行数归零且审计存在；被后续批次修改的行触发 `409`。
- 金额汇总差异 = 0.00（Decimal 精确比较）。

## Phase 4 AI 能力

任务：Provider 抽象（heuristic/deepseek/qwen）、超时重试、token 统计、JSON Schema 校验、Prompt 版本、注入防护、AI 映射/规则建议/异常解释、人工审核闭环、100+ 条评测集与评测脚本。

验收：
- 无 API Key 时 `ai_status=DISABLED`，流程可纯人工完成。
- 非法 JSON 响应 → 任务 FAILED + 不落映射。
- 评测脚本输出 Top-1/Top-3/修改率/失败率/时延/token，且标注 provider。
- 评测集样本 ≥ 100 且含 8 类难例。

## Phase 5 前端

任务：Vite + TS + AntD + Router + TanStack Query；8 页面；统一 API client；错误/空态/加载态；状态标签与置信度可视化。

验收：仅用浏览器完成"上传→映射→清洗→校验→迁移→报告→追溯"。

## Phase 6 行业适配器

制造业 / 电商 / 营销：目标 Schema、自然键、默认规则、同义词、演示数据生成器。
验收：三行业各自跑通一次迁移，且使用同一 `MigrationEngine`（代码路径唯一，测试断言引擎未分支）。

## Phase 7 工程化

Dockerfile（api/web）、compose、GitHub Actions（lint+test+build）、README、架构图（Mermaid + PNG）、DEMO_GUIDE、演示脚本、`.env.example`。

验收：`docker compose up -d` 一条命令启动；CI 配置可执行；`scripts/demo_e2e.py` 一次跑完 20 步验收场景并输出报告。

## 风险与依赖

| 风险 | 应对 |
|---|---|
| 无真实 LLM Key | 交付 heuristic 基线 + 完整 Provider 实现；报告中明确标注，不虚报模型指标 |
| 动态 DDL 安全 | 标识符白名单 + 单一生成入口 + 测试覆盖注入尝试 |
| 大文件内存 | 分块读取/入库，限制预览条数 |
| 时间成本 | 优先纵向闭环，UI 复用组件，行业适配器数据化而非代码化 |

---

## 阶段完成状态（2026-12-02 收尾核对）

| 阶段 | 状态 | 验收证据 |
|---|---|---|
| Phase 0 设计文档 | ✅ | `PRD/HLD/DATABASE_DESIGN/API_DESIGN/SECURITY/DEVELOPMENT_PLAN` 六份文档 |
| Phase 1 核心后端 | ✅ | `test_api_ingest.py`(7)、`test_parsing.py`(8)、`test_profiling.py`(5) |
| Phase 2 治理引擎 | ✅ | `test_transform.py`(22)、`test_validation_rules.py`(15)、`test_mapping.py`(3) |
| Phase 3 迁移引擎 | ✅ | `test_migration.py`(8)、`test_reporting_lifecycle.py`(7) |
| Phase 4 AI 与评测 | ✅ | `test_ai_eval.py`(7)、`AI_EVALUATION_REPORT.md`（217 条，Top-1 92.63%） |
| Phase 5 前端 8 页 | ✅ | `ui_e2e.py` 19 条断言、`docs/screenshots/*`、Vitest 14 项 |
| Phase 6 行业适配器 | ✅ | `test_adapters.py`(5)：制造/电商/营销同引擎 |
| Phase 7 工程化 | ✅ | `docker-compose.yml` 三服务 healthy、`.github/workflows/ci.yml`、`deployment_check.txt` |

总计：后端 96 + 前端 14 + UI 19 条断言全通过；20 步验收在本地与容器环境各跑通一次。
