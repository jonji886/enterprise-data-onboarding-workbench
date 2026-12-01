from __future__ import annotations

import re
import statistics
import uuid
from collections import Counter
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.masking import is_pii_field, mask_value
from app.models import SourceRow, SourceSchema
from app.services.parsing import DATE_FORMATS, DATETIME_FORMATS

_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")
_MONEY_RE = re.compile(r"^[+-]?[\$¥€£]?\s?\d{1,3}(,\d{3})*(\.\d+)?$")
_PHONE_RE = re.compile(r"^(\+?\d{1,3}[\s-]?)?1[3-9]\d{9}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def _is_date(v: str) -> bool:
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(v, fmt)
            return True
        except ValueError:
            continue
    return False


def _is_datetime(v: str) -> bool:
    for fmt in DATETIME_FORMATS:
        try:
            datetime.strptime(v, fmt)
            return True
        except ValueError:
            continue
    return False


def _anomaly_check(type_: str, value: str) -> bool:
    v = value.strip()
    if type_ == "phone":
        return not bool(_PHONE_RE.match(v))
    if type_ == "email":
        return not bool(_EMAIL_RE.match(v))
    if type_ == "date":
        return not _is_date(v)
    if type_ == "datetime":
        return not (_is_datetime(v) or _is_date(v))
    if type_ == "integer":
        return not bool(re.match(r"^[+-]?\d+$", v))
    if type_ == "decimal":
        return not bool(_NUM_RE.match(v) or _MONEY_RE.match(v))
    return False


def _percentile(sorted_values: list[int], p: float) -> int:
    if not sorted_values:
        return 0
    idx = min(len(sorted_values) - 1, max(0, int(round((len(sorted_values) - 1) * p))))
    return sorted_values[idx]


def profile_schema(db: Session, schema: SourceSchema) -> dict[str, Any]:
    rows = db.scalars(
        select(SourceRow)
        .where(SourceRow.source_schema_id == schema.id, SourceRow.is_empty.is_(False))
        .order_by(SourceRow.row_number)
        .execution_options(yield_per=2000)
    )
    fields = schema.fields or []
    names = [f["name"] for f in fields]
    stats = {
        name: {
            "null_count": 0,
            "values": Counter(),
            "lengths": [],
            "anomalies": 0,
            "anomaly_samples": [],
            "samples": [],
        }
        for name in names
    }
    total = 0
    for row in rows:
        total += 1
        data = row.data or {}
        for name in names:
            raw = data.get(name)
            value = "" if raw is None else str(raw).strip()
            st = stats[name]
            if value == "":
                st["null_count"] += 1
                continue
            st["values"][value] += 1
            st["lengths"].append(len(value))
            if len(st["samples"]) < 5 and value not in st["samples"]:
                st["samples"].append(value)
            ftype = next((f.get("inferred_type", "string") for f in fields if f["name"] == name), "string")
            if _anomaly_check(ftype, value):
                st["anomalies"] += 1
                if len(st["anomaly_samples"]) < 3:
                    st["anomaly_samples"].append(value[:80])

    columns = []
    for f in fields:
        name = f["name"]
        st = stats[name]
        lengths = sorted(st["lengths"])
        unique_count = len(st["values"])
        duplicate_count = sum(c - 1 for c in st["values"].values() if c > 1)
        pii = is_pii_field(name) or f.get("inferred_type") in ("phone", "email")
        top = [
            {"value": mask_value(name, v) if pii else v, "count": c}
            for v, c in st["values"].most_common(5)
        ]
        columns.append(
            {
                "name": name,
                "inferred_type": f.get("inferred_type", "string"),
                "nullable": st["null_count"] > 0,
                "null_count": st["null_count"],
                "null_ratio": round(st["null_count"] / total, 4) if total else 0,
                "unique_count": unique_count,
                "duplicate_count": duplicate_count,
                "duplicate_ratio": round(duplicate_count / total, 4) if total else 0,
                "top_values": top,
                "length": {
                    "min": lengths[0] if lengths else 0,
                    "p50": _percentile(lengths, 0.5),
                    "p95": _percentile(lengths, 0.95),
                    "max": lengths[-1] if lengths else 0,
                    "avg": round(statistics.fmean(lengths), 2) if lengths else 0,
                },
                "format_anomalies": {
                    "count": st["anomalies"],
                    "ratio": round(st["anomalies"] / total, 4) if total else 0,
                    "samples": [mask_value(name, s) if pii else s for s in st["anomaly_samples"]],
                },
                "samples": [mask_value(name, s) if pii else s for s in st["samples"]],
                "type_confidence": f.get("type_confidence", 0),
                "pii_suspected": pii,
            }
        )

    return {
        "source_schema_id": str(schema.id),
        "sheet_name": schema.sheet_name,
        "source_file_id": str(schema.source_file_id),
        "total_rows": total,
        "column_count": len(names),
        "columns": columns,
        "generated_by": "deterministic-profiler/v1",
    }


def profile_of(db: Session, schema_id: uuid.UUID, tenant_id: uuid.UUID) -> dict[str, Any]:
    schema = db.scalar(
        select(SourceSchema).where(SourceSchema.id == schema_id, SourceSchema.tenant_id == tenant_id)
    )
    if not schema:
        raise ApiError("NOT_FOUND", "源 Schema 不存在", 404)
    return profile_schema(db, schema)
