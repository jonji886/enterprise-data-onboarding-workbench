from __future__ import annotations

import difflib
import re
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ApiError
from app.models import FieldMapping, MigrationProject, SourceSchema, TargetSchema, User
from app.services import audit

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SPLIT = re.compile(r"[_\-\s./]+")


def normalize(name: str) -> str:
    text = (name or "").strip().lower()
    text = _CAMEL.sub("_", text)
    text = _SPLIT.sub("_", text)
    text = re.sub(r"[^0-9a-z\u4e00-\u9fff_]", "", text)
    return text.strip("_")


def tokens(name: str) -> set[str]:
    parts = set()
    for part in normalize(name).split("_"):
        if part:
            parts.add(part)
    return parts


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta, tb = tokens(a), tokens(b)
    jaccard = len(ta & tb) / len(ta | tb) if (ta | tb) else 0.0
    # 包含关系要按覆盖率加权：``是否主联系人`` 与 ``主联系人`` 的匹配应强于与 ``联系人``
    containment = 0.0
    if (na in nb or nb in na) and min(len(na), len(nb)) >= 3:
        containment = 0.85 + 0.15 * (min(len(na), len(nb)) / max(len(na), len(nb)))
    return round(max(seq, jaccard, containment), 4)


TYPE_COMPAT = {
    ("string", "string"): 1.0,
    ("enum", "string"): 1.0,
    ("string", "phone"): 0.8,
    ("phone", "phone"): 1.0,
    ("phone", "string"): 1.0,
    ("string", "email"): 0.8,
    ("email", "email"): 1.0,
    ("email", "string"): 1.0,
    ("integer", "integer"): 1.0,
    ("integer", "decimal"): 0.95,
    ("integer", "string"): 2.0,
    ("decimal", "decimal"): 1.0,
    ("decimal", "string"): 2.0,
    ("decimal", "integer"): 0.7,
    ("date", "date"): 1.0,
    ("date", "datetime"): 0.95,
    ("date", "string"): 2.0,
    ("datetime", "datetime"): 1.0,
    ("datetime", "date"): 0.85,
    ("datetime", "string"): 2.0,
    ("boolean", "boolean"): 1.0,
    ("boolean", "string"): 2.0,
    ("enum", "enum"): 1.0,
    # 枚举列常承载布尔/日期/电话语义（如「是否主联系人」只有 是/否/Y/N）
    ("enum", "boolean"): 0.9,
    ("string", "boolean"): 0.85,
    ("enum", "date"): 0.9,
    ("enum", "phone"): 0.9,
    ("enum", "email"): 0.9,
    ("enum", "decimal"): 0.9,
    ("enum", "integer"): 0.9,
}

BOOL_VALUES = {"true", "false", "yes", "no", "y", "n", "是", "否", "1", "0", "t", "f"}


@dataclass
class Candidate:
    target_field: str
    score: float
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"target_field": self.target_field, "score": round(self.score, 3), "reason": self.reason}


def type_factor(source_type: str, target_type: str) -> tuple[float, str]:
    factor = TYPE_COMPAT.get((source_type, target_type))
    if factor is None:
        return 0.75, "类型不完全兼容"
    if factor >= 2.0:
        return 0.9, "源为结构化类型、目标为文本，可无损转字符串"
    if factor < 1.0:
        return factor, "类型需要转换"
    return 1.0, ""


def score_field(
    source_field: dict[str, Any],
    target_field: dict[str, Any],
    synonyms: dict[str, list[str]],
    business_context: str = "",
) -> Candidate | None:
    name = source_field.get("name", "")
    tname = target_field["name"]
    aliases = [tname, target_field.get("name", "")] + list(target_field.get("aliases") or []) + list(
        synonyms.get(tname, [])
    )
    best = 0.0
    best_alias = ""
    for alias in aliases:
        if not alias:
            continue
        s = similarity(name, str(alias))
        if s > best:
            best, best_alias = s, str(alias)

    if best >= 0.999:
        reason = f"字段名与目标字段「{best_alias}」标准化后完全一致"
    elif best >= 0.85:
        reason = f"字段名与目标字段「{best_alias}」高度相似（{best:.2f}）"
    elif best >= 0.6:
        reason = f"字段名与目标字段「{best_alias}」存在部分语义重合（{best:.2f}）"
    else:
        reason = ""

    src_type = source_field.get("inferred_type", "string")
    raw_samples = [str(x).strip().lower() for x in (source_field.get("samples") or []) if str(x).strip()]
    if src_type in ("string", "enum") and raw_samples and set(raw_samples) <= BOOL_VALUES:
        # 值语义优先于列名推断：全是 是/否/Y/N 就该按布尔比较兼容性
        src_type = "boolean"
    tf, type_note = type_factor(src_type, target_field.get("type", "string"))
    score = best * tf
    if type_note and best >= 0.6:
        reason = f"{reason}；{type_note}"

    samples = [str(s) for s in (source_field.get("samples") or []) if s not in (None, "")]
    if samples and target_field.get("enum"):
        hits = sum(1 for s in samples if s in target_field["enum"])
        if hits:
            score = min(1.0, score + 0.05)
            reason = f"{reason}；样例值命中目标枚举（{hits}/{len(samples)}）"
    if not reason:
        return None
    return Candidate(tname, min(score, 1.0), reason)


