# 演示指南 — 20 步验收场景

本文给出**可以照着敲**的完整演示流程，包含两种启动方式、每步预期输出、截图对应关系与常见问题。
所有命令都在仓库根目录 `enterprise-data-onboarding-workbench/` 下执行。

---

## 0. 准备

```bash
# 方式 A：容器（推荐，一条命令）
cp .env.example .env          # 修改 AUTH_SECRET / POSTGRES_PASSWORD
docker compose up -d --build
# 前端 http://localhost:8080   API http://localhost:8000

# 方式 B：本地开发
pg_ctlcluster 16 main start                    # 或本机 PostgreSQL 16
createdb edow && createdb edow_test
cd backend && pip install -r requirements.txt
alembic upgrade head && python -m app.seed     # 演示租户 + 三个账号 + 行业模板
uvicorn app.main:app --port 8000
cd ../frontend && pnpm install && pnpm dev     # http://localhost:5173
```

演示账号（`app/seed.py` 写入）：

| 账号 | 口令 | 角色 | 用途 |
|---|---|---|---|
| `admin@demo.local` | `Demo1234!` | ADMIN | 全部操作，含回滚 |
| `engineer@demo.local` | `Engineer1234!` | ENGINEER | 日常实施，不能回滚 |
| `viewer@demo.local` | `Viewer1234!` | VIEWER | 只读 |

生成演示脏数据（可选，仓库已带 `demo_data/`）：

```bash
python3 scripts/generate_demo_data.py
# customer_old.xlsx（61 行有效客户，含空值/非法日期/负数金额/重复编码）
# customer_contacts.csv（GBK 编码，80 行，含孤儿外键与坏手机号）
# customer_level.xlsx（15 行等级对照）
```

---

## 1. 命令行一键跑完 20 步

```bash
# 首次执行先重置演示库，保证结果可复现
DATABASE_URL="postgresql+psycopg://edow:edow_dev_pwd@localhost:5432/edow" \
  python3 scripts/demo_e2e.py --reset

# 之后可反复执行（不重置，用于验证幂等）
python3 scripts/demo_e2e.py
# 对容器环境：
python3 scripts/demo_e2e.py --base-url http://127.0.0.1:8080
```

脚本会打印 27 个步骤日志并把产物写到 `docs/artifacts/`：
`demo_run.json`、`migration_report_customer.md`、`migration_report_contacts.md`。

### 关键步骤与预期输出（实测值）

| 步骤 | 内容 | 预期 |
|---:|---|---|
| 1 | 登录 ADMIN | 拿到 Token |
| 2 | 创建项目 | `industry=crm` |
| 3 | 从模板建目标 Schema | `tgt_crm_customer`，9 字段 |
| 4-6 | 上传/解析 `customer_old.xlsx` | 61 行、多 Sheet 可选 |
| 7 | 数据画像 | 每列空值率/唯一值/格式异常（PII 掩码） |
| 8-9 | 上传/解析等级表、联系人 CSV（GBK） | 编码自动识别 |
| 10 | 映射建议 | 9 条 `SUGGESTED`，`method=NAME_MATCH`，置信度 1.00 |
| 11 | 人工审批映射 | `approved=9` |
| 12 | 审批清洗规则 + 新增 lookup 规则 | 11 条模板规则 + 1 条自定义 |
| 13 | 规则测试 | `USD 1,000.00 → 1000.00`、空值 → `0.00`、`-500 → -500.00` |
| 14 | 清洗预览 | 前 3 行展示规范化结果 |
| 15 | 质量校验 | `rows=61 passed=34 failed=27 quarantined=27` |
| 16 | 隔离区样本 | 非法日期、坏手机号、超区间额度、非法枚举 |
| 17 | 异常解释 | `source=rule_engine`（无 Key 时降级，可解释原因） |
| 18 | 迁移 + 注入第 15 行故障 | `PARTIAL_SUCCESS`，`succeeded=33 failed=1` |
| 19 | 回滚 | `deleted=33 restored=0`，目标表回到 0 行 |
| 20 | 重新迁移 | `COMPLETED succeeded=34` |
| 21 | 幂等复跑 | `skipped=34`，目标表 34 → 34 |
| 22 | 核对报告 | 恒等式 OK、主键 OK、字段 OK、金额差 0.00 |
| 23 | 数据追溯 | `C000002 → customer_old.xlsx / 客户主表 / 第 3 行 / 批次 2` |
| 24 | 联系人迁移 | 80 行，隔离 51（外键 48 + 手机号 10），成功 29 |
| 25 | 导出 Markdown 报告 | `docs/artifacts/migration_report_*.md` |
| 26 | 审计日志 | 29 条，无明文手机号 |
| 27 | 目标表可读性检查 | 直接查询 `tgt_crm_customer` 返回业务字段 |

> 故障注入受 `ALLOW_FAULT_INJECTION` 控制，生产环境请设为 `false`（此时该参数返回 403，属于预期行为）。

---

