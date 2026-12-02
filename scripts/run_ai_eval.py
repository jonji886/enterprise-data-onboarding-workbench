"""生成 AI 字段映射评测报告（双通道）。

用法：
    # 只跑确定性基线（无需 API Key，CI 默认）
    python scripts/run_ai_eval.py --mode baseline

    # 真实模型（需 AI_PROVIDER + AI_API_KEY）
    AI_PROVIDER=deepseek AI_API_KEY=xxx AI_MODEL=deepseek-chat \
        python scripts/run_ai_eval.py --mode both --output docs/AI_EVALUATION_REPORT.md

报告原则：
- 未配置 Provider 时，LLM 段落必须是 "NOT RUN"，不得出现任何推测数字。
- 基线耗时不得写成"模型响应时间"；token 恒为 0 时不得写"平均 token 消耗"。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.ai.evaluation import load_dataset, run_baseline, run_llm  # noqa: E402
from app.core.config import settings  # noqa: E402

DEFAULT_OUT = ROOT / "docs" / "AI_EVALUATION_REPORT.md"


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.2f}%"


def _metric_rows(baseline: dict, llm: dict | None) -> list[str]:
    b = baseline["metrics"]
    l = llm["metrics"] if llm and llm.get("status") == "COMPLETED" else None
    rows = [
        ("样本数", str(b["total"]), str(l["total"]) if l else "—"),
        ("Top-1 Accuracy", _pct(b["top1_accuracy"]), _pct(l["top1_accuracy"]) if l else "—"),
        ("Top-3 Recall", _pct(b["top3_recall"]), _pct(l["top3_recall"]) if l else "—"),
        ("Mapping Coverage", _pct(b["mapping_coverage"]), _pct(l["mapping_coverage"]) if l else "—"),
        ("Wrong Mapping Rate", _pct(b["wrong_mapping_rate"]), _pct(l["wrong_mapping_rate"]) if l else "—"),
        ("Abstention Rate", _pct(b["abstention_rate"]), _pct(l["abstention_rate"]) if l else "—"),
        (
            "Uncertainty Detection",
            _pct(b["uncertainty_detection_rate"]),
            _pct(l["uncertainty_detection_rate"]) if l else "—",
        ),
        ("Manual Correction Rate", _pct(b["manual_correction_rate"]), _pct(l["manual_correction_rate"]) if l else "—"),
        ("API Success Rate", "n/a（无 API 调用）", _pct(l["api_success_rate"]) if l else "—"),
        ("P50 Latency", f"{b['p50_latency_ms']} ms（本地计算）", f"{l['p50_latency_ms']} ms" if l else "—"),
        ("P95 Latency", f"{b['p95_latency_ms']} ms（本地计算）", f"{l['p95_latency_ms']} ms" if l else "—"),
        ("Avg Tokens", "0（未调用模型）", f"{l['avg_tokens']}" if l else "—"),
        (
            "Estimated Cost",
            "0（未调用模型）",
            (f"${l['estimated_cost_usd']}" if l["cost_known"] else "unknown（未配置单价）") if l else "—",
        ),
    ]
    return [f"| {name} | {b_val} | {l_val} |" for name, b_val, l_val in rows]


def _tag_table(report: dict) -> list[str]:
    tags = report["metrics"]["by_tag"]
    lines = ["| 标签 | 样本数 | 正确 | 准确率 |", "|---|---:|---:|---:|"]
    for tag, item in sorted(tags.items(), key=lambda kv: -kv[1]["total"]):
        lines.append(f"| `{tag}` | {item['total']} | {item['correct']} | {_pct(item['accuracy'])} |")
    return lines


def _bad_cases(results: list[dict], limit: int = 12) -> list[str]:
    wrong = [r for r in results if r.get("predicted") and r.get("expected") and r["predicted"] != r["expected"]]
    wrong.sort(key=lambda r: (r.get("score") or 0), reverse=True)
    if not wrong:
        return ["无：所有给出预测的样本均与 Ground Truth 一致。"]
    lines = ["| case | 源标签 | 期望 | 预测 | 自评置信度 | 标签 |", "|---|---|---|---|---:|---|"]
    for r in wrong[:limit]:
        lines.append(
            f"| `{r['id']}` | {r.get('industry')}.{r.get('entity')} | `{r['expected']}` | "
            f"`{r['predicted']}` | {r.get('score')} | {', '.join(r.get('tags') or [])} |"
        )
    return lines


def build_report(baseline: dict, llm: dict | None, dataset: dict) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    meta = dataset.get("meta") or {}
    llm_done = bool(llm and llm.get("status") == "COMPLETED")

    lines: list[str] = []
    lines.append("# AI 字段映射评测报告")
    lines.append("")
    lines.append(f"- 生成时间：{now}")
    lines.append(f"- 数据集版本：`{dataset.get('version')}`，样本数 **{len(dataset['samples'])}**")
    lines.append(f"- 数据集文件：`{Path(dataset.get('path', '')).name}`")
    lines.append(f"- 标注来源：`{meta.get('label_source', 'engineer_designed')}`")
    lines.append("")
    lines.append("> **标注声明**：全部样本由工程师依据目标 Schema 逐条设计，AI 未参与标注；")
    lines.append("> 未经第三方独立复核，本报告不声称多人标注或一致性系数。")
    lines.append("")

    lines.append("## 1. 运行模式（先看这里）")
    lines.append("")
    lines.append("| 通道 | 状态 | Provider | 模型 | 是否真实调用 |")
    lines.append("|---|---|---|---|---|")
    lines.append("| Deterministic Baseline | COMPLETED | heuristic | `baseline-name-similarity-v1` | 否（本地规则） |")
    if llm_done:
        lines.append(
            f"| LLM Mapping | COMPLETED | `{llm['provider']}` | `{llm['model']}` | 是（{llm['metrics']['calls']} 次调用） |"
        )
    else:
        lines.append("| LLM Mapping | **NOT RUN** | — | — | 否 |")
    lines.append("")
    if not llm_done:
        reason = (llm or {}).get("reason") or "未配置 AI Provider"
        lines.append(f"> ⚠️ **LLM Evaluation: NOT RUN** —— {reason}。")
        lines.append("> 本报告中不存在任何大模型准确率、模型时延或 token 消耗数据；")
        lines.append("> 基线指标不得被表述为模型效果。配置方式见 `docs/AI_EVALUATION_DATASET.md`。")
    else:
        lines.append(f"> LLM 通道为真实调用：provider=`{llm['provider']}`，model=`{llm['model']}`。")
    lines.append("")

    lines.append("## 2. 数据集构成")
    lines.append("")
    counts = meta.get("category_counts") or {}
    if counts:
        lines.append("| 类别 | 数量 | 最低要求 |")
        lines.append("|---|---:|---:|")
        for tag, minimum in (meta.get("min_required") or {}).items():
            got = counts.get(tag, 0)
            flag = "✅" if got >= minimum else "❌"
            lines.append(f"| `{tag}` | {got} | {minimum} {flag} |")
        lines.append("")
    lines.append(
        "同一 case 可带多个标签；类别统计按 case 去重，总数不等于各标签之和。"
        f"当前总计 **{len(dataset['samples'])}** 条，去重校验在构建脚本中强制执行（重复 source_field 直接失败）。"
    )
    lines.append("")

    lines.append("## 3. 指标定义")
    lines.append("")
    lines.append("| 指标 | 公式 | 统计范围 |")
    lines.append("|---|---|---|")
    lines.append("| Top-1 Accuracy | 正确样本 / 全部样本 | 分母含无匹配样本，弃权按错误计 |")
    lines.append("| Top-3 Recall | expected ∈ top3 / 全部样本 | 无匹配样本 top3 为空算对 |")
    lines.append("| Mapping Coverage | 有 top1 预测 / 全部样本 | 拒答不计入覆盖 |")
    lines.append("| Wrong Mapping Rate | 预测非空且错误 / 全部样本 | 不剔除难例 |")
    lines.append("| Abstention Rate | decision ∈ {uncertain,no_match} / 全部样本 | 主动弃权 |")
    lines.append("| Uncertainty Detection | 难例中正确弃权 / 难例总数 | 难例 = expected_decision ∈ {uncertain,no_match} |")
    lines.append("| Manual Correction Rate | 1 − Top-1 Accuracy | 需人工修改的比例 |")
    lines.append("| API Success Rate | 成功且过 Schema / 调用次数 | 仅 LLM 通道 |")
    lines.append("| P50 / P95 | 成功调用耗时分位 | 失败调用不计入 |")
    lines.append("| Cost | tokens × 单价 | 单价未配置记 0 并标 unknown |")
    lines.append("")
    lines.append("> `confidence` 是模型/规则的自评分数，**不是准确率**；本报告所有准确率均由 Ground Truth 计算。")
    lines.append("")

    lines.append("## 4. 结果对比")
    lines.append("")
    lines.append("| 指标 | Baseline | LLM |")
    lines.append("|---|---|---|")
    lines.extend(_metric_rows(baseline, llm))
    lines.append("")

    lines.append("## 5. 基线分标签表现")
    lines.append("")
    lines.extend(_tag_table(baseline))
    lines.append("")
    if llm_done:
        lines.append("## 6. LLM 分标签表现")
        lines.append("")
        lines.extend(_tag_table(llm))
        lines.append("")

    lines.append("## 7. Bad Case（基线通道）")
    lines.append("")
    lines.extend(_bad_cases(baseline["results"]))
    lines.append("")
    lines.append(
        "说明：`one_to_many` 与 `industry_term` 是基线最弱的两类。前者要求把混合字段拆到多个目标字段，"
        "单字段相似度无法表达；后者依赖行业知识（如坑位费→报价），需要模型或人工词典。"
    )
    lines.append("")

    lines.append("## 8. 复现命令")
    lines.append("")
    lines.append("```bash")
    lines.append("# 数据集（会校验 9 类最低数量，不达标直接失败）")
    lines.append("python scripts/build_eval_dataset_v2.py")
    lines.append("")
    lines.append("# 仅基线（无需 Key）")
    lines.append("python scripts/run_ai_eval.py --mode baseline")
    lines.append("")
    lines.append("# 基线 + 真实模型")
    lines.append("AI_PROVIDER=deepseek AI_API_KEY=*** AI_MODEL=deepseek-chat \\")
    lines.append("  AI_PRICE_INPUT_PER_1M=0.14 AI_PRICE_OUTPUT_PER_1M=0.28 \\")
    lines.append("  python scripts/run_ai_eval.py --mode both")
    lines.append("```")
    lines.append("")
    lines.append("## 9. 局限性（如实声明）")
    lines.append("")
    lines.append("1. Ground Truth 由单人设计，未做标注者间一致性检验；")
    lines.append("2. 样本以字段名+样例+简短业务上下文为主，未包含完整表结构上下文；")
    lines.append("3. 基线覆盖率受目标字段数量影响，随机猜测也有基础命中；")
    lines.append("4. 跨语言、跨行业的长尾术语仍可能被低估；")
    lines.append("5. LLM 通道的稳定性依赖外部服务，重跑结果可能存在波动，报告应记录模型版本与时间。")
    lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["baseline", "llm", "both"], default="both")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--output", default=str(DEFAULT_OUT))
    parser.add_argument("--json-output", default="")
    args = parser.parse_args(argv)

    dataset = load_dataset(args.limit or None)
    baseline = run_baseline(dataset)
    llm = None
    if args.mode in ("llm", "both"):
        llm = run_llm(dataset, progress=lambda i, n: print(f"  llm {i}/{n}", file=sys.stderr))
    if args.mode == "llm" and (not llm or llm["status"] != "COMPLETED"):
        print("LLM Evaluation: NOT RUN（未配置 Provider）", file=sys.stderr)

    report = build_report(baseline, llm, dataset)
    out = Path(args.output)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")

    if args.json_output:
        payload = {
            "generated_at": datetime.now().isoformat(),
            "dataset_version": dataset.get("version"),
            "baseline": baseline,
            "llm": llm,
        }
        jout = Path(args.json_output)
        if not jout.is_absolute():
            jout = ROOT / jout
        jout.parent.mkdir(parents=True, exist_ok=True)
        jout.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"written {out}")
    print(
        f"baseline top1={baseline['metrics']['top1_accuracy']:.4f} "
        f"coverage={baseline['metrics']['mapping_coverage']:.4f} "
        f"wrong={baseline['metrics']['wrong_mapping_rate']:.4f}"
    )
    print("llm:", (llm or {}).get("status", "SKIPPED"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
