from __future__ import annotations

import re
import time
import uuid
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.errors import ApiError, RuleSandboxError, ValidationRuleError
from app.core.masking import is_pii_field, mask_value
from app.models import (
    FieldMapping,
    SourceRow,
    SourceSchema,
    TargetSchema,
    User,
    ValidationResult,
    ValidationRule,
    ValidationRun,
)
from app.services import audit
from app.services.expression import CompiledExpression
from app.services.pipeline import build_context, load_approved_mappings, load_approved_rules, transform_row
from app.services.transform import TransformContext

IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{2,62}$")

VALIDATION_TYPES = {
    "required": "必填",
    "unique": "唯一",
    "regex": "格式",
    "range": "范围",
    "enum": "枚举",
    "cross_field": "跨字段一致性",
    "foreign_key": "关联完整性",
    "expression": "自定义表达式",
}


def validate_rule_config(rule_type: str, config: dict[str, Any], target_fields: list[str], allowed: set[str]) -> None:
    if rule_type not in VALIDATION_TYPES:
        raise ValidationRuleError(f"未知校验类型 {rule_type}")
    if not target_fields:
        raise ValidationRuleError("至少需要一个目标字段")
    unknown = [f for f in target_fields if f not in allowed]
    if unknown:
        raise ValidationRuleError(f"目标字段不存在: {unknown}")
    if rule_type == "regex":
        pattern = config.get("pattern")
        if not pattern:
            raise ValidationRuleError("regex 规则需要 pattern")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValidationRuleError(f"正则非法: {exc}") from exc
    if rule_type == "range":
        if "min" not in config and "max" not in config:
            raise ValidationRuleError("range 规则至少需要 min 或 max")
        for key in ("min", "max"):
            if key in config:
                try:
                    Decimal(str(config[key]))
                except InvalidOperation as exc:
                    raise ValidationRuleError(f"{key} 必须是数字") from exc
    if rule_type == "enum":
        allowed_values = config.get("allowed")
        if not isinstance(allowed_values, list) or not allowed_values:
            raise ValidationRuleError("enum 规则需要 allowed 列表")
    if rule_type == "cross_field":
        expr = config.get("expression")
        if not isinstance(expr, str) or not expr:
            raise ValidationRuleError("cross_field 需要 expression")
        _compile(expr, allowed)
    if rule_type == "expression":
        expr = config.get("expression")
        if not isinstance(expr, str) or not expr:
            raise ValidationRuleError("expression 需要 expression")
        _compile(expr, allowed)
    if rule_type == "foreign_key":
        ref_table = config.get("ref_table")
        ref_column = config.get("ref_column")
        if not ref_table or not ref_column:
            raise ValidationRuleError("foreign_key 需要 ref_table/ref_column")
        if not IDENT_RE.match(str(ref_table)) or not IDENT_RE.match(str(ref_column)):
            raise ValidationRuleError("ref_table/ref_column 必须是小写字母数字下划线标识符")


def _compile(expr: str, allowed: set[str]) -> CompiledExpression:
    """编译表达式；沙箱拒绝（危险语法/未授权函数）统一转成配置错误，返回 422 而不是 500。"""
    try:
        return CompiledExpression(expr, allowed)
    except RuleSandboxError as exc:
        raise ValidationRuleError(f"表达式未通过沙箱校验: {exc}") from exc


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _detail(field: str, value: Any, expected: str = "") -> dict[str, Any]:
    shown = mask_value(field, value) if is_pii_field(field) else value
    if isinstance(shown, (date, datetime)):
        shown = shown.isoformat()
    if isinstance(shown, Decimal):
        shown = str(shown)
    return {"field": field, "value": shown, "expected": expected}


def _iter_target_rows(db: Session, source_schema: SourceSchema):
    return db.scalars(
        select(SourceRow)
        .where(SourceRow.source_schema_id == source_schema.id, SourceRow.is_empty.is_(False))
        .order_by(SourceRow.row_number)
        .execution_options(yield_per=1000)
    )


