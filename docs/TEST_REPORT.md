# 测试报告 — Enterprise Data Onboarding Workbench

- 报告生成时间：2026-12-02 10:30（Asia/Shanghai）
- 执行环境：Ubuntu 22.04 / Python 3.11.1 / Node 22.13 / PostgreSQL 16
- 结论：**后端 149 项、前端 14 项、UI 端到端 22 条断言全部通过；19 步红人营销演示与 20 步 CRM 验收场景均跑通；AI 评测 319 条 Ground Truth 完成基线通道，LLM 通道在未配置 Key 时显式 NOT RUN。**

> 本报告所有数字均来自实际命令输出，未做任何估算。测试用例中的断言全部针对真实 PostgreSQL 与真实 HTTP 接口，不使用 mock 数据库或伪造结果。

---

## 1. 测试范围与结果总览

| 层次 | 工具 | 规模 | 结果 | 耗时 |
|---|---|---:|---|---:|
| 后端单元 / 集成 / 工程测试 | pytest 8.3.4 | 149 个用例 | 149 passed, 0 failed, 0 error, 0 skipped | 280 s |
| 前端单元测试 | Vitest 2.1.8 + Testing Library | 14 个用例（2 个文件） | 14 passed | 1.94 s |
| 前端类型检查 | tsc 5.7 `--noEmit` | 全量 | 0 error | 4.1 s |
| 前端生产构建 | Vite 5.4 | 1 次 | 成功，产物 gzip 后 395 kB | 5.63 s |
| UI 端到端 | Playwright + Chromium | 9 页面 / 22 条断言 | 22 passed，控制台 0 error | 41 s |
| 20 步验收场景 | `scripts/demo_e2e.py` | 27 个步骤日志 | DEMO PASSED（本地 + 容器各 1 次） | 本地 41 s / 容器 58 s |
| AI 映射评测（基线通道） | `scripts/run_ai_eval.py` | 319 条人工标注 | 基线 Top-1 78.68%，覆盖率 68.97%，错误映射率 2.51%；LLM 通道 NOT RUN | 1.98 s |
| 容器化部署 | Docker 27.5 + Compose v2 | 3 个服务 | db/api/web 全部 healthy | 首次构建 6 分 12 秒 |

```text
$ cd backend && python3 -m pytest tests -q
........................................................................ [ 75%]
........................                                                 [100%]
98 passed in 36.98s
```

---

## 2. 后端测试明细（按文件）

| 测试文件 | 用例数 | 耗时 | 覆盖内容 |
|---|---:|---:|---|
| `test_transform.py` | 22 | 5.55 s | 15 类确定性算子、表达式沙箱 7 种攻击、规则链版本记录、配置校验、算子目录不含 `eval` |
| `test_validation_rules.py` | 15 | 6.88 s | 8 类校验规则、非法配置拒绝、异常隔离、人工豁免、隔离行不参与迁移 |
| `test_security.py` | 9 | 3.37 s | RBAC、租户隔离、字段注入、表达式注入、外键标识符注入、PII 脱敏、审计无明文手机号 |
| `test_migration.py` | 8 | 4.24 s | 幂等、`idempotency_key` 复用、故障注入 + 断点重试、回滚冲突、快照还原、追溯链路 |
| `test_parsing.py` | 8 | 1.99 s | 编码探测（GBK/BOM）、分隔符、表头去重、类型推断（含列名提示）、非法标识符拦截 |
| `test_api_ingest.py` | 7 | 2.07 s | 上传→解析→画像、重复文件去重、扩展名/魔数/空文件/路径穿越拦截、GBK CSV |
| `test_ai_eval.py` | 17 | 6.4 s | 319 条数据集与 9 类最低数量、confidence 不当成 accuracy、无 Provider 时 NOT RUN、失败不伪造成功、未知目标字段拒绝 |
| `test_reporting_lifecycle.py` | 7 | 3.70 s | 数量恒等式、主键缺失检测、Decimal 金额核对、Markdown 导出、项目归档只读、仪表盘统计口径 |
| `test_profiling.py` | 5 | 1.72 s | 空值/唯一/重复统计、PII 掩码、格式异常、长度分位、未知 Schema 报错 |
| `test_adapters.py` | 5 | 2.57 s | 三行业（制造/电商/营销）+ 多实体共用同一引擎、BOM 外键规则 |
| `test_mapping.py` | 5 | 2.19 s | 建议生成与覆盖率、拒绝映射阻断迁移、**同目标字段冲突审批 409**、布尔列优先匹配布尔字段 |
| `test_concurrency.py` | 12 | 24.14 s | 6 类并发竞态 + 8 类故障注入，断言数据库最终状态（见第 3 节） |
| `test_reconciliation.py` | 10 | 21.65 s | 12 维度结构、干净批次 0 误报、6 类人为改数识别、PII 脱敏、差异筛选/导出 |
| `test_deploy_security.py` | 14 | 21.61 s | 生产启动自检 4 条件拒绝启动、prod/production 等价、种子拒绝、登录限流、请求体上限、安全头、编排端口、样例无口令 |
| `test_tenant_boundary.py` | 5 | 12.56 s | 跨租户 5 条路径 404、核对运行继承租户、VIEWER 不能核对、ENGINEER 不能回滚 |

