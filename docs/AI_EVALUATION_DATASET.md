# AI 评测数据集与模型配置

本文件说明字段映射评测集的构造口径、字段结构、模型配置方式与结果解读规则。
配套报告见 [`AI_EVALUATION_REPORT.md`](./AI_EVALUATION_REPORT.md)。

## 1. 为什么拆成两条通道

早期版本的评测把"确定性规则基线"和"大模型"混在一条流水线里，导致三个误导：
token 恒为 0 却出现在模型报告里、规则耗时被写成模型时延、基线结果被当成模型准确率。

现在两条通道物理分离：

| 通道 | 实现 | 是否调用模型 | 指标含义 |
|---|---|---|---|
| `deterministic_baseline` | `rank_candidates`（列名归一化 / 同义词 / 字符相似度 / 类型亲和） | 否 | 规则上限与降级路径，**不是模型效果** |
| `llm` | `analyze_mapping_v2`（真实 HTTP 调用 + JSON Schema 校验） | 是 | 模型在人工 Ground Truth 上的表现 |

未配置 Provider 时，LLM 通道输出 `NOT_RUN`，报告不会出现任何模型数字。

## 2. 数据集结构

文件：`backend/eval/field_mapping_gold_v2.jsonl`（每行一个 case）与同名 `.meta.json`。

| 字段 | 说明 |
|---|---|
| `case_id` | 唯一编号，`<industry>-<entity>-<序号>` |
| `industry` / `entity` | 目标 Schema，用于加载真实字段定义 |
| `source_field` | 源字段名（中文、英文、中英混合或缩写） |
| `source_type` | 源字段推断类型 |
| `source_samples` | 脱敏后的样例值（手机号为 `138****1111`） |
| `business_context` | 一句话业务语境，供模型判断 |
| `target_schema` | `marketing.influencer` 这类全名 |
| `expected_top1` | 人工认定的最佳目标字段；`null` 表示不应映射 |
| `expected_top3` | 人工认定的可接受候选集合（按优先级） |
| `expected_decision` | `suggested` / `uncertain` / `no_match` |
| `difficulty` | 主标签 |
| `tags` | 多标签（同义、缩写、类型冲突…） |
| `split` | 目前全部为 `test`（见第 5 节） |
| `label_source` | `engineer_designed` |

## 3. 类别要求与当前数量

| 标签 | 最低 | 当前 | 判定口径 |
|---|---:|---:|---|
| `synonym` | 40 | 47 | 同义但字面不同（客户名称 → customer_name） |
| `mixed_lang` | 40 | 42 | 中英混写（达人name、country国家） |
| `abbreviation` | 30 | 32 | 缩写（KOL ID、CPM、foll.） |
| `fuzzy` | 40 | 42 | 字段名信息不足，需靠样例/上下文（编号、col1） |
| `type_conflict` | 35 | 36 | 值与目标类型冲突（"约一万" → decimal） |
| `one_to_many` | 25 | 26 | 一个源字段需拆到多个目标（联系方式含邮箱+手机） |
| `many_to_one` | 25 | 26 | 多个源字段合并到一个目标（first+last → name） |
| `industry_term` | 45 | 46 | 行业术语（坑位费、GMV、BOM、MOQ） |
| `unmappable` | 20 | 22 | 目标 Schema 确实没有对应字段（备注、审批人） |

构建脚本 `scripts/build_eval_dataset_v2.py` 会强制校验：
总数 ≥ 300、每个类别 ≥ 最低数量、`(industry, entity, source_field)` 不允许重复。
任一不满足即退出码 1，CI 会失败。

## 4. 标注流程（如实说明）

1. 工程师依据 `app/adapters/*` 的真实目标字段逐条写映射；
2. 样例值统一脱敏，手机号/邮箱只保留可读形态；
3. `expected_top3` 由同类型字段中挑最易混淆的 2 个补充；
4. **AI 未参与标注**，也未用模型输出反向修正标签；
5. 未做第二人独立标注，因此报告不声称标注一致性。

> 这是本数据集最大的局限：单人标注无法排除系统性偏好。
> 若用于对外发布，应补充第二标注者与 Cohen's Kappa。

## 5. 防泄漏措施

- `(industry, entity, source_field)` 唯一：同一字段不会以不同标签重复出现；
- 无训练/测试划分（评测集本身不用于训练），故不存在训练泄漏；
- 报告中的 `Top-1 / Top-3` 分母是全部样本，不做"剔除难例"处理；
- `unmappable` 样本预测为空才算正确，避免"全弃权刷分"。

## 6. 模型配置

只通过环境变量配置，代码中不含任何密钥：

```bash
# DeepSeek
export AI_PROVIDER=deepseek
export AI_API_KEY=sk-***
export AI_MODEL=deepseek-chat
export AI_BASE_URL=https://api.deepseek.com/v1   # 可省略，Provider 有默认值

# 通义千问（OpenAI 兼容模式）
export AI_PROVIDER=qwen
export AI_API_KEY=sk-***
export AI_MODEL=qwen-plus
```

可选：成本单价（美元/百万 token），不配置则成本记 0 且标注 `cost_known=false`。

```bash
export AI_PRICE_INPUT_PER_1M=0.14
export AI_PRICE_OUTPUT_PER_1M=0.28
```

## 7. 执行

```bash
# 1) 校验/重建数据集
python scripts/build_eval_dataset_v2.py --check
python scripts/build_eval_dataset_v2.py

# 2) 仅基线（CI 使用，无需 Key）
python scripts/run_ai_eval.py --mode baseline

# 3) 基线 + 真实模型
python scripts/run_ai_eval.py --mode both \
  --output docs/AI_EVALUATION_REPORT.md \
  --json-output docs/artifacts/ai_eval_v2.json
```

## 8. 结果解读规则

| 允许的说法 | 不允许的说法 |
|---|---|
| "确定性基线 Top-1 78.68%" | "模型准确率 78.68%"（当 LLM 为 NOT RUN 时） |
| "基线单条耗时 P95 = 1 ms" | "模型响应时间 1 ms" |
| "模型自评置信度 0.92" | "该映射准确率 92%" |
| "LLM 通道 API 成功率 100%" | "模型准确率 100%" |

任何对外材料引用指标时，必须同时标注：数据集版本、样本数、通道名、模型名与版本、运行时间。
