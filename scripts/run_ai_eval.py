"""Run the field-mapping evaluation and render docs/AI_EVALUATION_REPORT.md."""

from __future__ import annotations

import json
import statistics
import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.ai.evaluation import evaluate  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.models import EvalRun  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "AI_EVALUATION_REPORT.md"


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(OUT), help="报告输出路径")
    args = parser.parse_args(argv)
    out = Path(args.output)
    if not out.is_absolute():
        out = ROOT / out

    report = evaluate(limit=500)
    metrics = report["metrics"]
    results = report["results"]
    latencies = sorted(r["latency_ms"] for r in results)

    bad = [r for r in results if not r["correct"]]
    wrong = [r for r in results if r["predicted"] and r["expected"] and r["predicted"] != r["expected"]]

    with SessionLocal() as db:
        tenant = db.execute(__import__("sqlalchemy").text("SELECT id FROM tenants LIMIT 1")).scalar()
        if tenant:
            db.add(
                EvalRun(
                    tenant_id=tenant,
                    provider=report["provider"],
                    model="baseline-v1",
                    prompt_version="heuristic-v1",
                    dataset_version=report["dataset_version"] or "",
                    sample_count=report["sample_count"],
                    metrics=metrics,
                    duration_ms=metrics["duration_ms"],
                    notes=report["disclaimer"],
                )
            )
            db.commit()

    lines = [
        "# AI 评测报告 — 字段映射语义理解",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- Provider：`{report['provider']}`（模式：`{report['mode']}`）",
        f"- 模型：`baseline-v1`（确定性基线，非大模型）",
        f"- Prompt 版本：`heuristic-v1` / LLM 路径为 `mapping-v1.2.0`",
        f"- 评测集版本：`{report['dataset_version']}`，样本数：**{report['sample_count']}**",
        f"- 数据集文件：`backend/eval/field_mapping_gold.json`",
        "",
        "## 1. 评测设置",
        "",
        "评测集为**人工标注**的 Ground Truth：每条样本包含源字段、类型、样例、业务上下文与期望目标字段（无法判断的标注为 `null`）。",
        "覆盖 8 类难例：同义字段、中英文混合、缩写、模糊命名、类型冲突、一对多、多对一、不可判断。",
        "指标全部由程序对 Ground Truth 计算；模型返回的 `confidence` 仅作为模型自评，**不参与准确率计算**。",
        "",
        "## 2. 核心指标",
        "",
        "| 指标 | 值 | 说明 |",
        "|---|---:|---|",
        f"| Top-1 Mapping Accuracy | {metrics['top1_accuracy']:.2%} | 首选目标字段与人工标注一致 |",
        f"| Top-3 Recall | {metrics['top3_recall']:.2%} | 人工标注落在前 3 候选内 |",
        f"| 人工修改率（代理） | {metrics['human_modification_rate']:.2%} | 1 − Top-1 准确率；真实系统以审批日志统计 |",
        f"| 错误映射率 | {metrics['wrong_mapping_rate']:.2%} | 给出确定映射但错误 / 全量 |",
        f"| 不确定字段识别率 | {(metrics['uncertainty_recognition_rate'] or 0):.2%} | 不可判断样本中被标记为需确认/无建议的比例（{metrics['unmappable_sample_count']} 条） |",
        f"| AI 请求失败率 | {metrics['failure_rate']:.2%} | 网络/超时/非法 JSON 等 |",
        f"| 平均响应时间 | {metrics['avg_latency_ms']:.2f} ms | 本机基线 |",
        f"| P95 响应时间 | {latencies[int(len(latencies) * 0.95) - 1] if latencies else 0} ms | 本机基线 |",
        f"| 平均 Token 消耗 | {metrics['avg_tokens']:.1f} | 基线为 0（无 LLM 调用） |",
        "",
        "## 3. 分难度表现",
        "",
        "| 难度 | 样本数 | 正确 | 准确率 |",
        "|---|---:|---:|---:|",
    ]
    for name, value in sorted(metrics["by_difficulty"].items()):
        lines.append(f"| {name} | {value['total']} | {value['correct']} | {value['accuracy']:.2%} |")

    lines += [
        "",
        "## 4. Bad Case 分析",
        "",
        f"共 {len(bad)} 条未命中，其中确定性错误映射 {len(wrong)} 条。典型类别：",
        "",
        "| 样本 | 难度 | 期望 | 预测 | 原因 |",
        "|---|---|---|---|---|",
    ]
    reason_map = {
        "one_to_many": "多值/复合字段，规则基线不做拆分建议，正确降级为需人工处理",
        "type_conflict": "字段名未命中同义词，类型冲突仅靠名称无法判定",
        "fuzzy": "命名过于泛化或为未收录的口语化表达，名称相似度低于阈值 → 主动弃权（符合安全设计）",
        "unmappable": "模型给出了过度联想映射（应归类为需确认）",
    }
    for r in bad[:20]:
        lines.append(
            f"| {r['id']} | {r['difficulty']} | {r['expected'] or 'null'} | {r['predicted'] or 'null'} | "
            f"{reason_map.get(r['difficulty'], '语义歧义')} |"
        )

    lines += [
        "",
        "**结论**：基线在改写类（同义/缩写/中英混合）表现稳定；在泛化命名上倾向弃权而不是猜测，"
        "这符合“不确定不得强制映射”的产品约束，但会提高人工工作量。这也是引入 LLM 的收益点。",
        "",
        "## 5. 重要声明与局限",
        "",
        "1. **本次运行使用的是确定性基线**（名称规范化 + 行业同义词 + 类型兼容 + 样例模式），不是大模型。"
        "`AI_PROVIDER=deepseek|qwen` 的 Provider 已实现（OpenAI 兼容协议、超时、重试、Token 统计、JSON Schema 校验），"
        "但本次交付环境未提供真实 API Key，因此**没有也无法声称真实模型指标**。",
        "2. 评测集由本仓库维护，部分同义表达与行业适配器的同义词表存在重叠，分数偏乐观；"
        "真实项目应使用客户历史项目的人工复核记录作为盲测集。",
        "3. `confidence` 是模型/规则的估计值，不是准确率；系统强制 `requires_confirmation=true`，映射必须人工审批。",
        "4. 延迟为本地 CPU 基线，不代表网络 LLM 的 P95；接入真实模型后需重新跑本脚本并更新本报告。",
        "5. Bad Case 已用于回归：`backend/tests/test_ai_eval.py` 断言核心指标不低于阈值，防止改动导致退化。",
        "",
        "## 6. 复现方式",
        "",
        "```bash",
        "python3 scripts/build_eval_dataset.py      # 重建/校验标注集",
        "python3 scripts/run_ai_eval.py             # 运行评测并生成本报告",
        "# 配置真实 Key 后：",
        "AI_PROVIDER=deepseek AI_API_KEY=*** python3 scripts/run_ai_eval.py",
        "```",
        "",
        "## 7. 单条结果（前 10）",
        "",
        "| id | 期望 | 预测 | 分数 | 正确 |",
        "|---|---|---|---:|---|",
    ]
    for r in results[:10]:
        lines.append(
            f"| {r['id']} | {r['expected'] or 'null'} | {r['predicted'] or 'null'} | {r['score']} | {'✅' if r['correct'] else '❌'} |"
        )

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (ROOT / "docs" / "artifacts" / "ai_eval_results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print("written", out)


if __name__ == "__main__":
    main(sys.argv[1:])