def _resolve_source_schema(db: Session, target_schema: TargetSchema) -> SourceSchema:
    mapping_ids = db.scalars(
        select(FieldMapping.source_schema_id).where(
            FieldMapping.target_schema_id == target_schema.id, FieldMapping.status == "APPROVED"
        ).distinct()
    ).all()
    if not mapping_ids:
        raise ApiError("VALIDATION_FAILED", "没有已审批的字段映射，无法校验", 422)
    if len(mapping_ids) > 1:
        raise ApiError(
            "VALIDATION_FAILED",
            "同一目标 Schema 存在多个源 Schema 的已审批映射，请先确认唯一数据源",
            422,
            {"source_schema_ids": [str(i) for i in mapping_ids]},
        )
    schema = db.scalar(
        select(SourceSchema).where(
            SourceSchema.id == mapping_ids[0], SourceSchema.tenant_id == target_schema.tenant_id
        )
    )
    if not schema:
        raise ApiError("NOT_FOUND", "源 Schema 不存在", 404)
    return schema


def _preload_foreign_keys(db: Session, rules: list[ValidationRule]) -> dict[str, set[str]]:
    cache: dict[str, set[str]] = {}
    for rule in rules:
        if rule.rule_type != "foreign_key":
            continue
        table = rule.config.get("ref_table")
        column = rule.config.get("ref_column")
        if not table or not column or not IDENT_RE.match(table) or not IDENT_RE.match(column):
            continue
        key = f"{table}.{column}"
        if key in cache:
            continue
        try:
            rows = db.execute(text(f'SELECT DISTINCT "{column}" FROM "{table}"')).scalars().all()
            cache[key] = {str(v) for v in rows if v is not None}
        except Exception:  # noqa: BLE001 - missing table means every FK fails, not a crash
            db.rollback()
            cache[key] = set()
    return cache


