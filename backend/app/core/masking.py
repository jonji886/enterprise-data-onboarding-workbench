from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

PHONE_FIELD = re.compile(r"(phone|mobile|tel|手机|电话)", re.IGNORECASE)
EMAIL_FIELD = re.compile(r"(email|mail|邮箱|邮件)", re.IGNORECASE)
IDCARD_FIELD = re.compile(r"(id_card|idcard|身份证|passport|护照)", re.IGNORECASE)
BANK_FIELD = re.compile(r"(bank|card_no|银行卡|账号)", re.IGNORECASE)
ADDRESS_FIELD = re.compile(r"(address|地址|住址)", re.IGNORECASE)

PHONE_RE = re.compile(r"^(\+?\d{1,3}[\s-]?)?1[3-9]\d{9}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def is_pii_field(name: str) -> bool:
    return any(p.search(name or "") for p in (PHONE_FIELD, EMAIL_FIELD, IDCARD_FIELD, BANK_FIELD, ADDRESS_FIELD))


def mask_value(field: str, value: Any) -> Any:
    if value is None:
        return None
    s = str(value)
    if not s:
        return s
    if PHONE_FIELD.search(field or ""):
        digits = re.sub(r"\D", "", s)
        if len(digits) >= 7:
            return f"{digits[:3]}****{digits[-4:]}"
        return "***"
    if EMAIL_FIELD.search(field or ""):
        if "@" in s:
            local, domain = s.split("@", 1)
            return f"{local[:1]}***@{domain}"
        return "***"
    if IDCARD_FIELD.search(field or ""):
        return f"{s[:4]}**********{s[-2:]}" if len(s) > 8 else "***"
    if BANK_FIELD.search(field or ""):
        return f"****{s[-4:]}" if len(s) >= 4 else "***"
    if ADDRESS_FIELD.search(field or ""):
        return s[:4] + "***" if len(s) > 4 else "***"
    return s


def mask_record(record: dict[str, Any]) -> dict[str, Any]:
    return {k: mask_value(k, v) if is_pii_field(k) else v for k, v in record.items()}


def detect_pii_type(name: str, samples: list[Any]) -> str | None:
    if PHONE_FIELD.search(name or ""):
        return "phone"
    if EMAIL_FIELD.search(name or ""):
        return "email"
    if IDCARD_FIELD.search(name or ""):
        return "id_card"
    vals = [str(s, ) for s in samples if s not in (None, "")]
    if vals and all(PHONE_RE.match(v.strip()) for v in vals[:20]):
        return "phone"
    if vals and all(EMAIL_RE.match(v.strip()) for v in vals[:20]):
        return "email"
    return None


def jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value
