from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ValidationRuleError
from app.models import FieldMapping, SourceRow, SourceSchema, TargetSchema, TransformationRule
from app.services.transform import TransformContext, TransformError, run_chain


def load_approved_mappings(db: Session, source_schema_id: uuid.UUID, target_schema_id: uuid.UUID) -> dict[str, FieldMapping]:
    rows = db.scalars(
        select(FieldMapping).where(
            FieldMapping.source_schema_id == source_schema_id,
            FieldMapping.target_schema_id == target_schema_id,
            FieldMapping.status == "APPROVED",
        )
    )
    return {m.target_field: m for m in rows if m.source_field}


def load_approved_rules(db: Session, target_schema_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    rules = db.scalars(
        select(TransformationRule)
        .where(TransformationRule.target_schema_id == target_schema_id, TransformationRule.status == "APPROVED")
        .order_by(TransformationRule.target_field, TransformationRule.priority, TransformationRule.created_at)
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in rules:
        grouped.setdefault(r.target_field, []).append(
            {
                "id": str(r.id),
                "rule_type": r.rule_type,
                "config": r.config,
                "version": r.version,
                "priority": r.priority,
                "name": r.name,
            }
        )
    return grouped


def load_lookups(db: Session, rules: dict[str, list[dict[str, Any]]], tenant_id: uuid.UUID) -> dict[str, dict[str, str]]:
    datasets: dict[str, tuple[str, str, str]] = {}
    for chain in rules.values():
        for rule in chain:
            if rule["rule_type"] != "lookup":
                continue
            cfg = rule["config"]
            dataset = str(cfg.get("dataset", ""))
            if not dataset:
                continue
            try:
                uuid.UUID(dataset)
            except ValueError:
                continue
            datasets[dataset] = (dataset, cfg.get("key_field", ""), cfg.get("value_field", ""))

    lookups: dict[str, dict[str, str]] = {}
    for dataset_id, (_ds, key_field, value_field) in datasets.items():
        schema = db.scalar(
            select(SourceSchema).where(
                SourceSchema.id == uuid.UUID(dataset_id), SourceSchema.tenant_id == tenant_id
            )
        )
        if not schema:
            continue
        mapping: dict[str, str] = {}
        rows = db.scalars(
            select(SourceRow)
            .where(SourceRow.source_schema_id == schema.id, SourceRow.is_empty.is_(False))
            .execution_options(yield_per=2000)
        )
        for row in rows:
            data = row.data or {}
            key = data.get(key_field)
            value = data.get(value_field)
            if key not in (None, "") and value not in (None, ""):
                mapping[str(key).strip()] = str(value).strip()
        lookups[dataset_id] = mapping
    return lookups


def build_context(
    db: Session,
    rules: dict[str, list[dict[str, Any]]],
    source_schema: SourceSchema,
    target_schema: TargetSchema,
    tenant_id: uuid.UUID,
) -> TransformContext:
    allowed = {f["name"] for f in (source_schema.fields or [])}
    return TransformContext(lookups=load_lookups(db, rules, tenant_id), allowed_fields=allowed)


def coerce_value(field: dict[str, Any], value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return None
    if isinstance(value, str):
        from app.services.parsing import expand_quantity

        value = expand_quantity(value)
    ftype = field.get("type", "string")
    name = field.get("name", "")
    max_length = field.get("max_length")
    if ftype in ("string", "phone", "email"):
        text = str(value)
        if max_length and len(text) > max_length:
            raise TransformError(f"{name} 长度 {len(text)} 超过上限 {max_length}")
        return text
    if ftype == "integer":
        if isinstance(value, bool):
            return int(value)
        try:
            return int(Decimal(str(value)))
        except (InvalidOperation, ValueError) as exc:
            raise TransformError(f"{name} 不是合法整数: {str(value)[:40]}") from exc
    if ftype == "decimal":
        try:
            d = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise TransformError(f"{name} 不是合法金额: {str(value)[:40]}") from exc
        scale = int(field.get("scale", 2))
        return d.quantize(Decimal(1).scaleb(-scale))
    if ftype == "date":
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    if ftype == "datetime":
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime.combine(value, datetime.min.time())
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    if ftype == "boolean":
        return bool(value)
    return value


def transform_row(
    data: dict[str, Any],
    mappings: dict[str, FieldMapping],
    rules: dict[str, list[dict[str, Any]]],
    ctx: TransformContext,
    target_fields: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    values: dict[str, Any] = {}
    lineage_rules: list[dict[str, Any]] = []
    errors: list[str] = []
    for field in target_fields:
        name = field["name"]
        mapping = mappings.get(name)
        raw = data.get(mapping.source_field) if mapping and mapping.source_field else None
        chain = rules.get(name, [])
        try:
            current, applied = run_chain(raw, chain, data, ctx)
        except (TransformError, Exception) as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
            values[name] = None
            continue
        lineage_rules.extend({"target_field": name, **a} for a in applied)
        try:
            values[name] = coerce_value(field, current)
        except (TransformError, ValueError) as exc:
            errors.append(f"{name}: {exc}")
            values[name] = None
    return values, lineage_rules, errors
