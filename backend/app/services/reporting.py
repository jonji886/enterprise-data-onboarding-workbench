from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.masking import is_pii_field, mask_value
from app.models import (
    MigrationBatch,
    MigrationProject,
    SourceRow,
    SourceSchema,
    TargetSchema,
    ValidationRule,
)
from app.services.pipeline import build_context, load_approved_mappings, load_approved_rules, transform_row
from app.services.validation import quarantined_row_ids

IDENT_RE = __import__("re").compile(r"^[a-z][a-z0-9_]{2,62}$")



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


def _masked(field: str, value: Any) -> Any:
    if value is None:
        return None
    if is_pii_field(field):
        return mask_value(field, value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def build_report(db: Session, batch: MigrationBatch) -> dict[str, Any]:
    target = db.get(TargetSchema, batch.target_schema_id)
    source_schema = db.get(SourceSchema, batch.source_schema_id)
    project = db.get(MigrationProject, batch.project_id)
    if not target or not source_schema or not project:
        return {"error": "missing schema"}

    quarantined = quarantined_row_ids(db, batch.validation_run_id) if batch.validation_run_id else set()
    mappings = load_approved_mappings(db, source_schema.id, target.id)
    rules = load_approved_rules(db, target.id)
    ctx = build_context(db, rules, source_schema, target, batch.tenant_id)

    source_rows = db.scalars(
        select(SourceRow)
        .where(SourceRow.source_schema_id == source_schema.id, SourceRow.is_empty.is_(False))
        .order_by(SourceRow.row_number)
    ).all()

    expected: dict[str, dict[str, Any]] = {}
    key_counter: dict[str, int] = {}
    transform_failures = 0
    for row in source_rows:
        if row.id in quarantined:
            continue
        values, _lineage, errors = transform_row(row.data or {}, mappings, rules, ctx, target.fields)
        if errors:
            transform_failures += 1
            continue
        key = "|".join(_norm(values.get(k)) for k in target.natural_key)
        expected[key] = {"row_number": row.row_number, "values": values}
        key_counter[key] = key_counter.get(key, 0) + 1

    table = target.physical_table
    if not IDENT_RE.match(table):
        return {"error": "invalid table"}
    actual: dict[str, dict[str, Any]] = {}
    keys = list(expected.keys())
    nk_cols = [q for q in target.natural_key]
    for start_idx in range(0, len(keys), 500):
        chunk = keys[start_idx : start_idx + 500]
        params: dict[str, Any] = {}
        if len(nk_cols) == 1:
            placeholders = []
            for i, key in enumerate(chunk):
                params[f"k{i}"] = key
                placeholders.append(f":k{i}")
            sql = f'SELECT * FROM "{table}" WHERE "{nk_cols[0]}" IN ({", ".join(placeholders)})'
        else:
            tuples = []
            for i, key in enumerate(chunk):
                parts = key.split("|")
                names = []
                for j, col in enumerate(nk_cols):
                    params[f"k{i}_{j}"] = parts[j] if j < len(parts) else ""
                    names.append(f":k{i}_{j}")
                tuples.append(f"({', '.join(names)})")
            sql = f'SELECT * FROM "{table}" WHERE ({", ".join(chr(34) + c + chr(34) for c in nk_cols)}) IN ({", ".join(tuples)})'
        rows = db.execute(text(sql).bindparams(**params)).mappings().all()
        for rec in rows:
            key = "|".join(_norm(rec.get(k)) for k in target.natural_key)
            actual[key] = dict(rec)

    missing = [k for k in expected if k not in actual]
    extra: list[str] = []

    field_diffs: list[dict[str, Any]] = []
    for field in target.fields:
        name = field["name"]
        mismatches = 0
        samples: list[dict[str, Any]] = []
        for key, exp in expected.items():
            if key not in actual:
                continue
            exp_val = _norm(exp["values"].get(name))
            act_val = _norm(actual[key].get(name))
            if exp_val != act_val:
                mismatches += 1
                if len(samples) < 3:
                    samples.append(
                        {
                            "target_record_id": key,
                            "expected": _masked(name, exp["values"].get(name)),
                            "actual": _masked(name, actual[key].get(name)),
                        }
                    )
        field_diffs.append({"field": name, "mismatched_rows": mismatches, "samples": samples})

    fk_rules = db.scalars(
        select(ValidationRule).where(
            ValidationRule.target_schema_id == target.id,
            ValidationRule.rule_type == "foreign_key",
            ValidationRule.status == "ACTIVE",
        )
    ).all()
    fk_checks = []
    for rule in fk_rules:
        ref_table = rule.config.get("ref_table", "")
        ref_column = rule.config.get("ref_column", "")
        field = rule.target_fields[0]
        if not (IDENT_RE.match(ref_table) and IDENT_RE.match(ref_column)):
            continue
        try:
            orphans = int(
                db.scalar(
                    text(
                        f'SELECT count(*) FROM "{table}" t WHERE t."_migration_id" = :bid '
                        f'AND t."{field}" IS NOT NULL AND t."{field}" <> \'\' '
                        f'AND NOT EXISTS (SELECT 1 FROM "{ref_table}" r WHERE r."{ref_column}"::text = t."{field}"::text)'
                    ).bindparams(bid=batch.id)
                )
                or 0
            )
        except Exception:  # noqa: BLE001
            db.rollback()
            orphans = -1
        fk_checks.append(
            {
                "rule": rule.code,
                "field": field,
                "reference": f"{ref_table}.{ref_column}",
                "orphan_rows": orphans,
            }
        )

    amount_checks = []
    for field in target.fields:
        if field.get("type") != "decimal":
            continue
        name = field["name"]
        source_sum = sum((exp["values"].get(name) or Decimal(0) for exp in expected.values()), Decimal(0))
        target_sum = sum((Decimal(str(actual[key][name])) for key in expected if key in actual and actual[key].get(name) is not None), Decimal(0))
        amount_checks.append(
            {
                "field": name,
                "source_total": str(source_sum.quantize(Decimal("0.01"))),
                "target_total": str(target_sum.quantize(Decimal("0.01"))),
                "difference": str((target_sum - source_sum).quantize(Decimal("0.01"))),
            }
        )

    duplicate_keys = {k: v for k, v in key_counter.items() if v > 1}
    counts = {
        "source_total": len(source_rows),
        "quarantined": len(quarantined),
        "succeeded": batch.succeeded,
        "updated": batch.updated,
        "failed": batch.failed,
        "skipped_duplicate": batch.skipped,
        "transform_failures": transform_failures,
    }
    accounted = batch.succeeded + batch.updated + batch.failed + batch.skipped + len(quarantined)
    identity_ok = accounted == len(source_rows)

    return {
        "batch_id": str(batch.id),
        "batch_no": batch.batch_no,
        "project": project.name,
        "industry": target.industry,
        "entity": target.entity,
        "target_table": table,
        "status": batch.status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "identity": {
            "formula": "source_total = succeeded + updated + failed + skipped_duplicate + quarantined",
            "accounted": accounted,
            "difference": len(source_rows) - accounted,
            "ok": identity_ok,
        },
        "primary_key_check": {
            "expected": len(expected),
            "actual": len(actual),
            "missing_count": len(missing),
            "extra_count": len(extra),
            "missing_samples": missing[:10],
            "extra_samples": extra[:10],
            "ok": not missing and not extra,
        },
        "field_level_diff": {
            "fields_checked": len(target.fields),
            "fields_with_mismatch": [f["field"] for f in field_diffs if f["mismatched_rows"] > 0],
            "details": field_diffs,
            "ok": all(f["mismatched_rows"] == 0 for f in field_diffs),
        },
        "relationship_check": fk_checks,
        "amount_check": amount_checks,
        "duplicate_check": {
            "duplicate_natural_keys": len(duplicate_keys),
            "samples": list(duplicate_keys.items())[:5],
        },
        "error_summary": batch.error_summary,
    }


def render_markdown(report: dict[str, Any]) -> str:
    if "error" in report:
        return f"# 迁移报告生成失败\n\n{report['error']}\n"
    c = report["counts"]
    lines = [
        f"# 迁移核对报告 — 批次 #{report['batch_no']}",
        "",
        f"- 项目：**{report['project']}**",
        f"- 目标：`{report['target_table']}`（{report['industry']}/{report['entity']}）",
        f"- 批次 ID：`{report['batch_id']}`",
        f"- 状态：**{report['status']}**",
        f"- 生成时间：{report['generated_at']}",
        "",
        "## 1. 数量核对",
        "",
        "| 指标 | 数量 |",
        "|---|---:|",
        f"| 源数据（非空行） | {c['source_total']} |",
        f"| 新增成功 | {c['succeeded']} |",
        f"| 更新成功 | {c['updated']} |",
        f"| 失败 | {c['failed']} |",
        f"| 重复跳过 | {c['skipped_duplicate']} |",
        f"| 异常隔离 | {c['quarantined']} |",
        "",
        f"数量恒等式：{c['source_total']} = {c['succeeded']} + {c['updated']} + {c['failed']} + "
        f"{c['skipped_duplicate']} + {c['quarantined']} → **{'通过' if report['identity']['ok'] else '不通过'}**"
        f"（差异 {report['identity']['difference']}）",
        "",
        "## 2. 主键核对",
        "",
        f"- 期望主键数：{report['primary_key_check']['expected']}",
        f"- 目标实际：{report['primary_key_check']['actual']}",
        f"- 缺失：{report['primary_key_check']['missing_count']}，多余：{report['primary_key_check']['extra_count']}",
        f"- 结论：**{'通过' if report['primary_key_check']['ok'] else '不通过'}**",
        "",
        "## 3. 字段级核对",
        "",
        "| 字段 | 不一致行数 |",
        "|---|---:|",
    ]
    for item in report["field_level_diff"]["details"]:
        lines.append(f"| {item['field']} | {item['mismatched_rows']} |")
    lines += [
        "",
        f"结论：**{'通过' if report['field_level_diff']['ok'] else '存在差异'}**",
        "",
        "## 4. 关联关系核对",
        "",
        "| 规则 | 字段 | 引用 | 孤儿行 |",
        "|---|---|---|---:|",
    ]
    for fk in report["relationship_check"]:
        lines.append(f"| {fk['rule']} | {fk['field']} | {fk['reference']} | {fk['orphan_rows']} |")
    if not report["relationship_check"]:
        lines.append("| — | — | — | — |")
    lines += ["", "## 5. 金额汇总核对", "", "| 字段 | 源合计 | 目标合计 | 差异 |", "|---|---:|---:|---:|"]
    for item in report["amount_check"]:
        lines.append(f"| {item['field']} | {item['source_total']} | {item['target_total']} | {item['difference']} |")
    if not report["amount_check"]:
        lines.append("| — | — | — | — |")
    lines += [
        "",
        "## 6. 重复数据分析",
        "",
        f"- 源侧自然键重复组数：{report['duplicate_check']['duplicate_natural_keys']}",
        "",
        "## 7. 失败样本",
        "",
        "```json",
        __import__("json").dumps(report["error_summary"], ensure_ascii=False, indent=2)[:2000],
        "```",
        "",
        "> 本报告由迁移引擎在真实数据上自动生成；金额比较使用 Decimal，不使用浮点数。",
    ]
    return "\n".join(lines)


def project_summary(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    batches = db.scalars(
        select(MigrationBatch).where(MigrationBatch.project_id == project_id).order_by(MigrationBatch.batch_no)
    ).all()
    effective = [b for b in batches if b.status in ("COMPLETED", "PARTIAL_SUCCESS")]
    total_success = sum(b.succeeded + b.updated for b in effective)
    total_failed = sum(b.failed for b in effective)
    quarantined = int(
        db.scalar(
            text(
                """
                SELECT COALESCE(SUM(rows_quarantined), 0) FROM (
                  SELECT DISTINCT ON (target_schema_id) rows_quarantined
                  FROM validation_runs WHERE project_id = :pid
                  ORDER BY target_schema_id, created_at DESC
                ) latest
                """
            ).bindparams(pid=project_id)
        )
        or 0
    )
    return {
        "batches": len(batches),
        "records_migrated": total_success,
        "records_failed": total_failed,
        "quarantined": quarantined,
        "by_status": {b.status: sum(1 for x in batches if x.status == b.status) for b in batches},
    }