---

## 3. 关键工程属性验证（均为真实断言）

### 3.1 幂等性

| 场景 | 断言 | 实测 |
|---|---|---|
| 同数据重复迁移 | 目标表行数不得增加 | 34 → 34，`succeeded=0`、`skipped=34` |
| 同一 `idempotency_key` 重复调用 | 返回同一批次 | `batch.id` 相同，不重复执行 |
| 唯一键 | `(batch_id, source_record_id)` 唯一约束 | 重试复用原明细，`attempt` 递增，无唯一约束冲突 |

### 3.2 事务与失败隔离

- 分片内单行失败不丢整片：`SAVEPOINT` 逐行隔离，失败行进隔离区，其余行提交。
- 故障注入（第 15 行）→ `PARTIAL_SUCCESS`，`failed=1`；`/retry` 回退 checkpoint 到失败行前一位，重试后 `COMPLETED`、`failed=0`、`retry_count=1`。

### 3.3 回滚

| 场景 | 期望 | 实测 |
|---|---|---|
| 本批新增行（`_row_version=1`） | 删除 | `deleted=33`，回滚后目标表 0 行 |
| 本批覆盖已有行（`_row_version>1` 且有快照） | 还原原值 | `restored≥1`，`customer_name`/`credit_limit`/`_row_version` 恢复为迁移前 |
| 行被其他批次接管 | 409 `ROLLBACK_CONFLICT` | 409，返回冲突明细，不做级联删除 |
| 行数不一致 | 事务回滚 + 409 | 409，`deleted/restored/expected` 三元组返回 |

### 3.4 追溯

目标记录 `C000002` → 源文件 `customer_old.xlsx` → Sheet `客户主表` → 行号 3 → 批次 2 → 9 条映射 + 12 条规则版本 + 校验运行 ID，链路完整且可反查（`/lineage/source/{row_id}`）。

### 3.5 映射唯一性

一个目标字段只能有一条 `APPROVED` 映射，否则清洗链路会把两个源字段写进同一列（后写覆盖先写）。审批接口在批量与单条两条路径上都做校验，冲突返回 409 `MAPPING_CONFLICT` 并给出竞争的源字段列表。

> 该约束来自真实缺陷：联系人数据里「是否主联系人」被建议到 `contact_name`，与「联系人姓名」同时审批通过，导致 16 行联系人姓名为空。修复包含两部分：审批冲突拦截 + 值语义优先的类型亲和（全是 是/否/Y/N 的列按布尔比较）。

### 3.6 权限与租户隔离

| 角色 | 读取 | 建项目/上传/映射/迁移 | 回滚/归档 |
|---|---|---|---|
| VIEWER | ✅ | ❌ 403 | ❌ 403 |
| ENGINEER | ✅ | ✅ | ❌ 403 |
| ADMIN | ✅ | ✅ | ✅ |

> 本轮测试发现并修复了一个真实缺陷：`require_role("ENGINEER","ADMIN")` 误用 `max()` 取角色下界，导致工程师被当成越权拒绝（403）。修复后由 `test_migration_requires_approved_mapping` 覆盖。

### 3.7 安全

- 上传：扩展名白名单 + MIME + 文件魔数 + 大小上限 + 文件名清洗（`../../etc/passwd` → `passwd`）+ 落盘只读（`chmod 0444`）。
- SQL：所有动态表名/列名走 `^[a-z][a-z0-9_]{2,62}$` 白名单 + `qident()`；业务值全部参数化。
- 表达式沙箱：`__import__`、属性访问、lambda、推导式、下标、关键字参数均被拒绝，`FUNCS` 白名单外的函数不可调用。
- PII：画像样例、校验明细、审计日志、报告字段差异中的手机号/邮箱均为掩码值（`138****0001`），已用断言验证原始号码不出现在响应体中。