def rank_candidates(
    source_field: dict[str, Any],
    target_fields: list[dict[str, Any]],
    synonyms: dict[str, list[str]],
    business_context: str = "",
) -> list[Candidate]:
    scored = []
    for target in target_fields:
        cand = score_field(source_field, target, synonyms, business_context)
        if cand and cand.score > 0.35:
            scored.append(cand)
    scored.sort(key=lambda c: c.score, reverse=True)
    return scored


def assert_target_uniqueness(db: Session, records: list[FieldMapping]) -> None:
    """同一目标字段只允许一条 APPROVED 映射。

    否则清洗链路会把两个源字段先后写进同一列，后写的覆盖先写的（真实踩过的坑：
    「是否主联系人」被建议到 contact_name，与「联系人姓名」同时审批通过，
    导致 16 行联系人姓名变成布尔值/空值）。
    """
    if not records:
        return
    incoming = {r.id for r in records}
    conflicts: dict[tuple[uuid.UUID, str], list[str]] = {}
    for record in records:
        key = (record.target_schema_id, record.target_field)
        conflicts.setdefault(key, []).append(record.source_field or "(常量)")
    existing = db.scalars(
        select(FieldMapping).where(
            FieldMapping.status == "APPROVED",
            FieldMapping.target_schema_id.in_({r.target_schema_id for r in records}),
        )
    ).all()
    for record in existing:
        if record.id in incoming:
            continue
        key = (record.target_schema_id, record.target_field)
        if key in conflicts:
            conflicts[key].append(record.source_field or "(常量)")

    duplicated = {k: v for k, v in conflicts.items() if len(v) > 1}
    if duplicated:
        detail = [
            {"target_field": field, "source_fields": sorted(set(srcs))} for (_, field), srcs in duplicated.items()
        ]
        raise ApiError(
            "MAPPING_CONFLICT",
            "同一目标字段存在多个待审批映射，请先人工决策保留一个",
            409,
            {"conflicts": detail},
        )


def _existing(db: Session, source_schema_id: uuid.UUID, target_schema_id: uuid.UUID) -> list[FieldMapping]:
    return list(
        db.scalars(
            select(FieldMapping).where(
                FieldMapping.source_schema_id == source_schema_id,
                FieldMapping.target_schema_id == target_schema_id,
            )
        )
    )