def run_validation(
    db: Session,
    *,
    project_id: uuid.UUID,
    target_schema_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user: User | None = None,
    ip: str | None = None,
    request_id: str | None = None,
) -> ValidationRun:
    started = time.perf_counter()
    target_schema = db.scalar(
        select(TargetSchema).where(TargetSchema.id == target_schema_id, TargetSchema.tenant_id == tenant_id)
    )
    if not target_schema or target_schema.project_id != project_id:
        raise ApiError("NOT_FOUND", "目标 Schema 不存在", 404)
    source_schema = _resolve_source_schema(db, target_schema)
    mappings = load_approved_mappings(db, source_schema.id, target_schema.id)
    required = [f["name"] for f in target_schema.fields if f.get("required")]
    missing_required = [f for f in required if f not in mappings]
    if missing_required:
        raise ApiError(
            "MAPPING_INCOMPLETE",
            "必填字段未映射，无法执行校验",
            422,
            {"unmapped_required": missing_required},
        )

    rules = db.scalars(
        select(ValidationRule)
        .where(ValidationRule.target_schema_id == target_schema.id, ValidationRule.status == "ACTIVE")
        .order_by(ValidationRule.code)
    ).all()
    if not rules:
        raise ApiError("VALIDATION_FAILED", "没有启用的质量规则", 422)

    transform_rules = load_approved_rules(db, target_schema.id)
    ctx = build_context(db, transform_rules, source_schema, target_schema, tenant_id)

    transformed: list[dict[str, Any]] = []
    for row in _iter_target_rows(db, source_schema):
        values, lineage, errors = transform_row(
            row.data or {}, mappings, transform_rules, ctx, target_schema.fields
        )
        transformed.append(
            {
                "row_id": row.id,
                "row_number": row.row_number,
                "values": values,
                "errors": errors,
                "lineage": lineage,
            }
        )

    unique_counts: dict[str, Counter] = {}
    for rule in rules:
        if rule.rule_type == "unique":
            field = rule.target_fields[0]
            unique_counts[str(rule.id)] = Counter(
                str(item["values"].get(field)) for item in transformed if not _is_empty(item["values"].get(field))
            )

    fk_sets = _preload_foreign_keys(db, rules)
    compiled: dict[str, CompiledExpression] = {}
    allowed = {f["name"] for f in target_schema.fields}
    for rule in rules:
        if rule.rule_type in ("cross_field", "expression"):
            compiled[str(rule.id)] = CompiledExpression(rule.config["expression"], allowed)

    run = ValidationRun(
        tenant_id=tenant_id,
        project_id=project_id,
        target_schema_id=target_schema.id,
        source_schema_id=source_schema.id,
        status="RUNNING",
        rows_total=len(transformed),
    )
    db.add(run)
    db.flush()

    results: list[ValidationResult] = []
    passed_rows = 0
    failed_rows = 0
    quarantined_rows = 0
    rule_failure_counter: Counter = Counter()

    for item in transformed:
        row = item["values"]
        row_failed = False
        row_error = False

        for err in item["errors"]:
            results.append(
                ValidationResult(
                    tenant_id=tenant_id,
                    project_id=project_id,
                    run_id=run.id,
                    rule_id=None,
                    rule_version=0,
                    source_row_id=item["row_id"],
                    severity="ERROR",
                    status="FAIL",
                    is_quarantined=True,
                    message=f"转换失败: {err}",
                    details={"field": "", "value": None, "expected": "可转换的源值"},
                )
            )
            row_failed = True
            row_error = True
            rule_failure_counter["TRANSFORM"] += 1

        for rule in rules:
            fields = rule.target_fields
            failure_message: str | None = None
            details: dict[str, Any] = {}

            if rule.rule_type == "required":
                for field in fields:
                    if _is_empty(row.get(field)):
                        failure_message = rule.message_template or f"{field} 不能为空"
                        details = _detail(field, None, "非空")
                        break
            elif rule.rule_type == "unique":
                field = fields[0]
                value = row.get(field)
                if not _is_empty(value) and unique_counts[str(rule.id)][str(value)] > 1:
                    failure_message = rule.message_template or f"{field} 重复: {value}"
                    details = _detail(field, value, "唯一值")
            elif rule.rule_type == "regex":
                pattern = re.compile(rule.config["pattern"])
                for field in fields:
                    value = row.get(field)
                    if _is_empty(value):
                        continue
                    if not pattern.fullmatch(str(value)):
                        failure_message = rule.message_template or f"{field} 格式不合法"
                        details = _detail(field, value, rule.config["pattern"])
                        break
            elif rule.rule_type == "range":
                for field in fields:
                    value = row.get(field)
                    if _is_empty(value):
                        continue
                    try:
                        num = Decimal(str(value))
                    except InvalidOperation:
                        failure_message = f"{field} 不是数字，无法比较范围"
                        details = _detail(field, value, "数字")
                        break
                    lo = rule.config.get("min")
                    hi = rule.config.get("max")
                    if (lo is not None and num < Decimal(str(lo))) or (hi is not None and num > Decimal(str(hi))):
                        failure_message = rule.message_template or f"{field} 超出范围 [{lo}, {hi}]"
                        details = _detail(field, value, f"{lo} ~ {hi}")
                        break
            elif rule.rule_type == "enum":
                allowed_values = {str(v) for v in rule.config["allowed"]}
                for field in fields:
                    value = row.get(field)
                    if _is_empty(value):
                        continue
                    if str(value) not in allowed_values:
                        failure_message = rule.message_template or f"{field} 不在允许枚举内: {value}"
                        details = _detail(field, value, ", ".join(sorted(allowed_values)))
                        break
            elif rule.rule_type == "cross_field":
                # 任一参与字段为空时无法比较：交给 required 规则判定，跨字段规则不误报
                if any(_is_empty(row.get(f)) for f in fields):
                    continue
                try:
                    ok = bool(compiled[str(rule.id)].evaluate({**row}))
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    failure_message = f"跨字段表达式执行失败: {exc}"
                if not ok:
                    failure_message = failure_message or rule.message_template or "跨字段一致性校验失败"
                    details = {"fields": fields, "expression": rule.config["expression"]}
            elif rule.rule_type == "foreign_key":
                key = f"{rule.config['ref_table']}.{rule.config['ref_column']}"
                for field in fields:
                    value = row.get(field)
                    if _is_empty(value):
                        continue
                    if str(value) not in fk_sets.get(key, set()):
                        failure_message = rule.message_template or f"{field}={value} 在 {key} 中不存在"
                        details = _detail(field, value, f"存在于 {key}")
                        break
            elif rule.rule_type == "expression":
                try:
                    ok = bool(compiled[str(rule.id)].evaluate({**row}))
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    failure_message = f"表达式执行失败: {exc}"
                if not ok:
                    failure_message = failure_message or rule.message_template or "自定义校验失败"
                    details = {"expression": rule.config["expression"]}

            if failure_message:
                results.append(
                    ValidationResult(
                        tenant_id=tenant_id,
                        project_id=project_id,
                        run_id=run.id,
                        rule_id=rule.id,
                        rule_version=rule.version,
                        source_row_id=item["row_id"],
                        severity=rule.severity,
                        status="FAIL",
                        is_quarantined=rule.severity == "ERROR",
                        message=failure_message,
                        details=details,
                    )
                )
                rule_failure_counter[rule.code] += 1
                row_failed = True
                row_error = row_error or rule.severity == "ERROR"

        if row_error:
            quarantined_rows += 1
        if row_failed:
            failed_rows += 1
        else:
            passed_rows += 1

    for chunk_start in range(0, len(results), 1000):
        db.add_all(results[chunk_start : chunk_start + 1000])
        db.flush()

    duration_ms = int((time.perf_counter() - started) * 1000)
    run.status = "COMPLETED"
    run.rows_passed = passed_rows
    run.rows_failed = failed_rows
    run.rows_quarantined = quarantined_rows
    run.duration_ms = duration_ms
    run.summary = {
        "rows_total": len(transformed),
        "rows_passed": passed_rows,
        "rows_failed": failed_rows,
        "rows_quarantined": quarantined_rows,
        "rules_evaluated": len(rules),
        "failures_by_rule": dict(rule_failure_counter),
        "by_severity": {
            "ERROR": sum(1 for r in results if r.severity == "ERROR"),
            "WARNING": sum(1 for r in results if r.severity == "WARNING"),
            "INFO": sum(1 for r in results if r.severity == "INFO"),
        },
    }
    db.flush()
    audit.log(
        db,
        tenant_id=tenant_id,
        project_id=project_id,
        action="validation.completed",
        entity_type="validation_run",
        entity_id=str(run.id),
        actor=user,
        detail={
            "target_schema": target_schema.name,
            "rows": len(transformed),
            "quarantined": quarantined_rows,
            "duration_ms": duration_ms,
        },
        ip=ip,
        request_id=request_id,
    )
    return run


def latest_run(db: Session, project_id: uuid.UUID, target_schema_id: uuid.UUID) -> ValidationRun | None:
    return db.scalar(
        select(ValidationRun)
        .where(ValidationRun.project_id == project_id, ValidationRun.target_schema_id == target_schema_id)
        .order_by(ValidationRun.created_at.desc())
        .limit(1)
    )


def unresolved_quarantine_count(db: Session, run_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count(ValidationResult.id)).where(
                ValidationResult.run_id == run_id,
                ValidationResult.is_quarantined.is_(True),
                ValidationResult.status == "FAIL",
            )
        )
        or 0
    )


def quarantined_row_ids(db: Session, run_id: uuid.UUID) -> set[uuid.UUID]:
    return set(
        db.scalars(
            select(ValidationResult.source_row_id)
            .where(ValidationResult.run_id == run_id, ValidationResult.is_quarantined.is_(True))
            .distinct()
        ).all()
    )
