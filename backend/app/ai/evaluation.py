"""AI 字段映射评测引擎（双通道）。

设计要点：
1. **通道隔离**：`run_baseline` 只跑确定性规则，`run_llm` 只跑真实模型调用。
   两者产出同构的 results，但报告必须分别标注，禁止互相冒充。
2. **失败即失败**：模型调用异常记为 error，不计入成功率，也不从分母删除。
3. **无 Key 不伪造**：未配置 Provider 时 `run_llm` 返回 `status="NOT_RUN"`。
4. **口径集中**：指标全部由 `eval_metrics.compute_metrics` 计算，避免多处口径漂移。
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from app.adapters import get_spec
from app.ai import service as ai_service
from app.ai.eval_metrics import by_tag, classify, compute_metrics
from app.core.config import settings

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
DATASET_V2 = EVAL_DIR / "field_mapping_gold_v2.jsonl"
DATASET_V1 = EVAL_DIR / "field_mapping_gold.json"


# ---------------------------------------------------------------------------
# 数据集
# ---------------------------------------------------------------------------


def load_dataset(limit: int | None = None, path: Path | None = None) -> dict[str, Any]:
    """加载评测集。默认 v2（JSONL）；不存在时回退 v1。"""
    target = path or (DATASET_V2 if DATASET_V2.exists() else DATASET_V1)
    if target.suffix == ".jsonl":
        samples = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]
        meta_path = target.with_suffix(".meta.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        payload = {"version": meta.get("version", "2.0.0"), "samples": samples, "meta": meta}
    else:
        payload = json.loads(target.read_text(encoding="utf-8"))
        payload.setdefault("meta", {})
        # v1 字段名不同，统一成 v2 结构，便于同一套指标计算
        for item in payload["samples"]:
            item.setdefault("case_id", item.get("id"))
            item.setdefault("expected_top1", item.get("expected"))
            item.setdefault("expected_top3", [item["expected"]] if item.get("expected") else [])
            item.setdefault("expected_decision", "suggested" if item.get("expected") else "no_match")
            item.setdefault("tags", [item.get("difficulty", "unknown")])
            item.setdefault("split", "test")
    if limit:
        payload["samples"] = payload["samples"][:limit]
    payload["path"] = str(target)
    return payload


# ---------------------------------------------------------------------------
# 通道 A：确定性基线
# ---------------------------------------------------------------------------


def _baseline_predict(sample: dict[str, Any]) -> dict[str, Any]:
    from app.services.mapping import rank_candidates

    spec = get_spec(sample["industry"], sample["entity"])
    source_field = {
        "name": sample["source_field"],
        "inferred_type": sample.get("source_type", "string"),
        "samples": sample.get("source_samples") or sample.get("samples") or [],
        "nullable": False,
    }
    ranked = rank_candidates(source_field, spec.fields, spec.aliases, sample.get("business_context", ""))
    top = ranked[:3]
    # 基线用自己的判定阈值：0.65 是「分数-误映射」曲线的拐点
    # （>=0.65 时建议精度 0.958、误映射率 0.022；再降阈值只增加覆盖不增加精度）。
    # 该阈值与 LLM 的 confidence 阈值不是同一个概念，不可混用。
    if not top:
        decision = "no_match"
    elif top[0].score < 0.65:
        decision = "uncertain"
    else:
        decision = "suggested"
    return {
        "top1": top[0].target_field if top and decision != "no_match" else None,
        "top1_score": round(top[0].score, 4) if top else 0.0,
        "top3": [c.target_field for c in top],
        "decision": decision,
    }


def run_baseline(dataset: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    for sample in dataset["samples"]:
        t0 = time.perf_counter()
        try:
            pred = _baseline_predict(sample)
            verdict = classify(pred, sample.get("expected_top1"))
        except Exception as exc:  # noqa: BLE001
            pred = {"top1": None, "top3": [], "decision": "no_match"}
            verdict = {"correct": False, "top3_hit": False, "wrong": False, "abstained": True, "uncertain_ok": False}
            verdict["error"] = str(exc)
        results.append(
            {
                "id": sample.get("case_id") or sample.get("id"),
                "industry": sample.get("industry"),
                "entity": sample.get("entity"),
                "tags": sample.get("tags") or [],
                "expected": sample.get("expected_top1"),
                "expected_decision": sample.get("expected_decision"),
                "predicted": pred["top1"],
                "top3": pred["top3"],
                "decision": pred["decision"],
                "score": pred.get("top1_score", 0.0),
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "prompt_tokens": 0,
                "completion_tokens": 0,
                **verdict,
            }
        )
    metrics = compute_metrics(results)
    metrics["by_tag"] = by_tag(results)
    return {
        "channel": "deterministic_baseline",
        "status": "COMPLETED",
        "provider": "heuristic",
        "model": "baseline-name-similarity-v1",
        "dataset_version": dataset.get("version"),
        "sample_count": len(results),
        "metrics": metrics,
        "results": results,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "disclaimer": (
            "本通道为确定性规则基线：列名归一化 + 同义词 + 字符相似度 + 类型亲和。"
            "不使用大模型，因此其耗时与 token 不得描述为模型时延或模型成本。"
        ),
    }


# ---------------------------------------------------------------------------
# 通道 B：真实 LLM
# ---------------------------------------------------------------------------


def _llm_predict(sample: dict[str, Any]) -> dict[str, Any]:
    spec = get_spec(sample["industry"], sample["entity"])
    analysis = ai_service.analyze_mapping_v2(
        source_name=sample["source_field"],
        source_type=sample.get("source_type", "string"),
        samples=sample.get("source_samples") or [],
        business_description=sample.get("business_context", ""),
        target_schema=sample.get("target_schema") or f"{sample['industry']}.{sample['entity']}",
        target_fields=spec.fields,
        industry_context=sample.get("industry", ""),
    )
    parsed = analysis.parsed
    candidates = parsed.get("candidates") or []
    decision = parsed.get("decision") or "no_match"
    top1 = candidates[0]["target_field"] if candidates and decision != "no_match" else None
    return {
        "top1": top1,
        "top3": [c["target_field"] for c in candidates][:3],
        "decision": decision,
        "score": float(candidates[0]["confidence"]) if candidates else 0.0,
        "latency_ms": analysis.latency_ms,
        "prompt_tokens": analysis.prompt_tokens,
        "completion_tokens": analysis.completion_tokens,
        "model": analysis.model,
        "risk_flags": parsed.get("risk_flags") or [],
        "raw_text": analysis.raw_text,
    }


def run_llm(
    dataset: dict[str, Any],
    *,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    if not settings.ai_enabled:
        return {
            "channel": "llm",
            "status": "NOT_RUN",
            "reason": "未配置 AI Provider（AI_API_KEY 为空或 AI_PROVIDER=heuristic）",
            "provider": settings.ai_provider,
            "model": "",
            "dataset_version": dataset.get("version"),
            "sample_count": len(dataset["samples"]),
            "metrics": None,
            "results": [],
            "disclaimer": "LLM Evaluation: NOT RUN —— 本项目不生成任何未经真实调用的模型指标。",
        }

    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    calls = 0
    total = len(dataset["samples"])
    for index, sample in enumerate(dataset["samples"], start=1):
        calls += 1
        t0 = time.perf_counter()
        try:
            pred = _llm_predict(sample)
            verdict = classify(pred, sample.get("expected_top1"))
            error = None
        except Exception as exc:  # noqa: BLE001
            pred = {
                "top1": None,
                "top3": [],
                "decision": "no_match",
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "model": settings.ai_model,
            }
            verdict = {"correct": False, "top3_hit": False, "wrong": False, "abstained": True, "uncertain_ok": False}
            error = f"{type(exc).__name__}: {exc}"[:300]
        results.append(
            {
                "id": sample.get("case_id") or sample.get("id"),
                "industry": sample.get("industry"),
                "entity": sample.get("entity"),
                "tags": sample.get("tags") or [],
                "expected": sample.get("expected_top1"),
                "expected_decision": sample.get("expected_decision"),
                "predicted": pred["top1"],
                "top3": pred["top3"],
                "decision": pred["decision"],
                "score": pred.get("score", 0.0),
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "prompt_tokens": pred.get("prompt_tokens", 0),
                "completion_tokens": pred.get("completion_tokens", 0),
                "model": pred.get("model", ""),
                "risk_flags": pred.get("risk_flags", []),
                "error": error,
                **verdict,
            }
        )
        if progress and (index % 25 == 0 or index == total):
            progress(index, total)

    metrics = compute_metrics(
        results,
        calls=calls,
        price_input_per_1m=settings.ai_price_input_per_1m,
        price_output_per_1m=settings.ai_price_output_per_1m,
    )
    metrics["by_tag"] = by_tag(results)
    return {
        "channel": "llm",
        "status": "COMPLETED",
        "provider": settings.ai_provider,
        "model": settings.ai_model or "(provider default)",
        "prompt_version": ai_service.prompts.MAPPING_PROMPT_VERSION_V2,
        "dataset_version": dataset.get("version"),
        "sample_count": len(results),
        "metrics": metrics,
        "results": results,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "disclaimer": (
            "本通道为真实模型调用。confidence 是模型自评，不是准确率；"
            "准确率由人工设计的 Ground Truth 计算。"
        ),
    }


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------


def evaluate(
    limit: int = 500,
    provider: str | None = None,
    db: Any | None = None,
    tenant_id: uuid.UUID | None = None,
    *,
    mode: str = "auto",
) -> dict[str, Any]:
    """兼容旧调用：默认跑基线；mode=llm 且已配置 Key 时跑真实模型。"""
    dataset = load_dataset(limit)
    baseline = run_baseline(dataset)
    payload: dict[str, Any] = {
        "dataset_version": dataset.get("version"),
        "dataset_path": dataset.get("path"),
        "dataset_meta": dataset.get("meta"),
        "sample_count": len(dataset["samples"]),
        "mode": mode,
        "baseline": baseline,
        # 兼容 v1 调用方：顶层直接暴露基线指标
        "provider": baseline["provider"],
        "metrics": baseline["metrics"],
        "results": baseline["results"],
        "disclaimer": baseline["disclaimer"],
    }
    if mode in ("llm", "auto", "both"):
        llm = run_llm(dataset)
        payload["llm"] = llm
        if llm["status"] == "COMPLETED":
            payload["mode"] = "llm"
            payload["provider"] = llm["provider"]
            payload["metrics"] = llm["metrics"]
            payload["results"] = llm["results"]
            payload["disclaimer"] = llm["disclaimer"]
        elif mode in ("llm", "auto"):
            payload["mode"] = "deterministic_baseline"
    return payload
