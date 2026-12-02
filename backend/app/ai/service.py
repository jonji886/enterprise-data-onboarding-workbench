from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

import jsonschema
from sqlalchemy.orm import Session

from app.ai import prompts
from app.ai.providers import OpenAICompatibleProvider, ProviderError
from app.core.config import settings
from app.core.masking import is_pii_field, mask_value
from app.models import AiTask, MigrationProject

MAPPING_SCHEMA = {
    "type": "object",
    "required": [
        "source_field",
        "suggested_target_field",
        "business_meaning",
        "confidence",
        "reason",
        "requires_confirmation",
    ],
    "properties": {
        "source_field": {"type": "string"},
        "suggested_target_field": {"type": ["string", "null"]},
        "business_meaning": {"type": "string"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string"},
        "requires_confirmation": {"type": "boolean"},
    },
    "additionalProperties": False,
}

EXPLAIN_SCHEMA = {
    "type": "object",
    "required": ["explanation", "likely_cause", "suggested_fix", "risk"],
    "properties": {
        "explanation": {"type": "string"},
        "likely_cause": {"type": "string"},
        "suggested_fix": {"type": "string"},
        "risk": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
    },
    "additionalProperties": False,
}


class AiUnavailable(Exception):
    pass


_breaker = {"fails": 0, "open_until": 0.0}


def _provider() -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        name=settings.ai_provider,
        api_key=settings.ai_api_key,
        base_url=settings.ai_base_url,
        model=settings.ai_model,
        timeout=settings.ai_timeout_seconds,
        max_retries=settings.ai_max_retries,
    )


def get_config() -> dict[str, Any]:
    return {
        "provider": settings.ai_provider,
        "model": settings.ai_model or ("" if settings.ai_provider == "heuristic" else "default"),
        "enabled": settings.ai_enabled,
        "mode": "llm" if settings.ai_enabled else "heuristic",
        "prompt_version": settings.prompt_version,
        "confidence_threshold": settings.ai_confidence_threshold,
        "timeout_seconds": settings.ai_timeout_seconds,
        "max_retries": settings.ai_max_retries,
        "note": (
            "当前为本地启发式基线（不使用大模型），所有建议仍需人工审批。"
            if not settings.ai_enabled
            else "已配置 OpenAI 兼容 LLM Provider。"
        ),
    }


def _extract_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1] if raw.count("```") >= 2 else raw
        if raw.lstrip().lower().startswith("json"):
            raw = raw.lstrip()[4:]
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("响应中未找到 JSON 对象")
    return json.loads(raw[start : end + 1])


def _masked_request(source_field: dict[str, Any], candidates: list[dict[str, Any]], business_context: str) -> dict[str, Any]:
    name = source_field.get("name", "")
    samples = source_field.get("samples") or []
    masked_samples = [mask_value(name, s) for s in samples] if is_pii_field(name) else list(samples)
    return {
        "source_field": {
            "name": name,
            "type": source_field.get("inferred_type"),
            "samples": masked_samples[:5],
            "nullable": source_field.get("nullable"),
        },
        "candidates": candidates,
        "business_context": (business_context or "")[:500],
    }


def _save_task(
    db: Session,
    *,
    project_id: uuid.UUID | None,
    tenant_id: uuid.UUID,
    task_type: str,
    provider: str,
    model: str,
    prompt_version: str,
    request: dict[str, Any],
    status: str,
    response_raw: str = "",
    parsed: dict[str, Any] | None = None,
    error: str = "",
    latency_ms: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    injection: bool = False,
) -> AiTask:
    task = AiTask(
        tenant_id=tenant_id,
        project_id=project_id,
        task_type=task_type,
        provider=provider,
        model=model,
        prompt_version=prompt_version,
        request=request,
        response_raw=response_raw[:20000],
        parsed=parsed,
        status=status,
        error=error[:2000],
        latency_ms=latency_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        injection_suspected=injection,
    )
    db.add(task)
    db.flush()
    return task


