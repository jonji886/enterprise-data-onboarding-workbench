"""评测指标计算（纯函数，无 IO，便于单元测试）。

口径说明（报告必须照此解释，不得混用）：

| 指标 | 公式 | 说明 |
|---|---|---|
| Top-1 Accuracy | correct_top1 / total | 分母是全部样本；无匹配样本预测为空才算对 |
| Top-3 Recall | expected ∈ top3 / total | 无匹配样本 top3 为空算对 |
| Mapping Coverage | 有 top1 预测的样本 / total | 拒答不算覆盖 |
| Wrong Mapping Rate | 预测非空且与 expected 不符 / total | 分母仍是全部样本 |
| Abstention Rate | decision ∈ {uncertain, no_match} / total | 主动弃权比例 |
| Uncertainty Detection Rate | 对 expected_decision∈{uncertain,no_match} 的样本，预测 also 弃权 / 该类样本数 | 只看难例 |
| Manual Correction Rate | 1 - Top-1 Accuracy | 需人工修改的比例 |
| API Success Rate | 成功且通过 Schema 校验 / 调用次数 | 仅 LLM 通道有 |
| P50/P95 Latency | 成功调用耗时分位 | 不含失败重试的等待 |
| Avg Tokens | 成功调用 token 均值 | 仅 LLM 通道 |
| Cost | prompt_tokens*单价 + completion_tokens*单价 | 单价未配置时记 0 且标注 unknown |
"""

from __future__ import annotations

import math
from typing import Any, Iterable


def percentile(values: Iterable[float], p: float) -> float:
    data = sorted(float(v) for v in values)
    if not data:
        return 0.0
    if len(data) == 1:
        return round(data[0], 2)
    idx = (len(data) - 1) * p
    lo, hi = math.floor(idx), math.ceil(idx)
    if lo == hi:
        return round(data[lo], 2)
    return round(data[lo] + (data[hi] - data[lo]) * (idx - lo), 2)


def classify(predicted: dict[str, Any], expected_top1: str | None) -> dict[str, bool]:
    """单样本判定。predicted 需含 top1/top3/decision。"""
    top1 = predicted.get("top1")
    top3 = predicted.get("top3") or []
    decision = predicted.get("decision") or "no_match"

    if expected_top1 is None:
        top1_ok = top1 is None
        top3_ok = not top3
        uncertain_ok = decision in ("uncertain", "no_match")
    else:
        top1_ok = top1 == expected_top1
        top3_ok = expected_top1 in top3
        uncertain_ok = None  # 不适用

    wrong = bool(top1 and expected_top1 and top1 != expected_top1)
    return {
        "correct": top1_ok,
        "top3_hit": top3_ok,
        "wrong": wrong,
        "abstained": decision in ("uncertain", "no_match"),
        "uncertain_ok": bool(uncertain_ok) if uncertain_ok is not None else False,
    }


def compute_metrics(
    results: list[dict[str, Any]],
    *,
    calls: int | None = None,
    price_input_per_1m: float = 0.0,
    price_output_per_1m: float = 0.0,
) -> dict[str, Any]:
    total = len(results)
    if total == 0:
        return {"total": 0}

    correct = sum(1 for r in results if r["correct"])
    top3 = sum(1 for r in results if r["top3_hit"])
    wrong = sum(1 for r in results if r["wrong"])
    covered = sum(1 for r in results if r.get("predicted"))
    abstained = sum(1 for r in results if r["abstained"])

    hard = [r for r in results if r.get("expected_decision") in ("uncertain", "no_match")]
    hard_ok = sum(1 for r in hard if r["abstained"])

    succeeded = [r for r in results if not r.get("error")]
    latencies = [r["latency_ms"] for r in succeeded]
    tokens_in = sum(int(r.get("prompt_tokens") or 0) for r in succeeded)
    tokens_out = sum(int(r.get("completion_tokens") or 0) for r in succeeded)

    cost = (tokens_in / 1_000_000) * price_input_per_1m + (tokens_out / 1_000_000) * price_output_per_1m
    cost_known = price_input_per_1m > 0 or price_output_per_1m > 0

    return {
        "total": total,
        "top1_accuracy": round(correct / total, 4),
        "top3_recall": round(top3 / total, 4),
        "mapping_coverage": round(covered / total, 4),
        "wrong_mapping_rate": round(wrong / total, 4),
        "abstention_rate": round(abstained / total, 4),
        "uncertainty_detection_rate": round(hard_ok / len(hard), 4) if hard else None,
        "manual_correction_rate": round(1 - correct / total, 4),
        "api_success_rate": round(len(succeeded) / calls, 4) if calls else None,
        "calls": calls,
        "failures": total - len(succeeded),
        "p50_latency_ms": percentile(latencies, 0.5),
        "p95_latency_ms": percentile(latencies, 0.95),
        "avg_tokens": round((tokens_in + tokens_out) / len(succeeded), 1) if succeeded else 0.0,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "estimated_cost_usd": round(cost, 4),
        "cost_known": cost_known,
    }


def by_tag(results: list[dict[str, Any]], tag_key: str = "tags") -> dict[str, dict[str, Any]]:
    """按标签分组统计（同一样本多标签时，每个标签各计一次）。"""
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        for tag in set(r.get(tag_key) or []):
            groups.setdefault(tag, []).append(r)
    out: dict[str, dict[str, Any]] = {}
    for tag, items in sorted(groups.items()):
        total = len(items)
        correct = sum(1 for i in items if i["correct"])
        out[tag] = {
            "total": total,
            "correct": correct,
            "accuracy": round(correct / total, 4) if total else 0,
        }
    return out
