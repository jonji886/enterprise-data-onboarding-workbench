# 红人营销（Influencer Marketing）演示设计

本文件说明红人营销行业适配器的实体建模、演示数据中的业务异常、19 步演示流程与真实运行结果。
数据目录：`demo/influencer-marketing/`；演示脚本：`scripts/demo_influencer.py`。

## 1. 为什么选这个行业

红人营销的数据形态比 CRM 更能暴露迁移工程的真实难点：

- 同一达人跨平台多账号，账号是独立实体，不能塞进一个 `platform` 字段；
- 平台账号会改名，但 `platform_account_id` 不变，跨系统对账只能靠它；
- 合作、效果、活动是三级关联，上游脏数据会级联污染下游；
- 金额多币种、日期多格式、状态中英混杂，清洗规则必须可配置而非写死；
- 效果指标有口径版本，跨平台/跨窗口不可直接比较。

## 2. 实体关系

```
Influencer 1 ── n SocialAccount
Influencer n ── n Campaign   （通过 Collaboration）
Campaign   1 ── n Collaboration
Collaboration 1 ── n Performance（按平台 + 统计日期）
```

| 实体 | 关键字段 | 说明 |
|---|---|---|
| `influencer` | influencer_id, name, country, email, phone, category, language, follower_count, tier, created_at | 达人主档；`tier` 为历史字段，保留兼容 |
| `social_account` | account_id, influencer_id, platform, platform_account_id, username, profile_url, follower_count, verified, last_synced_at | 一人多平台；`platform_account_id` 是稳定标识 |
| `campaign` | campaign_id, campaign_name, brand_name, country, budget, currency, start_date, end_date, status | 预算与币种分离 |
| `collaboration` | collaboration_id, influencer_id, campaign_id, quotation, currency, collaboration_status, publish_date, deliverables | 报价与币种分离 |
| `performance` | performance_id, collaboration_id, platform, impressions, reach, clicks, engagements, conversions, engagement_rate, metric_date, metric_definition_version | 必须带统计日与口径版本 |

## 3. 演示数据与业务异常

固定随机种子 `20240701`，重复生成结果一致。

| 文件 | 行数 | 编码 | 注入的异常 |
|---|---:|---|---|
| `influencers_legacy.csv` | 31 | GB18030 | 邮箱空 3、邮箱格式错 2、重复达人 ID 1、粉丝数"12.5万/240.7万"若干、日期 4 种格式 |
| `social_accounts.csv` | 43 | UTF-8 BOM | 孤儿达人 2、账号改名同 UID 1、平台写法 9 种（IG/instagram/小红书…）、认证 true/是/蓝V |
| `campaigns_legacy.xlsx` | 8 | xlsx | 预算 `€15,000`/`USD 20000`、日期 4 种格式、状态中英混杂、结束日期早于开始 1 |
| `collaborations.csv` | 41 | GB18030 | 孤儿活动 2、跨系统达人 ID 2（INF-006/020）、重复合作 1、状态中英混杂、报价多格式 |
| `performance.csv` | 60 | GB18030 | 缺统计日期 4、孤儿合作 1、点击超曝光 1、互动率 `4.5%` 与 `0.045` 混用 |

异常分三类处理：

| 类型 | 例子 | 处理方式 |
|---|---|---|
| 可自动修复 | `12.5万`、`€15,000`、`蓝V`、`20240731`、Unix 时间戳 | 清洗规则（`number_parse` / `currency_parse` / `enum_map` + `boolean_parse` / `date_parse`） |
| 需人工确认 | 跨系统达人 ID、账号改名 | 隔离 → 人工判断是否合并 |
| 无法判断 | 邮箱为空、备注类字段 | 隔离，不自动补全 |

## 4. 指标口径

