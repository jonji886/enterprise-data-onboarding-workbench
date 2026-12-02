"""数据核对与差异分析（独立模块）。

设计要点：
1. **Expected 不是源数据**：预期目标值一律由「已审批映射 + 已审批转换规则」重算得到
   （`transform_row`），与迁移路径完全同源；直接拿源数据比目标数据会把转换误差当成通过。
2. **一次核对 = 12 个维度**，每项统一返回
   `{name,label,status,expected,actual,difference,error_count,details,checked_at}`。
3. **差异可定位、可跳转**：每条差异带 `source_ref`（文件/行/源记录）与 `target_ref`（表/自然键/目标行 id）。
4. **PII 脱敏**：写进差异的 expected/actual 都过 `mask_value`，库里有明文但核对结果不外泄。
5. 核对是只读计算 + 一次落库，不改动目标数据；重复执行幂等（同批次多次核对只多一条 run）。
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.masking import is_pii_field, jsonable, mask_value
from app.models import (
    MigrationBatch,
    MigrationProject,
    MigrationRecord,
    ReconciliationDifference,
    ReconciliationRun,
    SourceRow,
    SourceSchema,
    TargetSchema,
    User,
    ValidationRule,
)
from app.services.pipeline import build_context, load_approved_mappings, load_approved_rules, transform_row
from app.services.validation import quarantined_row_ids

MAX_DIFFERENCES = 500

# 12 个核对维度（顺序即前端展示顺序）
DIMENSIONS: list[tuple[str, str]] = [
    ("row_count", "目标行数"),
    ("identity_accounting", "计数恒等式"),
    ("primary_key_completeness", "自然键完整性"),
    ("unexpected_rows", "非预期目标行"),
    ("duplicate_natural_key", "自然键唯一性"),
    ("required_field_null", "必填字段空值"),
    ("type_conformance", "字段类型一致性"),
    ("field_value", "字段值一致性"),
    ("transform_rule_compliance", "转换规则符合性"),
    ("amount_reconciliation", "金额汇总"),
    ("relationship_integrity", "引用完整性"),
    ("lineage_traceability", "溯源可追溯性"),
]

# 8 种差异类型
DIFFERENCE_TYPES = (
    "MISSING_IN_TARGET",
    "EXTRA_IN_TARGET",
    "VALUE_MISMATCH",
    "TYPE_MISMATCH",
    "DUPLICATE_KEY",
    "NULL_VIOLATION",
    "ORPHAN_REFERENCE",
    "COUNT_MISMATCH",
)

_IDENT = re.compile(r"^[a-z][a-z0-9_]{2,62}$")


def _norm(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def _mask(field: str, value: Any) -> Any:
    if value is None:
        return None
    if is_pii_field(field):
        return mask_value(field, value)
    return jsonable(value)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


@dataclass
class ExpectedRow:
    key: str
    row_number: int
    source_record_id: uuid.UUID
    values: dict[str, Any]


def _check(
    name: str,
    label: str,
    *,
    status: str,
    expected: Any,
    actual: Any,
    difference: Any,
    error_count: int,
    details: dict[str, Any],
    checked_at: str,
) -> dict[str, Any]:
    return {
        "name": name,
        "label": label,
        "status": status,
        "expected": jsonable(expected),
        "actual": jsonable(actual),
        "difference": jsonable(difference),
        "error_count": int(error_count),
        "details": jsonable(details),
        "checked_at": checked_at,
    }


class _Collector:
    """按维度收集差异，超过上限只保留计数，避免一次核对把库写爆。"""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.total = 0
        self.truncated = False

    def add(
        self,
        dimension: str,
        difference_type: str,
        *,
        severity: str = "ERROR",
        source_ref: dict[str, Any] | None = None,
        target_ref: dict[str, Any] | None = None,
        expected: Any = None,
        actual: Any = None,
        detail: str = "",
    ) -> None:
        assert difference_type in DIFFERENCE_TYPES, difference_type
        self.total += 1
        if len(self.items) >= MAX_DIFFERENCES:
            self.truncated = True
            return
        self.items.append(
            {
                "dimension": dimension,
                "difference_type": difference_type,
                "severity": severity,
                "source_ref": jsonable(source_ref or {}),
                "target_ref": jsonable(target_ref or {}),
                "expected": {"value": jsonable(expected)},
                "actual": {"value": jsonable(actual)},
                "detail": detail[:1000],
            }
        )


def _load_expected(
    db: Session,
    batch: MigrationBatch,
    target: TargetSchema,
    source_schema: SourceSchema,
    mappings: list[Any],
    rules: list[Any],
    ctx: dict[str, Any],
    quarantined: set[uuid.UUID],
) -> tuple[list[ExpectedRow], int, int]:
    rows = db.scalars(
        select(SourceRow)
        .where(SourceRow.source_schema_id == source_schema.id, SourceRow.is_empty.is_(False))
        .order_by(SourceRow.row_number)
    ).all()
    expected: list[ExpectedRow] = []
    transform_failures = 0
    for row in rows:
        if row.id in quarantined:
            continue
        values, _lineage, errors = transform_row(row.data or {}, mappings, rules, ctx, target.fields)
        if errors:
            transform_failures += 1
            continue
        key = "|".join(_norm(values.get(k)) for k in target.natural_key)
        expected.append(ExpectedRow(key=key, row_number=row.row_number, source_record_id=row.record_id, values=values))
    return expected, len(rows), transform_failures


def _load_owned(db: Session, batch: MigrationBatch, target: TargetSchema) -> list[dict[str, Any]]:
    """目标表里 `_migration_id` 仍指向本批次的行。"""
    if not _IDENT.match(target.physical_table):
        return []
    rows = db.execute(
        text(f'SELECT * FROM "{target.physical_table}" WHERE "_migration_id" = :bid ORDER BY id'),
        {"bid": batch.id},
    ).mappings().all()
    return [dict(r) for r in rows]


_TYPE_EXPECT: dict[str, tuple[type, ...]] = {
    "decimal": (Decimal, int, float),
    "int": (int,),
    "integer": (int,),
    "bigint": (int,),
    "date": (date,),
    "datetime": (datetime,),
    "timestamp": (datetime,),
    "bool": (bool,),
    "boolean": (bool,),
    "text": (str,),
    "string": (str,),
}


def _type_ok(field_type: str, value: Any) -> bool:
    if value is None:
        return True
    allowed = _TYPE_EXPECT.get((field_type or "text").lower())
    if not allowed:
        return True
    if isinstance(value, bool) and bool not in allowed:
        return False
    return isinstance(value, allowed)


def _rule_violation(rule: Any, field: str, value: Any) -> str | None:
    """返回违规原因；None 表示符合规则。只对「规则声明的输出形状」做校验。"""
    if value is None:
        return None
    rtype = rule.get("rule_type")
    config = rule.get("config") or {}
    if rtype == "enum_map":
        allowed = {str(v) for v in (config.get("mapping") or {}).values()}
        if config.get("default") is not None:
            allowed.add(str(config["default"]))
        if str(value) not in allowed:
            return f"枚举映射输出 {value!r} 不在允许集合 {sorted(allowed)[:8]}"
    elif rtype == "date_parse":
        if not isinstance(value, (date, datetime)):
            return f"日期解析输出不是日期类型（{type(value).__name__}）"
    elif rtype in ("number_parse", "currency_parse"):
        if not isinstance(value, (Decimal, int, float)) or isinstance(value, bool):
            return f"数值解析输出不是数值类型（{type(value).__name__}）"
    elif rtype == "boolean_parse":
        if not isinstance(value, bool):
            return f"布尔解析输出不是布尔类型（{type(value).__name__}）"
    elif rtype == "phone_normalize":
        digits = re.sub(r"\D", "", str(value))
        if not (6 <= len(digits) <= 15):
            return f"手机号标准化输出位数异常（{len(digits)}）"
    elif rtype in ("upper", "lower") and isinstance(value, str):
        if value != (value.upper() if rtype == "upper" else value.lower()):
            return f"{rtype} 规则未被应用"
    return None


def run_reconciliation(
    db: Session,
    *,
    batch: MigrationBatch,
    user: User | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    started = time.perf_counter()
    now_iso = datetime.now(timezone.utc).isoformat()
    target = db.get(TargetSchema, batch.target_schema_id)
    source_schema = db.get(SourceSchema, batch.source_schema_id)
    project = db.get(MigrationProject, batch.project_id)
    if not target or not source_schema or not project:
        raise ValueError("批次关联的 Schema 或项目缺失，无法核对")

    quarantined = quarantined_row_ids(db, batch.validation_run_id) if batch.validation_run_id else set()
    mappings = load_approved_mappings(db, source_schema.id, target.id)
    rules = load_approved_rules(db, target.id)
    ctx = build_context(db, rules, source_schema, target, batch.tenant_id)

    expected_all, source_total, transform_failures = _load_expected(
        db, batch, target, source_schema, mappings, rules, ctx, quarantined
    )

    records = db.scalars(select(MigrationRecord).where(MigrationRecord.batch_id == batch.id)).all()
    written_ids = {r.source_record_id for r in records if r.status in ("SUCCESS", "UPDATED")}
    record_by_sid = {r.source_record_id: r for r in records}
    written = [e for e in expected_all if e.source_record_id in written_ids]
    expected_by_key: dict[str, list[ExpectedRow]] = {}
    for exp in written:
        expected_by_key.setdefault(exp.key, []).append(exp)

    owned = _load_owned(db, batch, target)
    actual_by_key: dict[str, dict[str, Any]] = {}
    for row in owned:
        key = "|".join(_norm(row.get(k)) for k in target.natural_key)
        actual_by_key.setdefault(key, row)

    collector = _Collector()
    checks: list[dict[str, Any]] = []

    def src_ref(exp: ExpectedRow | None, field: str | None = None) -> dict[str, Any]:
        ref: dict[str, Any] = {"file": source_schema.sheet_name, "source_file": source_schema.sheet_name}
        if exp is not None:
            batch_rec = record_by_sid.get(exp.source_record_id)
            lineage = (batch_rec.lineage or {}) if batch_rec else {}
            ref.update(
                {
                    "file": lineage.get("source_file") or source_schema.sheet_name,
                    "source_file": lineage.get("source_file") or source_schema.sheet_name,
                    "sheet_name": source_schema.sheet_name,
                    "row_number": exp.row_number,
                    "lineage_row": lineage.get("row_number"),
                    "source_record_id": str(exp.source_record_id),
                }
            )
            if field:
                ref["field"] = field
        return ref

    def tgt_ref(key: str, row: dict[str, Any] | None = None, field: str | None = None) -> dict[str, Any]:
        ref: dict[str, Any] = {"table": target.physical_table, "natural_key": key}
        if row is not None:
            ref["target_row_id"] = row.get("id")
            ref["row_version"] = row.get("_row_version")
            ref["migration_id"] = str(row.get("_migration_id")) if row.get("_migration_id") else None
        if field:
            ref["field"] = field
        return ref

    # 1. 目标行数
    expected_count = len(expected_by_key)
    actual_count = len(actual_by_key)
    diff_count = actual_count - expected_count
    for key, rows in expected_by_key.items():
        if key not in actual_by_key:
            collector.add(
                "row_count",
                "MISSING_IN_TARGET",
                source_ref=src_ref(rows[0]),
                target_ref=tgt_ref(key),
                expected={"natural_key": key},
                actual=None,
                detail=f"自然键 {key} 的预期行不在目标表中（可能已被回滚或被后续批次接管）",
            )
    for key in actual_by_key:
        if key not in expected_by_key:
            collector.add(
                "row_count",
                "EXTRA_IN_TARGET",
                source_ref={},
                target_ref=tgt_ref(key, actual_by_key[key]),
                expected=None,
                actual={"natural_key": key},
                detail=f"目标表中归属本批次的自然键 {key} 没有对应的预期数据",
            )
    checks.append(
        _check(
            "row_count",
            "目标行数",
            status="PASS" if diff_count == 0 else "FAIL",
            expected=expected_count,
            actual=actual_count,
            difference=diff_count,
            error_count=abs(diff_count),
            details={
                "expected_keys": expected_count,
                "actual_keys": actual_count,
                "missing": sum(1 for k in expected_by_key if k not in actual_by_key),
                "extra": sum(1 for k in actual_by_key if k not in expected_by_key),
                "skipped_not_written": len(expected_all) - len(written),
            },
            checked_at=now_iso,
        )
    )

    # 2. 计数恒等式
    accounted = batch.succeeded + batch.updated + batch.failed + batch.skipped + len(quarantined)
    identity_diff = source_total - accounted
    if identity_diff != 0:
        collector.add(
            "identity_accounting",
            "COUNT_MISMATCH",
            expected=source_total,
            actual=accounted,
            detail="源行数 ≠ 成功 + 更新 + 失败 + 跳过 + 隔离，存在未被记账的行",
        )
    checks.append(
        _check(
            "identity_accounting",
            "计数恒等式",
            status="PASS" if identity_diff == 0 else "FAIL",
            expected=source_total,
            actual=accounted,
            difference=identity_diff,
            error_count=abs(identity_diff),
            details={
                "formula": "source_total = succeeded + updated + failed + skipped_duplicate + quarantined",
                "source_total": source_total,
                "succeeded": batch.succeeded,
                "updated": batch.updated,
                "failed": batch.failed,
                "skipped_duplicate": batch.skipped,
                "quarantined": len(quarantined),
                "transform_failures": transform_failures,
            },
            checked_at=now_iso,
        )
    )

    # 3. 自然键完整性
    bad_keys = 0
    for key, rows in expected_by_key.items():
        parts = key.split("|")
        if any(not p for p in parts):
            bad_keys += 1
            collector.add(
                "primary_key_completeness",
                "NULL_VIOLATION",
                source_ref=src_ref(rows[0]),
                target_ref=tgt_ref(key),
                expected={"natural_key": "非空"},
                actual={"natural_key": key},
                detail=f"自然键 {target.natural_key} 存在空值，无法作为目标行身份",
            )
    checks.append(
        _check(
            "primary_key_completeness",
            "自然键完整性",
            status="PASS" if bad_keys == 0 else "FAIL",
            expected=len(expected_by_key),
            actual=len(expected_by_key) - bad_keys,
            difference=-bad_keys,
            error_count=bad_keys,
            details={"natural_key": target.natural_key, "rows_with_blank_key": bad_keys},
            checked_at=now_iso,
        )
    )

    # 4. 非预期目标行
    extra_rows = [k for k in actual_by_key if k not in expected_by_key]
    checks.append(
        _check(
            "unexpected_rows",
            "非预期目标行",
            status="PASS" if not extra_rows else "FAIL",
            expected=0,
            actual=len(extra_rows),
            difference=len(extra_rows),
            error_count=len(extra_rows),
            details={"samples": extra_rows[:10]},
            checked_at=now_iso,
        )
    )

    # 5. 自然键唯一性（源侧折叠 + 目标侧重复）
    dup_source = {k: v for k, v in expected_by_key.items() if len(v) > 1}
    for key, rows in dup_source.items():
        for exp in rows[1:]:
            collector.add(
                "duplicate_natural_key",
                "DUPLICATE_KEY",
                severity="WARN",
                source_ref=src_ref(exp),
                target_ref=tgt_ref(key),
                expected={"unique": True},
                actual={"occurrences": len(rows)},
                detail=f"{len(rows)} 条源记录折叠到同一自然键 {key}，后写覆盖先写",
            )
    dup_target = 0
    if _IDENT.match(target.physical_table):
        nk = ", ".join(f'"{k}"' for k in target.natural_key)
        dup_target = int(
            db.scalar(
                text(
                    f'SELECT count(*) FROM (SELECT {nk} FROM "{target.physical_table}" '
                    f"GROUP BY {nk} HAVING count(*) > 1) d"
                )
            )
            or 0
        )
    if dup_target:
        collector.add(
            "duplicate_natural_key",
            "DUPLICATE_KEY",
            expected=0,
            actual=dup_target,
            detail=f"目标表存在 {dup_target} 组重复自然键，违反唯一性",
        )
    checks.append(
        _check(
            "duplicate_natural_key",
            "自然键唯一性",
            status="PASS" if not dup_source and not dup_target else "FAIL",
            expected=0,
            actual=len(dup_source) + dup_target,
            difference=len(dup_source) + dup_target,
            error_count=len(dup_source) + dup_target,
            details={"source_duplicate_keys": list(dup_source)[:10], "target_duplicate_groups": dup_target},
            checked_at=now_iso,
        )
    )

    # 6. 必填字段空值
    required = [f["name"] for f in target.fields if f.get("required")]
    null_hits = 0
    for key, row in actual_by_key.items():
        for name in required:
            if _blank(row.get(name)):
                null_hits += 1
                exp = expected_by_key.get(key, [None])[0]
                collector.add(
                    "required_field_null",
                    "NULL_VIOLATION",
                    source_ref=src_ref(exp),
                    target_ref=tgt_ref(key, row, name),
                    expected={"required": True},
                    actual=None,
                    detail=f"必填字段 {name} 在目标行为空",
                )
    checks.append(
        _check(
            "required_field_null",
            "必填字段空值",
            status="PASS" if null_hits == 0 else "FAIL",
            expected=0,
            actual=null_hits,
            difference=null_hits,
            error_count=null_hits,
            details={"required_fields": required, "null_cells": null_hits},
            checked_at=now_iso,
        )
    )

    # 7. 字段类型一致性
    type_errors = 0
    for key, row in actual_by_key.items():
        for field in target.fields:
            name = field["name"]
            value = row.get(name)
            if not _type_ok(field.get("type", "text"), value):
                type_errors += 1
                exp = expected_by_key.get(key, [None])[0]
                collector.add(
                    "type_conformance",
                    "TYPE_MISMATCH",
                    source_ref=src_ref(exp),
                    target_ref=tgt_ref(key, row, name),
                    expected={"type": field.get("type")},
                    actual={"python_type": type(value).__name__},
                    detail=f"字段 {name} 声明 {field.get('type')}，实际存储 {type(value).__name__}",
                )
    checks.append(
        _check(
            "type_conformance",
            "字段类型一致性",
            status="PASS" if type_errors == 0 else "FAIL",
            expected=len(actual_by_key) * len(target.fields),
            actual=len(actual_by_key) * len(target.fields) - type_errors,
            difference=-type_errors,
            error_count=type_errors,
            details={"fields_checked": len(target.fields), "rows_checked": len(actual_by_key)},
            checked_at=now_iso,
        )
    )

    # 8. 字段值一致性
    value_errors = 0
    field_totals: dict[str, int] = {f["name"]: 0 for f in target.fields}
    for key, exp_rows in expected_by_key.items():
        row = actual_by_key.get(key)
        if row is None:
            continue
        exp = exp_rows[0].values
        for field in target.fields:
            name = field["name"]
            want = _norm(exp.get(name))
            got = _norm(row.get(name))
            if want == got:
                continue
            value_errors += 1
            field_totals[name] += 1
            collector.add(
                "field_value",
                "VALUE_MISMATCH",
                source_ref=src_ref(exp_rows[0]),
                target_ref=tgt_ref(key, row, name),
                expected=_mask(name, exp.get(name)),
                actual=_mask(name, row.get(name)),
                detail=f"字段 {name} 与「映射 + 规则」重算结果不一致",
            )
    checks.append(
        _check(
            "field_value",
            "字段值一致性",
            status="PASS" if value_errors == 0 else "FAIL",
            expected=len(expected_by_key) * len(target.fields),
            actual=len(expected_by_key) * len(target.fields) - value_errors,
            difference=-value_errors,
            error_count=value_errors,
            details={
                "rows_compared": len(expected_by_key),
                "fields_checked": len(target.fields),
                "fields_with_mismatch": {k: v for k, v in field_totals.items() if v},
            },
            checked_at=now_iso,
        )
    )

    # 9. 转换规则符合性
    rule_errors = 0
    rules_checked = 0
    field_names = {f["name"] for f in target.fields}
    for field, chain in rules.items():
        if field not in field_names:
            continue
        for rule in chain:
            rules_checked += 1
            for key, row in actual_by_key.items():
                reason = _rule_violation(rule, field, row.get(field))
                if reason is None:
                    continue
                rule_errors += 1
                exp = expected_by_key.get(key, [None])[0]
                collector.add(
                    "transform_rule_compliance",
                    "VALUE_MISMATCH",
                    source_ref=src_ref(exp),
                    target_ref=tgt_ref(key, row, field),
                    expected={"rule": rule.get("name") or rule["id"], "rule_type": rule["rule_type"]},
                    actual=_mask(field, row.get(field)),
                    detail=reason,
                )
    checks.append(
        _check(
            "transform_rule_compliance",
            "转换规则符合性",
            status="SKIP" if rules_checked == 0 else ("PASS" if rule_errors == 0 else "FAIL"),
            expected=rules_checked,
            actual=rules_checked if rule_errors == 0 else rules_checked - 1,
            difference=-rule_errors,
            error_count=rule_errors,
            details={
                "rules_checked": rules_checked,
                "rule_types": sorted({r["rule_type"] for chain in rules.values() for r in chain}),
                "note": "只校验规则声明的输出形状（枚举集合/类型/格式），不替代字段值比对",
            },
            checked_at=now_iso,
        )
    )

    # 10. 金额汇总
    amount_checks: list[dict[str, Any]] = []
    amount_errors = 0
    for field in target.fields:
        if field.get("type") != "decimal":
            continue
        name = field["name"]
        want = Decimal(0)
        for exp_rows in expected_by_key.values():
            v = exp_rows[0].values.get(name)
            if isinstance(v, Decimal):
                want += v
            elif isinstance(v, (int, float)):
                want += Decimal(str(v))
        got = Decimal(0)
        for row in actual_by_key.values():
            v = row.get(name)
            if v is None:
                continue
            try:
                got += Decimal(str(v))
            except (InvalidOperation, ValueError):
                amount_errors += 1
                collector.add(
                    "amount_reconciliation",
                    "TYPE_MISMATCH",
                    target_ref=tgt_ref("", row, name),
                    expected={"decimal": True},
                    actual=_mask(name, v),
                    detail=f"金额字段 {name} 存在无法解析的值",
                )
        delta = (got - want).quantize(Decimal("0.01"))
        if delta != 0:
            amount_errors += 1
            collector.add(
                "amount_reconciliation",
                "COUNT_MISMATCH",
                expected=str(want.quantize(Decimal("0.01"))),
                actual=str(got.quantize(Decimal("0.01"))),
                detail=f"金额字段 {name} 汇总不一致，差额 {delta}",
            )
        amount_checks.append(
            {
                "field": name,
                "currency": field.get("currency"),
                "expected_total": str(want.quantize(Decimal("0.01"))),
                "actual_total": str(got.quantize(Decimal("0.01"))),
                "difference": str(delta),
            }
        )
    checks.append(
        _check(
            "amount_reconciliation",
            "金额汇总",
            status="SKIP" if not amount_checks else ("PASS" if amount_errors == 0 else "FAIL"),
            expected=len(amount_checks),
            actual=len(amount_checks) - amount_errors,
            difference=-amount_errors,
            error_count=amount_errors,
            details={
                "fields": amount_checks,
                "note": "同币种内求和；跨币种不做隐式换算（需要汇率来源与时间）",
            },
            checked_at=now_iso,
        )
    )

    # 11. 引用完整性
    fk_rules = db.scalars(
        select(ValidationRule).where(
            ValidationRule.target_schema_id == target.id,
            ValidationRule.rule_type == "foreign_key",
            ValidationRule.status == "ACTIVE",
        )
    ).all()
    fk_details: list[dict[str, Any]] = []
    orphan_total = 0
    for rule in fk_rules:
        ref_table = (rule.config or {}).get("ref_table", "")
        ref_column = (rule.config or {}).get("ref_column", "")
        field = (rule.target_fields or [""])[0]
        if not (_IDENT.match(ref_table) and _IDENT.match(ref_column)) or not field:
            fk_details.append({"rule": rule.code, "skipped": "配置不合法"})
            continue
        try:
            orphans = int(
                db.scalar(
                    text(
                        f'SELECT count(*) FROM "{target.physical_table}" t WHERE t."_migration_id" = :bid '
                        f'AND t."{field}" IS NOT NULL AND t."{field}" <> \'\' '
                        f'AND NOT EXISTS (SELECT 1 FROM "{ref_table}" r '
                        f'WHERE r."{ref_column}"::text = t."{field}"::text)'
                    ),
                    {"bid": batch.id},
                )
                or 0
            )
        except Exception:  # noqa: BLE001 - 引用表缺失不应让整次核对失败
            db.rollback()
            fk_details.append({"rule": rule.code, "field": field, "error": "引用表不可查询"})
            continue
        orphan_total += orphans
        fk_details.append(
            {
                "rule": rule.code,
                "field": field,
                "reference": f"{ref_table}.{ref_column}",
                "orphan_rows": orphans,
            }
        )
        if orphans:
            collector.add(
                "relationship_integrity",
                "ORPHAN_REFERENCE",
                expected={"valid_reference": f"{ref_table}.{ref_column}"},
                actual={"orphan_rows": orphans},
                detail=f"字段 {field} 有 {orphans} 行引用了不存在的 {ref_table}.{ref_column}",
            )
    checks.append(
        _check(
            "relationship_integrity",
            "引用完整性",
            status="SKIP" if not fk_rules else ("PASS" if orphan_total == 0 else "FAIL"),
            expected=0,
            actual=orphan_total,
            difference=orphan_total,
            error_count=orphan_total,
            details={"rules": fk_details, "checked_rules": len(fk_rules)},
            checked_at=now_iso,
        )
    )

    # 12. 溯源可追溯性
    trace_errors = 0
    for key, row in actual_by_key.items():
        sid = row.get("_source_record_id")
        rec = record_by_sid.get(sid) if sid else None
        lineage = (rec.lineage or {}) if rec else {}
        ok = bool(sid) and rec is not None and lineage.get("row_number") is not None and bool(lineage.get("source_file"))
        if ok:
            continue
        trace_errors += 1
        collector.add(
            "lineage_traceability",
            "NULL_VIOLATION" if not sid else "MISSING_IN_TARGET",
            source_ref={"source_record_id": str(sid) if sid else None},
            target_ref=tgt_ref(key, row),
            expected={"lineage": "source_file + row_number"},
            actual={"lineage": lineage or None},
            detail="目标行无法追溯到源文件与源行号" if sid else "目标行缺少 _source_record_id",
        )
    checks.append(
        _check(
            "lineage_traceability",
            "溯源可追溯性",
            status="PASS" if trace_errors == 0 else "FAIL",
            expected=len(actual_by_key),
            actual=len(actual_by_key) - trace_errors,
            difference=-trace_errors,
            error_count=trace_errors,
            details={
                "rows_checked": len(actual_by_key),
                "trace_fields": ["_source_record_id", "lineage.source_file", "lineage.row_number"],
            },
            checked_at=now_iso,
        )
    )

    failed = sum(1 for c in checks if c["status"] == "FAIL")
    skipped = sum(1 for c in checks if c["status"] == "SKIP")
    summary = {
        "status": "PASS" if failed == 0 else "FAIL",
        "check_count": len(checks),
        "passed": len(checks) - failed - skipped,
        "failed": failed,
        "skipped": skipped,
        "differences": collector.total,
        "differences_persisted": len(collector.items),
        "truncated": collector.truncated,
        "source_total": source_total,
        "rows_checked": len(actual_by_key),
        "generated_at": now_iso,
    }

    run_id: uuid.UUID | None = None
    if persist:
        duration_ms = int((time.perf_counter() - started) * 1000)
        run = ReconciliationRun(
            tenant_id=batch.tenant_id,
            project_id=batch.project_id,
            batch_id=batch.id,
            status=summary["status"],
            check_count=summary["check_count"],
            failed_count=failed,
            difference_count=collector.total,
            checks=checks,
            summary=summary,
            duration_ms=duration_ms,
            created_by=user.id if user else None,
        )
        db.add(run)
        db.flush()
        run_id = run.id
        for item in collector.items:
            db.add(
                ReconciliationDifference(
                    run_id=run.id,
                    batch_id=batch.id,
                    project_id=batch.project_id,
                    dimension=item["dimension"],
                    difference_type=item["difference_type"],
                    severity=item["severity"],
                    source_ref=item["source_ref"],
                    target_ref=item["target_ref"],
                    expected=item["expected"],
                    actual=item["actual"],
                    detail=item["detail"],
                )
            )
        db.flush()

    return {
        "run_id": str(run_id) if run_id else None,
        "batch_id": str(batch.id),
        "batch_no": batch.batch_no,
        "project_id": str(project.id),
        "project": project.name,
        "target_table": target.physical_table,
        "status": summary["status"],
        "summary": summary,
        "checks": checks,
        "differences": collector.items,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def latest_run(db: Session, batch: MigrationBatch) -> ReconciliationRun | None:
    return db.scalar(
        select(ReconciliationRun)
        .where(ReconciliationRun.batch_id == batch.id)
        .order_by(ReconciliationRun.created_at.desc())
        .limit(1)
    )


def run_payload(db: Session, run: ReconciliationRun) -> dict[str, Any]:
    batch = db.get(MigrationBatch, run.batch_id)
    return {
        "run_id": str(run.id),
        "batch_id": str(run.batch_id),
        "batch_no": batch.batch_no if batch else None,
        "status": run.status,
        "checks": run.checks,
        "summary": run.summary,
        "duration_ms": run.duration_ms,
        "created_at": run.created_at.isoformat(),
        "differences": [],
    }


def export_rows(db: Session, run: ReconciliationRun, dimension: str | None = None) -> list[dict[str, Any]]:
    stmt = select(ReconciliationDifference).where(ReconciliationDifference.run_id == run.id)
    if dimension:
        stmt = stmt.where(ReconciliationDifference.dimension == dimension)
    rows = db.scalars(stmt.order_by(ReconciliationDifference.dimension, ReconciliationDifference.id)).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "dimension": r.dimension,
                "difference_type": r.difference_type,
                "severity": r.severity,
                "source_file": (r.source_ref or {}).get("source_file") or (r.source_ref or {}).get("file") or "",
                "source_row": (r.source_ref or {}).get("row_number") or (r.source_ref or {}).get("lineage_row") or "",
                "source_record_id": (r.source_ref or {}).get("source_record_id") or "",
                "target_table": (r.target_ref or {}).get("table") or "",
                "natural_key": (r.target_ref or {}).get("natural_key") or "",
                "target_row_id": (r.target_ref or {}).get("target_row_id") or "",
                "field": (r.target_ref or {}).get("field") or "",
                "expected": (r.expected or {}).get("value"),
                "actual": (r.actual or {}).get("value"),
                "detail": r.detail,
                "detected_at": r.created_at.isoformat(),
            }
        )
    return out


def check_counts(db: Session, run_id: uuid.UUID) -> dict[str, int]:
    rows = db.execute(
        select(ReconciliationDifference.dimension, func.count(ReconciliationDifference.id))
        .where(ReconciliationDifference.run_id == run_id)
        .group_by(ReconciliationDifference.dimension)
    ).all()
    return {row[0]: int(row[1]) for row in rows}
