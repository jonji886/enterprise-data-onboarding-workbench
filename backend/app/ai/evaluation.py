from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.adapters import get_spec
from app.ai import service as ai_service
from app.core.config import settings

DATASET_PATH = Path(__file__).resolve().parents[2] / "eval" / "field_mapping_gold.json"


def load_dataset(limit: int | None = None) -> dict[str, Any]:
    payload = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    samples = payload["samples"]
    if limit:
        samples = samples[:limit]
    return {**payload, "samples": samples}


def _predict(sample: dict[str, Any]) -> dict[str, Any]:
    from app.services.mapping import rank_candidates

    spec = get_spec(sample["industry"], sample["entity"])
    source_field = {
        "name": sample["source_field"],
        "inferred_type": sample.get("source_type", "string"),
        "samples": sample.get("samples", []),
        "nullable": False,
    }
    ranked = rank_candidates(source_field, spec.fields, spec.aliases, sample.get("business_context", ""))
    return {
        "top1": ranked[0].target_field if ranked else None,
        "top1_score": ranked[0].score if ranked else 0.0,
        "top3": [c.target_field for c in ranked[:3]],
        "requires_confirmation": (not ranked) or ranked[0].score < settings.ai_confidence_threshold,
    }


def evaluate(limit: int = 120, provider: str | None = None, db: Session | None = None, tenant_id: uuid.UUID | None = None) -> dict[str, Any]:
    dataset = load_dataset(limit)
    samples = dataset["samples"]
    provider_name = provider or ("heuristic" if not settings.ai_enabled else settings.ai_provider)
    use_llm = provider_name not in ("heuristic", "baseline")

    results: list[dict[str, Any]] = []
    started_all = time.perf_counter()
    for sample in samples:
        started = time.perf_counter()
        try:
            if use_llm:
                spec = get_spec(sample["industry"], sample["entity"])
                from app.services.mapping import rank_candidates

                source_field = {
                    "name": sample["source_field"],
                    "inferred_type": sample.get("source_type", "string"),
                    "samples": sample.get("samples", []),
                    "nullable": False,
                }
                ranked = rank_candidates(source_field, spec.fields, spec.aliases, sample.get("business_context", ""))
                parsed, _task = ai_service.suggest_field_mapping(
                    db,
                    project=None,
                    tenant_id=tenant_id or uuid.UUID(int=0),
                    source_field=source_field,
                    candidates=[c.as_dict() for c in ranked[:5]],
                    target_spec=spec,
                    business_context=sample.get("business_context", ""),
                ) if db is not None else (None, None)
                if parsed is None:
                    raise RuntimeError("评测 LLM 需要数据库会话以记录 ai_task")
                prediction = {
                    "top1": parsed.get("suggested_target_field"),
                    "top1_score": float(parsed.get("confidence") or 0),
                    "top3": [c["target_field"] for c in [x.as_dict() for x in ranked[:3]]],
                    "requires_confirmation": bool(parsed.get("requires_confirmation", True)),
                }
                tokens = 0
                latency = int((time.perf_counter() - started) * 1000)
            else:
                prediction = _predict(sample)
                tokens = 0
                latency = int((time.perf_counter() - started) * 1000)
            expected = sample.get("expected")
            top1_correct = prediction["top1"] == expected if expected else (
                prediction["top1"] is None or prediction["requires_confirmation"]
            )
            results.append(
                {
                    "id": sample["id"],
                    "difficulty": sample.get("difficulty", "unknown"),
                    "expected": expected,
                    "predicted": prediction["top1"],
                    "score": round(prediction["top1_score"], 3),
                    "top3": prediction["top3"],
                    "correct": bool(top1_correct),
                    "top3_hit": (expected in prediction["top3"]) if expected else (not prediction["top3"] or prediction["requires_confirmation"]),
                    "uncertain": prediction["top1"] is None or prediction["requires_confirmation"],
                    "latency_ms": latency,
                    "tokens": tokens,
                }
            )
        except Exception as exc:  # noqa: BLE001
            results.append(
                {
                    "id": sample["id"],
                    "difficulty": sample.get("difficulty", "unknown"),
                    "expected": sample.get("expected"),
                    "predicted": None,
                    "score": 0,
                    "top3": [],
                    "correct": False,
                    "top3_hit": False,
                    "uncertain": True,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "tokens": 0,
                    "error": str(exc),
                }
            )

    total = len(results)
    correct = sum(1 for r in results if r["correct"])
    top3_hits = sum(1 for r in results if r["top3_hit"])
    wrong = sum(1 for r in results if r["predicted"] and r["expected"] and r["predicted"] != r["expected"])
    failures = sum(1 for r in results if r.get("error"))
    null_samples = [r for r in results if not r["expected"]]
    null_flagged = sum(1 for r in null_samples if r["uncertain"])
    by_difficulty: dict[str, dict[str, Any]] = defaultdict(lambda: {"total": 0, "correct": 0})
    for r in results:
        by_difficulty[r["difficulty"]]["total"] += 1
        by_difficulty[r["difficulty"]]["correct"] += 1 if r["correct"] else 0
    for value in by_difficulty.values():
        value["accuracy"] = round(value["correct"] / value["total"], 4) if value["total"] else 0

    latencies = [r["latency_ms"] for r in results if not r.get("error")]
    metrics = {
        "total": total,
        "top1_accuracy": round(correct / total, 4) if total else 0,
        "top3_recall": round(top3_hits / total, 4) if total else 0,
        "human_modification_rate": round((total - correct) / total, 4) if total else 0,
        "wrong_mapping_rate": round(wrong / total, 4) if total else 0,
        "uncertainty_recognition_rate": round(null_flagged / len(null_samples), 4) if null_samples else None,
        "unmappable_sample_count": len(null_samples),
        "failure_rate": round(failures / total, 4) if total else 0,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0,
        "avg_tokens": round(sum(r["tokens"] for r in results) / total, 2) if total else 0,
        "by_difficulty": dict(by_difficulty),
        "duration_ms": int((time.perf_counter() - started_all) * 1000),
    }
    return {
        "provider": provider_name,
        "mode": "llm" if use_llm else "deterministic_baseline",
        "dataset_version": dataset.get("version"),
        "sample_count": total,
        "metrics": metrics,
        "results": results,
        "disclaimer": (
            "指标由人工标注 Ground Truth 计算；模型返回的 confidence 不是准确率。"
            if use_llm
            else "当前为确定性基线（名称/类型/同义词/样例规则），不是大模型结果；仅用于离线回归与降级路径验证。"
        ),
    }
