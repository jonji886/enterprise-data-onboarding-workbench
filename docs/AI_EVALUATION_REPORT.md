# AI 字段映射评测报告

- 生成时间：2026-12-02 09:48:42
- 数据集版本：`2.0.0`，样本数 **319**
- 数据集文件：`field_mapping_gold_v2.jsonl`
- 标注来源：`engineer_designed`

> **标注声明**：全部样本由工程师依据目标 Schema 逐条设计，AI 未参与标注；
> 未经第三方独立复核，本报告不声称多人标注或一致性系数。

## 1. 运行模式（先看这里）

| 通道 | 状态 | Provider | 模型 | 是否真实调用 |
|---|---|---|---|---|
| Deterministic Baseline | COMPLETED | heuristic | `baseline-name-similarity-v1` | 否（本地规则） |
| LLM Mapping | **NOT RUN** | — | — | 否 |

> ⚠️ **LLM Evaluation: NOT RUN** —— 未配置 AI Provider（AI_API_KEY 为空或 AI_PROVIDER=heuristic）。
> 本报告中不存在任何大模型准确率、模型时延或 token 消耗数据；
> 基线指标不得被表述为模型效果。配置方式见 `docs/AI_EVALUATION_DATASET.md`。

## 2. 数据集构成

| 类别 | 数量 | 最低要求 |
|---|---:|---:|
| `synonym` | 47 | 40 ✅ |
| `mixed_lang` | 42 | 40 ✅ |
| `abbreviation` | 32 | 30 ✅ |
| `fuzzy` | 42 | 40 ✅ |
| `type_conflict` | 36 | 35 ✅ |
| `one_to_many` | 26 | 25 ✅ |
| `many_to_one` | 26 | 25 ✅ |
| `industry_term` | 46 | 45 ✅ |
| `unmappable` | 22 | 20 ✅ |

同一 case 可带多个标签；类别统计按 case 去重，总数不等于各标签之和。当前总计 **319** 条，去重校验在构建脚本中强制执行（重复 source_field 直接失败）。

## 3. 指标定义

| 指标 | 公式 | 统计范围 |
|---|---|---|
| Top-1 Accuracy | 正确样本 / 全部样本 | 分母含无匹配样本，弃权按错误计 |
| Top-3 Recall | expected ∈ top3 / 全部样本 | 无匹配样本 top3 为空算对 |
| Mapping Coverage | 有 top1 预测 / 全部样本 | 拒答不计入覆盖 |
| Wrong Mapping Rate | 预测非空且错误 / 全部样本 | 不剔除难例 |
| Abstention Rate | decision ∈ {uncertain,no_match} / 全部样本 | 主动弃权 |
| Uncertainty Detection | 难例中正确弃权 / 难例总数 | 难例 = expected_decision ∈ {uncertain,no_match} |
| Manual Correction Rate | 1 − Top-1 Accuracy | 需人工修改的比例 |
| API Success Rate | 成功且过 Schema / 调用次数 | 仅 LLM 通道 |
| P50 / P95 | 成功调用耗时分位 | 失败调用不计入 |
| Cost | tokens × 单价 | 单价未配置记 0 并标 unknown |

> `confidence` 是模型/规则的自评分数，**不是准确率**；本报告所有准确率均由 Ground Truth 计算。

## 4. 结果对比

| 指标 | Baseline | LLM |
|---|---|---|
| 样本数 | 319 | — |
| Top-1 Accuracy | 78.68% | — |
| Top-3 Recall | 79.94% | — |
| Mapping Coverage | 68.97% | — |
| Wrong Mapping Rate | 2.51% | — |
| Abstention Rate | 33.54% | — |
| Uncertainty Detection | 50.34% | — |
| Manual Correction Rate | 21.32% | — |
| API Success Rate | n/a（无 API 调用） | — |
| P50 Latency | 0.0 ms（本地计算） | — |
| P95 Latency | 1.0 ms（本地计算） | — |
| Avg Tokens | 0（未调用模型） | — |
| Estimated Cost | 0（未调用模型） | — |

## 5. 基线分标签表现

| 标签 | 样本数 | 正确 | 准确率 |
|---|---:|---:|---:|
| `synonym` | 47 | 43 | 91.49% |
| `industry_term` | 46 | 30 | 65.22% |
| `fuzzy` | 42 | 29 | 69.05% |
| `mixed_lang` | 42 | 36 | 85.71% |
| `type_conflict` | 36 | 32 | 88.89% |
| `abbreviation` | 32 | 28 | 87.50% |
| `many_to_one` | 26 | 20 | 76.92% |
| `one_to_many` | 26 | 12 | 46.15% |
| `unmappable` | 22 | 21 | 95.45% |

## 7. Bad Case（基线通道）

| case | 源标签 | 期望 | 预测 | 自评置信度 | 标签 |
|---|---|---|---|---:|---|
| `marketing-social_account-020` | marketing.social_account | `username` | `platform_account_id` | 0.95 | synonym |
| `crm-customer_contact-187` | crm.customer_contact | `is_primary` | `contact_name` | 0.925 | type_conflict |
| `marketing-influencer-049` | marketing.influencer | `name` | `influencer_id` | 0.8 | mixed_lang |
| `marketing-campaign-082` | marketing.campaign | `budget` | `campaign_id` | 0.6857 | mixed_lang |
| `marketing-performance-206` | marketing.performance | `impressions` | `metric_definition_version` | 0.6667 | one_to_many |
| `marketing-performance-222` | marketing.performance | `impressions` | `platform` | 0.6667 | one_to_many |
| `marketing-collaboration-249` | marketing.collaboration | `quotation` | `currency` | 0.6667 | many_to_one |
| `crm-customer-208` | crm.customer | `region` | `email` | 0.5334 | one_to_many |

说明：`one_to_many` 与 `industry_term` 是基线最弱的两类。前者要求把混合字段拆到多个目标字段，单字段相似度无法表达；后者依赖行业知识（如坑位费→报价），需要模型或人工词典。

## 8. 复现命令

```bash
# 数据集（会校验 9 类最低数量，不达标直接失败）
python scripts/build_eval_dataset_v2.py

# 仅基线（无需 Key）
python scripts/run_ai_eval.py --mode baseline

# 基线 + 真实模型
AI_PROVIDER=deepseek AI_API_KEY=*** AI_MODEL=deepseek-chat \
  AI_PRICE_INPUT_PER_1M=0.14 AI_PRICE_OUTPUT_PER_1M=0.28 \
  python scripts/run_ai_eval.py --mode both
```

## 9. 局限性（如实声明）

1. Ground Truth 由单人设计，未做标注者间一致性检验；
2. 样本以字段名+样例+简短业务上下文为主，未包含完整表结构上下文；
3. 基线覆盖率受目标字段数量影响，随机猜测也有基础命中；
4. 跨语言、跨行业的长尾术语仍可能被低估；
5. LLM 通道的稳定性依赖外部服务，重跑结果可能存在波动，报告应记录模型版本与时间。