def suggest_field_mapping(
    db: Session,
    *,
    project: MigrationProject | None,
    tenant_id: uuid.UUID,
    source_field: dict[str, Any],
    candidates: list[dict[str, Any]],
    target_spec: Any,
    business_context: str,
) -> tuple[dict[str, Any], str | None]:
    """Return (suggestion, ai_task_id). Degrades to the deterministic baseline and says so."""
    request = _masked_request(source_field, candidates, business_context)
    if not settings.ai_enabled:
        best = candidates[0] if candidates else None
        result = {
            "source_field": source_field.get("name"),
            "suggested_target_field": best["target_field"] if best else None,
            "business_meaning": target_spec.name if best else "",
            "confidence": float(best["score"]) if best else 0.0,
            "reason": (best["reason"] if best else "无匹配候选") + "（本地名称/类型基线，非 LLM）",
            "requires_confirmation": True,
        }
        task = _save_task(
            db,
            project_id=project.id if project else None,
            tenant_id=tenant_id,
            task_type="FIELD_MAPPING",
            provider="heuristic",
            model="baseline-v1",
            prompt_version="heuristic-v1",
            request=request,
            status="OK",
            parsed=result,
            latency_ms=0,
        )
        return result, str(task.id)

    if time.time() < _breaker["open_until"]:
        raise AiUnavailable("AI 熔断中（连续失败），请稍后重试或人工映射")

    user_prompt, injection = prompts.build_mapping_user(
        source_field=source_field,
        candidates=candidates,
        target_entity=f"{target_spec.industry}/{target_spec.entity}",
        business_context=business_context,
        max_samples=settings.ai_max_samples,
    )
    provider = _provider()
    started = time.perf_counter()
    try:
        result = provider.chat(
            prompts.SYSTEM_MAPPING, user_prompt, temperature=settings.ai_temperature, max_tokens=600
        )
    except ProviderError as exc:
        _breaker["fails"] += 1
        if _breaker["fails"] >= 3:
            _breaker["open_until"] = time.time() + 60
        _save_task(
            db,
            project_id=project.id if project else None,
            tenant_id=tenant_id,
            task_type="FIELD_MAPPING",
            provider=provider.name,
            model=provider.model,
            prompt_version=prompts.MAPPING_PROMPT_VERSION,
            request=request,
            status="FAILED",
            error=str(exc),
            latency_ms=int((time.perf_counter() - started) * 1000),
            injection=injection,
        )
        raise AiUnavailable(str(exc)) from exc

    _breaker["fails"] = 0
    try:
        parsed = _extract_json(result.text)
        jsonschema.validate(parsed, MAPPING_SCHEMA)
        allowed = {c["target_field"] for c in candidates}
        if parsed.get("suggested_target_field") and parsed["suggested_target_field"] not in allowed:
            raise ValueError("返回的目标字段不在候选列表内")
    except (ValueError, json.JSONDecodeError, jsonschema.ValidationError) as exc:
        _save_task(
            db,
            project_id=project.id if project else None,
            tenant_id=tenant_id,
            task_type="FIELD_MAPPING",
            provider=provider.name,
            model=result.model,
            prompt_version=prompts.MAPPING_PROMPT_VERSION,
            request=request,
            status="INVALID_OUTPUT",
            response_raw=result.text,
            error=str(exc)[:500],
            latency_ms=result.latency_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            injection=injection,
        )
        raise AiUnavailable(f"AI 输出不符合 Schema: {exc}") from exc

    task = _save_task(
        db,
        project_id=project.id if project else None,
        tenant_id=tenant_id,
        task_type="FIELD_MAPPING",
        provider=provider.name,
        model=result.model,
        prompt_version=prompts.MAPPING_PROMPT_VERSION,
        request=request,
        status="OK",
        response_raw=result.text,
        parsed=parsed,
        latency_ms=result.latency_ms,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        injection=injection,
    )
    return parsed, str(task.id)


