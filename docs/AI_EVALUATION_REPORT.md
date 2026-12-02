# AI 评测报告 — 字段映射语义理解

- 生成时间：2026-12-02 03:50:55
- Provider：`heuristic`（模式：`deterministic_baseline`）
- 模型：`baseline-v1`（确定性基线，非大模型）
- Prompt 版本：`heuristic-v1` / LLM 路径为 `mapping-v1.2.0`
- 评测集版本：`1.0.0`，样本数：**217**
- 数据集文件：`backend/eval/field_mapping_gold.json`

## 1. 评测设置

评测集为**人工标注**的 Ground Truth：每条样本包含源字段、类型、样例、业务上下文与期望目标字段（无法判断的标注为 `null`）。
覆盖 8 类难例：同义字段、中英文混合、缩写、模糊命名、类型冲突、一对多、多对一、不可判断。
指标全部由程序对 Ground Truth 计算；模型返回的 `confidence` 仅作为模型自评，**不参与准确率计算**。

## 2. 核心指标

| 指标 | 值 | 说明 |
|---|---:|---|
| Top-1 Mapping Accuracy | 92.63% | 首选目标字段与人工标注一致 |
| Top-3 Recall | 92.63% | 人工标注落在前 3 候选内 |
| 人工修改率（代理） | 7.37% | 1 − Top-1 准确率；真实系统以审批日志统计 |
| 错误映射率 | 0.46% | 给出确定映射但错误 / 全量 |
| 不确定字段识别率 | 95.83% | 不可判断样本中被标记为需确认/无建议的比例（24 条） |
| AI 请求失败率 | 0.00% | 网络/超时/非法 JSON 等 |
| 平均响应时间 | 0.11 ms | 本机基线 |
| P95 响应时间 | 1 ms | 本机基线 |
| 平均 Token 消耗 | 0.0 | 基线为 0（无 LLM 调用） |

## 3. 分难度表现

| 难度 | 样本数 | 正确 | 准确率 |
|---|---:|---:|---:|
| abbreviation | 30 | 30 | 100.00% |
| fuzzy | 50 | 36 | 72.00% |
| many_to_one | 1 | 1 | 100.00% |
| mixed_lang | 9 | 9 | 100.00% |
| one_to_many | 1 | 0 | 0.00% |
| synonym | 104 | 104 | 100.00% |
| type_conflict | 2 | 1 | 50.00% |
| unmappable | 20 | 20 | 100.00% |

## 4. Bad Case 分析

共 16 条未命中，其中确定性错误映射 1 条。典型类别：

| 样本 | 难度 | 期望 | 预测 | 原因 |
|---|---|---|---|---|
| crm-customer-033 | one_to_many | phone | null | 多值/复合字段，规则基线不做拆分建议，正确降级为需人工处理 |
| crm-customer-172 | fuzzy | phone | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| crm-customer-178 | type_conflict | created_date | null | 字段名未命中同义词，类型冲突仅靠名称无法判定 |
| crm-customer-179 | fuzzy | created_date | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| crm-customer-183 | fuzzy | customer_tier | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| crm-customer-184 | fuzzy | customer_tier | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| crm-customer_contact-188 | fuzzy | customer_code | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| manufacturing-material-191 | fuzzy | null | supplier_code | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| manufacturing-material-192 | fuzzy | unit_cost | uom | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| manufacturing-bom-197 | fuzzy | scrap_rate | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| ecommerce-order-202 | fuzzy | order_time | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| ecommerce-order-204 | fuzzy | currency | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| marketing-campaign-211 | fuzzy | start_date | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| marketing-campaign-212 | fuzzy | end_date | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| marketing-collaboration-213 | fuzzy | fee | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |
| marketing-performance-217 | fuzzy | revenue | null | 命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计） |

**结论**：基线在改写类（同义/缩写/中英混合）表现稳定；在泛化命名上倾向弃权而不是猜测，这符合“不确定不得强制映射”的产品约束，但会提高人工工作量。这也是引入 LLM 的收益点。

## 5. 重要声明与局限

1. **本次运行使用的是确定性基线**（名称规范化 + 行业同义词 + 类型兼容 + 样例模式），不是大模型。`AI_PROVIDER=deepseek|qwen` 的 Provider 已实现（OpenAI 兼容协议、超时、重试、Token 统计、JSON Schema 校验），但本次交付环境未提供真实 API Key，因此**没有也无法声称真实模型指标**。
2. 评测集由本仓库维护，部分同义表达与行业适配器的同义词表存在重叠，分数偏乐观；真实项目应使用客户历史项目的人工复核记录作为盲测集。
3. `confidence` 是模型/规则的估计值，不是准确率；系统强制 `requires_confirmation=true`，映射必须人工审批。
4. 延迟为本地 CPU 基线，不代表网络 LLM 的 P95；接入真实模型后需重新跑本脚本并更新本报告。
5. Bad Case 已用于回归：`backend/tests/test_ai_eval.py` 断言核心指标不低于阈值，防止改动导致退化。

## 6. 复现方式

```bash
python3 scripts/build_eval_dataset.py      # 重建/校验标注集
python3 scripts/run_ai_eval.py             # 运行评测并生成本报告
# 配置真实 Key 后：
AI_PROVIDER=deepseek AI_API_KEY=*** python3 scripts/run_ai_eval.py
```

## 7. 单条结果（前 10）

| id | 期望 | 预测 | 分数 | 正确 |
|---|---|---|---:|---|
| crm-customer-001 | customer_name | customer_name | 1.0 | ✅ |
| crm-customer-002 | customer_name | customer_name | 1.0 | ✅ |
| crm-customer-003 | customer_name | customer_name | 1.0 | ✅ |
| crm-customer-004 | customer_name | customer_name | 1.0 | ✅ |
| crm-customer-005 | customer_name | customer_name | 1.0 | ✅ |
| crm-customer-006 | customer_tier | customer_tier | 1.0 | ✅ |
| crm-customer-007 | customer_tier | customer_tier | 1.0 | ✅ |
| crm-customer-008 | customer_tier | customer_tier | 1.0 | ✅ |
| crm-customer-009 | customer_tier | customer_tier | 1.0 | ✅ |
| crm-customer-010 | phone | phone | 1.0 | ✅ |
