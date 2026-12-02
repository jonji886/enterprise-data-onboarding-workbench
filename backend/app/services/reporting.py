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
from app.services import reconciliation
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
    """核对报告 = reconciliation 模块的兼容视图。

    单一计算出口：12 个维度由 `services/reconciliation.py` 统一算出，
    这里只做字段重命名，保持历史报告结构（前端与 markdown 不用改口径）。
    """
    result = reconciliation.run_reconciliation(db, batch=batch, persist=False)
    checks = {c["name"]: c for c in result["checks"]}
    diffs = result["differences"]
    target = db.get(TargetSchema, batch.target_schema_id)
    fields = target.fields if target else []

    identity = checks["identity_accounting"]
    row_count = checks["row_count"]
    field_value = checks["field_value"]
    amount = checks["amount_reconciliation"]
    relation = checks["relationship_integrity"]
    duplicate = checks["duplicate_natural_key"]

    missing_samples = [
        (d["target_ref"] or {}).get("natural_key")
        for d in diffs
        if d["dimension"] == "row_count" and d["difference_type"] == "MISSING_IN_TARGET"
    ][:10]
    extra_samples = [
        (d["target_ref"] or {}).get("natural_key")
        for d in diffs
        if d["dimension"] == "row_count" and d["difference_type"] == "EXTRA_IN_TARGET"
    ][:10]

    per_field: dict[str, dict[str, Any]] = {}
    for d in diffs:
        if d["dimension"] != "field_value":
            continue
        name = (d["target_ref"] or {}).get("field") or ""
        entry = per_field.setdefault(name, {"mismatched_rows": 0, "samples": []})
        entry["mismatched_rows"] += 1
        if len(entry["samples"]) < 3:
            entry["samples"].append(
                {
                    "target_record_id": (d["target_ref"] or {}).get("natural_key"),
                    "expected": (d["expected"] or {}).get("value"),
                    "actual": (d["actual"] or {}).get("value"),
                }
            )
    field_details = [
        {
            "field": f["name"],
            "mismatched_rows": per_field.get(f["name"], {}).get("mismatched_rows", 0),
            "samples": per_field.get(f["name"], {}).get("samples", []),
        }
        for f in fields
    ]

    return {
        "batch_id": str(batch.id),
        "batch_no": batch.batch_no,
        "project": result["project"],
        "industry": target.industry if target else "",
        "entity": target.entity if target else "",
        "target_table": result["target_table"],
        "status": batch.status,
        "generated_at": result["summary"]["generated_at"],
        "counts": {
            "source_total": identity["details"]["source_total"],
            "quarantined": identity["details"]["quarantined"],
            "succeeded": identity["details"]["succeeded"],
            "updated": identity["details"]["updated"],
            "failed": identity["details"]["failed"],
            "skipped_duplicate": identity["details"]["skipped_duplicate"],
            "transform_failures": identity["details"]["transform_failures"],
        },
        "identity": {
            "formula": identity["details"]["formula"],
            "accounted": identity["actual"],
            "difference": identity["difference"],
            "ok": identity["status"] == "PASS",
        },
        "primary_key_check": {
            "expected": row_count["expected"],
            "actual": row_count["actual"],
            "missing_count": row_count["details"]["missing"],
            "extra_count": row_count["details"]["extra"],
            "missing_samples": missing_samples,
            "extra_samples": extra_samples,
            "ok": row_count["status"] == "PASS",
        },
        "field_level_diff": {
            "fields_checked": len(fields),
            "fields_with_mismatch": sorted(per_field.keys()),
            "details": field_details,
            "ok": field_value["status"] == "PASS",
        },
        "relationship_check": relation["details"].get("rules", []),
        "amount_check": [
            {
                "field": item["field"],
                "source_total": item["expected_total"],
                "target_total": item["actual_total"],
                "difference": item["difference"],
            }
            for item in amount["details"].get("fields", [])
        ],
        "duplicate_check": {
            "duplicate_natural_keys": len(duplicate["details"].get("source_duplicate_keys", [])),
            "samples": duplicate["details"].get("source_duplicate_keys", []),
        },
        "error_summary": batch.error_summary,
        "reconciliation": {
            "status": result["status"],
            "summary": result["summary"],
            "checks": [
                {
                    "name": c["name"],
                    "label": c["label"],
                    "status": c["status"],
                    "difference": c["difference"],
                    "error_count": c["error_count"],
                }
                for c in result["checks"]
            ],
        },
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