## 2. Web 界面演示路径（配截图）

截图在 `docs/screenshots/`，随 `scripts/ui_e2e.py` 自动刷新。

| 步骤 | 页面 | 操作 | 截图 |
|---:|---|---|---|
| 1 | `/login` | 输入 `admin@demo.local / Demo1234!` | `00-login.png` |
| 2 | `/` | 查看项目数、迁移记录、状态分布、AI 模式 | `dashboard.png` |
| 3 | `/import` | 上传 xlsx → 选 Sheet → 解析 → 看画像 | `import.png` |
| 4 | `/mapping` | 选数据集与目标 Schema → 生成建议 → 审批 | `mapping.png` |
| 5 | `/cleaning` | 审批规则 → 规则测试 → 清洗预览 | `cleaning.png` |
| 6 | `/quality` | 执行校验 → 看按规则分组的失败 → 豁免 | `quality.png` |
| 7 | `/migration` | 执行迁移（可勾选注入故障）→ 看批次 → 重试/回滚 | `migration.png` |
| 8 | `/lineage` | 输入 `C000002` → 查询链路 | `lineage.png`、`lineage_result.png` |
| 9 | `/reconciliation` | 运行核对 → 12 维度逐项结论 → 差异筛选 → 点「查看追溯」跳源行 → 导出 CSV | `reconciliation.png` |
| 10 | `/reports` | 数量核对、字段差异、外键、金额、AI 评测 | `reports.png` |

自动化校验（19 条断言 + 控制台零告警）：

```bash
python3 scripts/ui_e2e.py --web http://127.0.0.1:5173 --api http://127.0.0.1:8000
```

---

> 「数据核对」页是新增的独立模块：不再用一句绿色「迁移成功」代替核对，12 个维度各自给预期值、实际值、差异与错误数，
> 任一维度 FAIL 顶部结论条立刻变红，并可按维度/类型筛出差异、从差异跳到 `/lineage` 看源文件第几行。

## 3. 演示时值得强调的 5 个点

1. **AI 只是建议**：把 `AI_PROVIDER` 从 `heuristic` 改成 `deepseek` 并配 Key，页面上的"本地基线模式"会变成"AI: deepseek"，但映射仍需人工审批——这是产品红线，不是配置项。
2. **隔离区不是错误日志**：27 行被隔离的行不会进入目标表，`report.counts` 里 quarantined 与 succeeded 相加正好等于 source_total（数量恒等式当场可验）。
3. **回滚不是删表**：`deleted=33 restored=0` 说明本批只有新增；如果覆盖了历史行，会走 `restored` 分支按快照还原，被别的批次接管则直接 409 拒绝。
4. **幂等可当场复验**：连点两次"执行迁移"，第二次 `succeeded=0 / skipped=34`，目标表行数不变。
5. **追溯能落到单元格**：从目标值 `C000002` 一路查到源文件第 3 行、用过的 12 条规则版本、当时的校验运行 ID。

---

## 4. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 启动报 `AUTH_SECRET` 相关错误 | `APP_ENV=prod` 且密钥仍是默认值 | 用 `.env.example` 里的命令生成随机串 |
| 迁移返回 422 `MIGRATION_NOT_READY` | 还有未审批映射/规则，或没跑校验 | 先审批全部映射与规则，再执行一次质量校验 |
| 迁移返回 422 `MAPPING_INCOMPLETE` | 必填字段没映射 | 看 `details.unmapped_required` |
| 回滚返回 409 `ROLLBACK_CONFLICT` | 行被后续批次接管 / 无快照 / 行数不一致 | 看 `details.conflicts`，先回滚更晚的批次 |
| 故障注入返回 403 | `ALLOW_FAULT_INJECTION=false` | 演示环境设 `true` |
| 重复执行 demo 数据叠加 | 未重置库 | `python3 scripts/demo_e2e.py --reset` |
| 前端 404 刷新 | 直接访问未由 nginx 兜底 | 容器内已配 `try_files ... /index.html` |
| 图片/表格中文乱码（CSV） | 文件是 GBK | 系统自动探测；如失败在解析时指定编码 |

---

## 5. 演示数据说明（真实脏点）

| 文件 | 行数 | 人为植入的问题 |
|---|---:|---|
| `customer_old.xlsx` | 61 | 空客户名、`1380000` 七位手机号、`2024-13-45` 非法日期、`-100` 负额度、重复客户编码、`¥1,000.00` / `USD 2,000.00` 混合币种、`KA/VIP/黑金` 非标准枚举 |
| `customer_contacts.csv` | 80 | GBK 编码、48 条指向不存在客户的 `customer_code`、10 条坏手机号、空邮箱 |
| `customer_level.xlsx` | 15 | 等级映射表（`KA→KEY_ACCOUNT`、`黑金→PROSPECT` 等），用于 lookup 规则补齐 |

这些脏点是**故意**的：演示的价值在于"系统怎么发现问题并隔离"，而不是"数据很干净所以跑通了"。