| 指标 | 分母/窗口 | 说明 |
|---|---|---|
| `follower_count` | 账号快照时间 `last_synced_at` | 不同平台的粉丝不可直接相加 |
| `impressions` | 单条内容、`metric_date` 当日 | 曝光次数，可重复计 |
| `reach` | 同一窗口去重人数 | 必然 ≤ impressions |
| `engagements` | 点赞 + 评论 + 分享 + 收藏 | 具体构成由 `metric_definition_version` 决定 |
| `engagement_rate` | engagements / impressions | 与平台口径可能不同，禁止跨版本比较 |
| `clicks` / `conversions` | 同一窗口 | 点击可大于曝光（重复点击），属告警而非错误 |

金额统一 `NUMERIC(18,2)`，币种单独列。**不做隐式汇率换算**：演示数据保留 USD/EUR/CNY，
若需折算必须提供汇率来源与汇率时间，否则只做同币种汇总。

## 5. 19 步演示流程与真实结果

运行：`python scripts/demo_influencer.py --reset`（对已启动的 API 执行）。
结果文件：`docs/artifacts/demo_influencer.json`。

| 步骤 | 动作 | 真实结果 |
|---:|---|---|
| 01 | 创建项目 | industry=marketing |
| 02 | 上传 5 份文件 | 5 个文件只读归档 + SHA-256 |
| 03 | 解析入库 | 5 个数据集，自动识别 GB18030 / UTF-8 BOM / xlsx Sheet |
| 04 | 达人画像 | 31 行 × 10 列；达人 ID 重复 1（3.23%） |
| 05 | 账号画像 | 43 行，涉及 31 个达人 → 一人多平台 |
| 06 | 建立 5 个目标 Schema | `tgt_marketing_*` |
| 07 | 映射 + 人工审批 | 达人 9 个字段、活动 9 个字段全部审批 |
| 08 | 达人校验 | 31 行，失败 4，隔离 **2**（邮箱格式 2、重复 ID 2） |
| 09 | 隔离区确认 | 隔离行数与校验结果一致 |
| 10 | 迁移达人 | 成功 **29** |
| 11 | 校验并迁移活动 | 隔离 **1**（结束日期早于开始），成功 **7** |
| 12 | 校验并迁移账号 | 隔离 **4**（孤儿达人 3、平台枚举 1），成功 **39** |
| 13 | 跨表关联验证 | 账号→达人孤儿 **0** |
| 14 | 校验并迁移合作 | 隔离 **9**（孤儿活动 6、跨系统 ID 2、重复 2），成功 **32** |
| 15 | 校验并迁移效果 | 隔离 **23**（缺统计日 4、孤儿合作 19），成功 **37** |
| 16 | 源目标核对 | 数量恒等式差异 **0**；主键缺失 **0**；字段差异 **0** |
| 17 | 追溯 | 文件 `influencers_legacy.csv` 第 2 行 → 9 条映射、11 条规则版本 |
| 18 | 故障注入与恢复 | 中断 `PARTIAL_SUCCESS`（6 成功 / 1 失败）→ 重试 `COMPLETED`（7 成功） |
| 19 | 回滚 + 重迁 + 幂等 | 删除 29 行 → 目标表 0 行 → 重迁 29 行；同幂等键返回原批次 |

### 链式隔离（这是特性，不是缺陷）

活动 `CMP006` 的结束日期早于开始日期，被校验拦截后未进入目标表；
引用它的 5 条合作因外键不存在被隔离；这些合作又被效果记录引用，进一步隔离 12 条。

这展示了迁移工程的真实约束：**上游一条脏数据会影响下游多张表**。系统不会"自动猜一个日期"把链路放行，
而是逐层隔离并在报告中给出孤儿关系，由人工决定修复顺序。

## 6. 复现

```bash
# 1) 生成数据（固定种子）
python scripts/generate_influencer_demo.py

# 2) 启动 API（本地）
cd backend && uvicorn app.main:app --port 8000

# 3) 运行 19 步演示
python scripts/demo_influencer.py --reset

# 4) 查看结果
cat docs/artifacts/demo_influencer.json
```

## 7. 与 CRM 演示的关系

两套演示共用同一套引擎、同一套算子、同一套报告与回滚逻辑，差异只在适配器（字段与规则）。
`tests/test_adapters.py` 用制造/电商/营销三行业跑同一条链路，锁定"引擎不分支"这一约束。