def explain_anomaly(
    db: Session,
    *,
    project: MigrationProject | None,
    tenant_id: uuid.UUID,
    rule: dict[str, Any],
    message: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    request = {"rule": rule, "message": message, "details": details}
    if not settings.ai_enabled:
        return {
            "source": "rule_engine",
            "explanation": f"规则「{rule.get('name', rule.get('code', '规则'))}」判定失败：{message}",
            "likely_cause": _guess_cause(rule, details),
            "suggested_fix": _guess_fix(rule),
            "risk": "MEDIUM" if rule.get("severity") == "ERROR" else "LOW",
            "note": "未配置 LLM，以上为由规则元数据生成的确定性解释，不是模型输出。",
        }
    provider = _provider()
    started = time.perf_counter()
    try:
        result = provider.chat(
            prompts.SYSTEM_EXPLAIN,
            prompts.build_explain_user(rule=rule, details=details, message=message),
            max_tokens=500,
            temperature=0.0,
        )
        parsed = _extract_json(result.text)
        jsonschema.validate(parsed, EXPLAIN_SCHEMA)
    except (ProviderError, ValueError, jsonschema.ValidationError) as exc:
        _save_task(
            db,
            project_id=project.id if project else None,
            tenant_id=tenant_id,
            task_type="EXPLAIN_ANOMALY",
            provider=provider.name,
            model=provider.model,
            prompt_version=prompts.EXPLAIN_PROMPT_VERSION,
            request=request,
            status="FAILED",
            error=str(exc),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        raise AiUnavailable(str(exc)) from exc
    _save_task(
        db,
        project_id=project.id if project else None,
        tenant_id=tenant_id,
        task_type="EXPLAIN_ANOMALY",
        provider=provider.name,
        model=result.model,
        prompt_version=prompts.EXPLAIN_PROMPT_VERSION,
        request=request,
        status="OK",
        response_raw=result.text,
        parsed=parsed,
        latency_ms=result.latency_ms,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
    )
    return {"source": "llm", **parsed}


def _guess_cause(rule: dict[str, Any], details: dict[str, Any]) -> str:
    value = details.get("value")
    rtype = rule.get("rule_type")
    if rtype == "regex":
        return f"字段值 {value!r} 不符合要求的格式 {details.get('expected')}"
    if rtype == "range":
        return f"数值 {value!r} 超出允许区间 {details.get('expected')}"
    if rtype == "foreign_key":
        return "目标数据中缺少对应的主记录，可能是关联数据尚未迁移或编码不一致"
    if rtype == "enum":
        return f"取值 {value!r} 不在标准枚举范围内，可能需要枚举映射规则"
    if rtype == "unique":
        return "同一自然键出现多次，可能是重复导入或编码未统一"
    if rtype == "required":
        return "源数据该字段为空，或上游映射/清洗丢失了值"
    return "源数据与目标约束不一致"


def _guess_fix(rule: dict[str, Any]) -> str:
    rtype = rule.get("rule_type")
    mapping = {
        "regex": "为该字段增加格式标准化规则（如 phone_normalize / regex_replace），预览通过后再审批。",
        "range": "核对业务含义与单位，必要时增加数值转换规则或修正源数据。",
        "foreign_key": "先迁移被引用的主数据，或在映射阶段统一编码（normalize_code）。",
        "enum": "补充 enum_map 映射表并重新执行清洗与校验。",
        "unique": "检查重复来源，确认保留策略后在清洗规则中做去重或编码统一。",
        "required": "确认源字段是否选错，或增加默认值规则（需业务确认）。",
    }
    return mapping.get(rtype, "核对源数据与规则配置，修改后重新校验。")


# ---------------------------------------------------------------------------
# v2：评测与语义分析通道（真实 LLM，独立于线上 suggest_field_mapping）
# ---------------------------------------------------------------------------

MAPPING_SCHEMA_V2 = {
    "type": "object",
    "required": ["source_field", "candidates", "decision", "requires_confirmation", "risk_flags", "explanation"],
    "properties": {
        "source_field": {"type": "string"},
        "candidates": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "required": ["target_field", "reason", "confidence"],
                "properties": {
                    "target_field": {"type": "string"},
                    "reason": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "additionalProperties": False,
            },
        },
        "decision": {"type": "string", "enum": ["suggested", "uncertain", "no_match"]},
        "requires_confirmation": {"type": "boolean"},
        "risk_flags": {"type": "array", "items": {"type": "string"}},
        "explanation": {"type": "string"},
    },
    "additionalProperties": False,
}


@dataclass
class MappingAnalysis:
    parsed: dict[str, Any]
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    prompt_version: str
    raw_text: str


def analyze_mapping_v2(
    *,
    source_name: str,
    source_type: str,
    samples: list[Any],
    business_description: str,
    target_schema: str,
    target_fields: list[dict[str, Any]],
    industry_context: str = "",
    null_rate: float | None = None,
    unique_rate: float | None = None,
    value_distribution: list[dict[str, Any]] | None = None,
) -> MappingAnalysis:
    """调用真实模型做字段语义分析。

    与 v1 的区别：输出多候选 + decision + risk_flags，严格 Schema 校验；
    任何失败都向上抛出，由调用方计入 failure，绝不静默降级成"成功"。
    """
    if not settings.ai_enabled:
        raise AiUnavailable("AI Provider 未配置（缺少 API Key 或 provider=heuristic）")
    if _breaker["open_until"] > time.time():
        raise AiUnavailable("AI 熔断中，稍后重试")

    user, _injection = prompts.build_mapping_user_v2(
        source_name=source_name,
        source_type=source_type,
        samples=samples,
        null_rate=null_rate,
        unique_rate=unique_rate,
        value_distribution=value_distribution,
        business_description=business_description,
        target_schema=target_schema,
        target_fields=target_fields,
        industry_context=industry_context,
    )
    try:
        result = _provider().chat(prompts.SYSTEM_MAPPING_V2, user, max_tokens=800, temperature=0.0)
    except ProviderError:
        _breaker["fails"] += 1
        if _breaker["fails"] >= 5:
            _breaker["open_until"] = time.time() + 60
        raise

    _breaker["fails"] = 0
    parsed = _extract_json(result.text)
    jsonschema.validate(parsed, MAPPING_SCHEMA_V2)
    allowed = {f["name"] for f in target_fields}
    for cand in parsed["candidates"]:
        if cand["target_field"] not in allowed:
            raise ValueError(f"模型返回了不存在的目标字段: {cand['target_field']}")
    return MappingAnalysis(
        parsed=parsed,
        model=result.model,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        latency_ms=result.latency_ms,
        prompt_version=prompts.MAPPING_PROMPT_VERSION_V2,
        raw_text=result.text,
    )