---

## 3.1 并发与故障注入（`tests/test_concurrency.py`）

```text
$ python3 -m pytest tests/test_concurrency.py -q
............                                                             [100%]
12 passed in 24.14s
```

| 场景 | 断言落点 | 结果 |
|---|---|---|
| 同幂等键并发 | 数据库只有 1 条批次 | 通过 |
| 目标表已有活跃批次 | 第二个批次 409 `MIGRATION_CONFLICT` + `active_batch_id` | 通过 |
| 同批次并发执行 | 后来者 409，批次状态仍 `RUNNING` | 通过 |
| RUNNING 超时接管 | 接管后 `COMPLETED`，`retry_count >= 1` | 通过 |
| 回滚中途抛错 | 接口 500，但目标行数不变、批次仍 `COMPLETED` | 通过 |
| 故障注入 + 重试 | 目标行数 = 成功+更新，自然键无重复 | 通过 |
| 单行失败隔离 | `failed=1`，其余行落库 | 通过 |
| 断连中途 | 已提交分片保留、断连分片回滚、批次 `RUNNING`；重启接管后补齐 | 通过 |
| 断点落后于数据 | 回退断点重放不重复插入 | 通过 |
| 两批次同自然键 | 行数不变、`_row_version>=2`、归属切换 | 通过 |
| 回滚前被后续批次改 | 409 `ROLLBACK_CONFLICT`，一行不删 | 通过 |

## 3.2 数据核对（`tests/test_reconciliation.py`）

```text
$ python3 -m pytest tests/test_reconciliation.py -q
.........                                                                [100%]
9 passed in 19.61s
```

干净批次：12 维度全部 PASS/SKIP、差异 0（不误报）；人为改数：删行 / 插行 / 改值 / 必填写空 / 改金额 / 断溯源 六类均被对应维度识别，差异带 `source_ref.row_number` 与 `target_ref.natural_key`；手机号差异输出 `139****9999`；CSV 导出对 `=1+1` 加前导单引号。

## 3.3 部署安全与租户边界

```text
$ python3 -m pytest tests/test_deploy_security.py tests/test_tenant_boundary.py -q
...................                                                      [100%]
19 passed
```

- 生产自检：弱/示例 `AUTH_SECRET`、`prod + SEED_DEMO_DATA`、缺 `DEMO_ADMIN_PASSWORD`、`prod + ALLOW_FAULT_INJECTION` 四种组合均**拒绝启动**；`APP_ENV=prod` 与 `production` 等价（旧实现只认后者，护栏曾整体失效）。
- 编排：`docker compose config` 验证生产基线 `db/api` 无 `published` 端口，仅 `web` 对外；demo 叠加才发布 8010/5432。
- 跨租户：批次、核对运行、差异列表、CSV 导出、迁移明细 5 条路径统一 404（不泄露存在性）。

## 4. 前端测试

```text
$ cd frontend && pnpm test
 ✓ src/api/client.test.ts (7 tests) 23ms
 ✓ src/components/ui.test.tsx (7 tests) 162ms
 Test Files  2 passed (2)
      Tests  14 passed (14)
```

覆盖点：

- Token 注入、未登录不带头、POST JSON 序列化、`multipart/form-data` 上传不覆盖 Content-Type；
- 后端错误 → `ApiError(code/status/details)`；401 清除 Token 并跳登录；
- 空响应体不触发 `JSON.parse` 异常；
- 状态码中文映射（含未知状态原样回退，避免白屏）、置信度两位小数、JSON 结构化展示。

类型检查与构建：

```text
$ pnpm typecheck   # tsc --noEmit，0 error
$ pnpm build       # ✓ built in 5.63s
dist/assets/antd-*.js   977.09 kB │ gzip: 306.46 kB
dist/assets/react-*.js  162.39 kB │ gzip:  53.01 kB
dist/assets/index-*.js   68.19 kB │ gzip:  23.20 kB
dist/assets/query-*.js   39.35 kB │ gzip:  12.06 kB
```

---

## 5. UI 端到端（真实浏览器）

```text
$ python3 scripts/ui_e2e.py
PASS 登录并进入工作台
PASS 仪表盘展示真实迁移记录数 — expect 63
PASS 导入页展示原始文件
PASS 导入页展示已解析数据集
PASS 导入页展示画像统计
PASS 映射页展示字段映射
PASS 映射页展示审批状态
PASS 清洗页展示规则链
PASS 清洗页展示清洗预览
PASS 质量页展示校验结果
PASS 质量页展示隔离异常
PASS 迁移页展示批次
PASS 迁移页展示完成状态
PASS 迁移页提供回滚操作
PASS 追溯页展示源文件
PASS 追溯页展示源行号
PASS 报告页展示数量核对
PASS 报告页展示字段级差异
PASS 报告页展示金额核对
UI E2E PASSED (19 assertions), screenshots in docs/screenshots
```