def suggest_mappings(
    db: Session,
    *,
    source_schema_id: uuid.UUID,
    target_schema_id: uuid.UUID,
    tenant_id: uuid.UUID,
    use_ai: bool,
    business_context: str = "",
    user: User | None = None,
    ip: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    from app.adapters import get_spec
    from app.ai import service as ai_service

    source = db.scalar(
        select(SourceSchema).where(SourceSchema.id == source_schema_id, SourceSchema.tenant_id == tenant_id)
    )
    target = db.scalar(
        select(TargetSchema).where(TargetSchema.id == target_schema_id, TargetSchema.tenant_id == tenant_id)
    )
    if not source or not target:
        raise ApiError("NOT_FOUND", "Schema 不存在", 404)
    if source.project_id != target.project_id:
        raise ApiError("VALIDATION_FAILED", "源与目标不属于同一项目", 422)

    project = db.get(MigrationProject, source.project_id)
    spec = get_spec(target.industry, target.entity)
    synonyms = spec.aliases

    existing = {(m.source_field, m.target_field): m for m in _existing(db, source.id, target.id)}
    approved_targets = {m.target_field for m in existing.values() if m.status == "APPROVED"}
    ai_status = "DISABLED"
    ai_error = None
    ai_used = 0

    proposals: list[dict[str, Any]] = []
    used_targets: dict[str, list[str]] = {}

    for field in source.fields:
        ranked = rank_candidates(field, target.fields, synonyms, business_context or project.business_context if project else "")
        top = ranked[0] if ranked else None
        ai_result = None
        ai_task_id = None
        method = "NAME_MATCH"
        if use_ai and settings.ai_enabled and top is not None:
            try:
                ai_result, ai_task_id = ai_service.suggest_field_mapping(
                    db,
                    project=project,
                    tenant_id=tenant_id,
                    source_field=field,
                    candidates=[c.as_dict() for c in ranked[:5]],
                    target_spec=spec,
                    business_context=business_context or (project.business_context if project else ""),
                )
                ai_status = "OK"
                ai_used += 1
            except ai_service.AiUnavailable as exc:
                ai_status = "FAILED" if ai_status != "OK" else "PARTIAL"
                ai_error = str(exc)
            except Exception as exc:  # noqa: BLE001
                ai_status = "FAILED"
                ai_error = str(exc)

        target_name = None
        confidence = Decimal("0")
        business_meaning = ""
        reason = ""
        requires_confirmation = True

        if ai_result:
            candidate_names = {c["target_field"] for c in ranked}
            suggested = ai_result.get("suggested_target_field")
            if suggested and suggested not in candidate_names:
                ai_status = "PARTIAL"
                ai_error = (ai_error or "") + f" AI 返回了不存在的目标字段 {suggested}，已替换为规则基线。"
                ai_result = None
            else:
                target_name = suggested
                try:
                    confidence = Decimal(str(round(float(ai_result.get("confidence") or 0), 3)))
                except (TypeError, ValueError):
                    confidence = Decimal("0")
                business_meaning = ai_result.get("business_meaning", "")
                reason = ai_result.get("reason", "")
                requires_confirmation = bool(ai_result.get("requires_confirmation", True))
                method = "AI"

        if not ai_result:
            if top:
                target_name = top.target_field
                confidence = Decimal(str(round(top.score, 3)))
                reason = top.reason
                if top.score < 0.6:
                    requires_confirmation = True
            else:
                confidence = Decimal("0")

        if target_name is None:
            continue
        if target_name in approved_targets:
            continue
        used_targets.setdefault(target_name, []).append(field["name"])

        proposals.append(
            {
                "source_field": field["name"],
                "target_field": target_name,
                "confidence": confidence,
                "business_meaning": business_meaning,
                "reason": reason,
                "method": method,
                "ai_task_id": ai_task_id,
                "requires_confirmation": requires_confirmation,
            }
        )

    # conflicts: multiple source fields competing for one target
    for target_name, srcs in used_targets.items():
        if len(srcs) > 1:
            for p in proposals:
                if p["target_field"] == target_name:
                    p["requires_confirmation"] = True
                    p["reason"] = f"{p['reason']}；多个源字段竞争同一目标（{', '.join(srcs)}），需人工决策"

    saved: list[FieldMapping] = []
    for p in proposals:
        key = (p["source_field"], p["target_field"])
        current = existing.get(key)
        confidence = p["confidence"] if p["confidence"] <= 1 else Decimal("1")
        if confidence < Decimal("0"):
            confidence = Decimal("0")
        low = confidence < Decimal(str(settings.ai_confidence_threshold))
        needs_review = low or (p["requires_confirmation"] and confidence < Decimal("0.9"))
        status = "NEEDS_REVIEW" if needs_review else "SUGGESTED"
        if current and current.status in ("APPROVED", "REJECTED"):
            continue
        if current:
            current.confidence = confidence
            current.reason = p["reason"][:2000]
            current.business_meaning = p["business_meaning"][:500]
            current.method = p["method"]
            current.status = status
            current.requires_confirmation = p["requires_confirmation"]
            current.ai_task_id = uuid.UUID(p["ai_task_id"]) if p["ai_task_id"] else None
            saved.append(current)
        else:
            record = FieldMapping(
                tenant_id=tenant_id,
                project_id=source.project_id,
                source_schema_id=source.id,
                target_schema_id=target.id,
                source_field=p["source_field"],
                target_field=p["target_field"],
                status=status,
                method=p["method"],
                confidence=confidence,
                business_meaning=p["business_meaning"][:500],
                reason=p["reason"][:2000],
                requires_confirmation=p["requires_confirmation"],
                ai_task_id=uuid.UUID(p["ai_task_id"]) if p["ai_task_id"] else None,
            )
            db.add(record)
            saved.append(record)
    db.flush()
    audit.log(
        db,
        tenant_id=tenant_id,
        project_id=source.project_id,
        action="mapping.suggested",
        entity_type="target_schema",
        entity_id=str(target.id),
        actor=user,
        detail={"proposals": len(saved), "use_ai": use_ai, "ai_status": ai_status},
        ip=ip,
        request_id=request_id,
    )
    return {"ai_status": ai_status, "ai_error": ai_error, "ai_fields": ai_used, "mappings": saved}


def coverage(db: Session, source_schema_id: uuid.UUID, target_schema_id: uuid.UUID, tenant_id: uuid.UUID) -> dict[str, Any]:
    target = db.scalar(
        select(TargetSchema).where(TargetSchema.id == target_schema_id, TargetSchema.tenant_id == tenant_id)
    )
    if not target:
        raise ApiError("NOT_FOUND", "目标 Schema 不存在", 404)
    mappings = _existing(db, source_schema_id, target_schema_id)
    approved = {m.target_field for m in mappings if m.status == "APPROVED"}
    required = [f["name"] for f in target.fields if f.get("required")]
    return {
        "target_fields": len(target.fields),
        "mapped": len(approved),
        "required": required,
        "missing_required": [f for f in required if f not in approved],
        "pending": len([m for m in mappings if m.status in ("PENDING", "SUGGESTED", "NEEDS_REVIEW")]),
        "rejected": len([m for m in mappings if m.status == "REJECTED"]),
        "ready": all(f in approved for f in required),
    }