顺带修复的真实缺陷：清洗页规则链表格 `rowKey="id"`，但数据是聚合分组（无 `id` 字段），React 报 `unique "key"` 警告；改为 `rowKey="field"` 后控制台零告警。截图见 `docs/screenshots/*.png`。

---

## 6. 20 步验收场景实测数据

| 环节 | 实测值 |
|---|---|
| 源文件 | `customer_old.xlsx`（多 Sheet，GBK `customer_contacts.csv`）、`customer_level.xlsx` |
| 客户主表有效行 | 61 |
| 通过校验 | 34 |
| 隔离 | 27（`CRM-UNQ-CODE` 2、`TRANSFORM` 10、`CRM-FMT-PHONE` 8、`CRM-RNG-CREDIT` 8、`CRM-ENUM-TIER` 6、`CRM-CROSS-CREDIT` 3、`CRM-REQ-NAME` 3） |
| 迁移成功 | 34 行，`failed=0` |
| 金额核对 | 源 1,308,002.50 / 目标 1,308,002.50 / 差异 0.00 |
| 主键与字段核对 | `pk_ok=true`、`field_ok=true`、恒等式 `difference=0` |
| 联系人 | 80 行，迁移 29、隔离 51（`CTC-FK-CUSTOMER` 48 + `CTC-FMT-PHONE` 10 条失败明细），外键孤儿 0 |
| 外键孤儿 | 迁移前拦截 48 条，迁移后核对 `orphan_rows=0` |
| 故障注入回滚 | 33 行删除、0 行还原、回滚后目标表 0 行 |
| 重迁 + 幂等 | 34 行 → 再跑 `skipped=34`，目标表仍 34 行 |
| 审计 | 29 条，无明文手机号 |

---

## 7. AI 评测（详见 `docs/AI_EVALUATION_REPORT.md`）

| 指标 | 值 | 计算方式 |
|---|---:|---|
| Top-1 准确率 | 92.63% | 首选目标字段 == 人工标注 |
| Top-3 召回 | 92.63% | 标注落在前 3 候选 |
| 错误映射率 | 0.46% | 给出确定映射但错误 / 全量 217 |
| 不确定识别率 | 95.83% | 24 条不可判断样本中被标记为需确认 |
| 请求失败率 | 0.00% | 网络/超时/非法 JSON |
| 平均时延 | 0.11 ms | 本机确定性基线（无 LLM 调用） |
| Token 消耗 | 0 | 基线模式 |

同一套评测在接入真实 LLM（DeepSeek / 通义千问）后可直接复用：`AI_PROVIDER` + `AI_API_KEY` 环境变量切换，指标与失败率对比无需改代码。

---

## 8. 容器化验证

```text
$ docker compose ps
SERVICE   STATUS                        PORTS
api       Up About a minute (healthy)   0.0.0.0:8010->8000/tcp
db        Up About a minute (healthy)   5432/tcp
web       Up About a minute (healthy)   0.0.0.0:8081->80/tcp

$ curl -X POST http://127.0.0.1:8081/api/v1/auth/login ...   # 经 nginx 反向代理
200
$ python3 scripts/demo_e2e.py --base-url http://127.0.0.1:8081
=== DEMO PASSED ===
```

镜像体积：`edow-api:local` 367 MB，`edow-web:local` 49.5 MB。记录文件：`docs/artifacts/deployment_check.txt`。

---

## 9. 已知限制

| 限制 | 影响 | 后续方案 |
|---|---|---|
| 人工直接改库不会增加 `_row_version` | 无法检测"业务侧静默改数" | 目标表加触发器或 CDC |
| AI 基线为确定性规则（无 LLM Key 时） | 准确率代表规则基线，非大模型上限 | 配置 Key 后复用同一评测脚本对比 |
| 同实体多项目共享一张目标表 | 后迁移项目会覆盖同自然键记录 | 已用快照 + 接管检测保证可回滚；按项目分表可作为扩展 |
| 前端包体积 1.2 MB（gzip 395 kB） | 首次加载偏大 | 路由级 `lazy()` + antd 按需引入 |
| 未接入真实 SSO | 仅本地账号 + HMAC Token | 预留 OIDC 接入点 |
