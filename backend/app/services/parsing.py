from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import load_workbook


_QUANTITY_UNITS = {
    "万": 10_000,
    "萬": 10_000,
    "千": 1_000,
    "亿": 100_000_000,
    "k": 1_000,
    "m": 1_000_000,
    "b": 1_000_000_000,
}
_QUANTITY_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(万|萬|千|亿|k|m|b)\s*$", re.IGNORECASE)


def expand_quantity(text: str) -> str:
    """把 "12.5万" / "1.2k" / "3M" 展开成纯数字字符串。

    只在整个字符串完全匹配时生效，避免把 "10米"、"1月" 这类文本误当数量。
    """
    match = _QUANTITY_RE.match(text)
    if not match:
        return text
    number, unit = match.groups()
    from decimal import Decimal

    scaled = Decimal(number) * Decimal(_QUANTITY_UNITS[unit.lower()])
    return format(scaled.normalize(), "f")


def normalize_header(name: Any, index: int) -> str:
    if name is None:
        return f"column_{index + 1}"
    text = str(name).strip().replace("\ufeff", "")
    if not text:
        return f"column_{index + 1}"
    return text[:160]


def dedupe_headers(headers: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for h in headers:
        if h in seen:
            seen[h] += 1
            out.append(f"{h}_{seen[h]}")
        else:
            seen[h] = 1
            out.append(h)
    return out


DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d", "%d/%m/%Y", "%m/%d/%Y")
DATETIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S")


def _parse_date(value: str) -> bool:
    v = value.strip()
    if not v:
        return False
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(v, fmt)
            return True
        except ValueError:
            continue
    return False


def _parse_datetime(value: str) -> bool:
    v = value.strip()
    for fmt in DATETIME_FORMATS:
        try:
            datetime.strptime(v, fmt)
            return True
        except ValueError:
            continue
    return False


_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")
_MONEY_RE = re.compile(r"^[+-]?[\$¥€£]?\s?\d{1,3}(,\d{3})*(\.\d+)?$|^[+-]?\d+(\.\d+)?$")
_PHONE_RE = re.compile(r"^(\+?\d{1,3}[\s-]?)?1[3-9]\d{9}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
_INT_RE = re.compile(r"^[+-]?\d+$")


PHONE_NAME = re.compile(r"(phone|mobile|tel|手机|电话)", re.IGNORECASE)
EMAIL_NAME = re.compile(r"(email|mail|邮箱|邮件)", re.IGNORECASE)
DATE_NAME = re.compile(r"(date|日期|时间)", re.IGNORECASE)
AMOUNT_NAME = re.compile(r"(amount|price|cost|credit|budget|fee|额度|金额|单价|费用|预算)", re.IGNORECASE)


def infer_type(values: list[str], name: str = "") -> tuple[str, float, dict[str, Any]]:
    """Return (type, confidence, evidence). Deterministic, sample based.

    Column name hints are used only to choose the *validator* used for anomaly
    detection; the statistical evidence is still reported alongside.
    """
    clean = [v.strip() for v in values if v is not None and str(v).strip() != ""]
    total = len(values)
    evidence: dict[str, Any] = {"sampled": len(clean), "total": total, "null_ratio": round(1 - len(clean) / total, 4) if total else 1.0}
    if not clean:
        return "string", 0.3, {**evidence, "note": "all empty"}
    if PHONE_NAME.search(name or ""):
        return "phone", 0.85, {**evidence, "hint": "column-name"}
    if EMAIL_NAME.search(name or ""):
        return "email", 0.85, {**evidence, "hint": "column-name"}
    if AMOUNT_NAME.search(name or ""):
        return "decimal", 0.8, {**evidence, "hint": "column-name"}
    if DATE_NAME.search(name or ""):
        return "date", 0.8, {**evidence, "hint": "column-name"}

    def ratio(fn) -> float:
        return sum(1 for v in clean if fn(v)) / len(clean)

    if ratio(lambda v: bool(_INT_RE.match(v))) >= 0.98:
        return "integer", round(ratio(lambda v: bool(_INT_RE.match(v))), 3), evidence
    if ratio(lambda v: bool(_NUM_RE.match(v) or _MONEY_RE.match(v))) >= 0.97:
        return "decimal", round(ratio(lambda v: bool(_NUM_RE.match(v) or _MONEY_RE.match(v))), 3), evidence
    if ratio(_parse_datetime) >= 0.97:
        return "datetime", round(ratio(_parse_datetime), 3), evidence
    if ratio(_parse_date) >= 0.97:
        return "date", round(ratio(_parse_date), 3), evidence
    if ratio(lambda v: v.lower() in {"true", "false", "yes", "no", "y", "n", "是", "否", "0", "1"}) >= 0.98 and \
            len(set(v.lower() for v in clean)) <= 3:
        return "boolean", 0.9, evidence
    if ratio(lambda v: bool(_EMAIL_RE.match(v))) >= 0.95:
        return "email", round(ratio(lambda v: bool(_EMAIL_RE.match(v))), 3), evidence
    if ratio(lambda v: bool(_PHONE_RE.match(v))) >= 0.9:
        return "phone", round(ratio(lambda v: bool(_PHONE_RE.match(v))), 3), evidence
    uniques = {v for v in clean}
    if len(uniques) <= 20 and len(clean) >= 5 and sum(len(v) for v in clean) / len(clean) <= 24:
        return "enum", 0.8, {**evidence, "distinct": len(uniques)}
    return "string", 0.6, {**evidence, "distinct": len(uniques)}


def build_fields(headers: list[str], rows: list[list[str]]) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for idx, name in enumerate(headers):
        column = [row[idx] if idx < len(row) else "" for row in rows]
        non_empty = [c for c in column if c is not None and str(c).strip() != ""]
        inferred, confidence, evidence = infer_type([str(c) for c in non_empty], name)
        fields.append(
            {
                "name": name,
                "index": idx,
                "inferred_type": inferred,
                "nullable": len(non_empty) < len(column),
                "type_confidence": confidence,
                "type_evidence": evidence,
                "samples": [str(c)[:120] for c in non_empty[:5]],
            }
        )
    return fields


def detect_encoding(raw: bytes) -> tuple[str, float]:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", 1.0
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            raw.decode(enc)
            return ("utf-8" if enc == "utf-8" else enc), (1.0 if enc == "utf-8" else 0.75)
        except UnicodeDecodeError:
            continue
    try:
        from charset_normalizer import from_bytes

        best = from_bytes(raw).best()
        if best and best.encoding:
            return best.encoding, float(best.percent_chaos or 0) and 0.5
    except Exception:  # noqa: BLE001
        pass
    return "latin-1", 0.3


def decode_text(raw: bytes) -> tuple[str, str, float]:
    enc, conf = detect_encoding(raw)
    try:
        return raw.decode(enc), enc, conf
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace"), "latin-1", 0.2


def xlsx_sheet_names(path: str) -> list[str]:
    wb = load_workbook(filename=path, read_only=True, data_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def _cell_to_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S") if (value.hour or value.minute or value.second) else value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return repr(value)
    return str(value).strip()


def read_xlsx(path: str, sheet: str, header_row: int = 1, max_rows: int | None = None) -> tuple[list[str], list[tuple[int, list[str]]]]:
    wb = load_workbook(filename=path, read_only=True, data_only=True)
    try:
        if sheet not in wb.sheetnames:
            raise ValueError(f"sheet {sheet!r} not found")
        ws = wb[sheet]
        rows: list[tuple[int, list[str]]] = []
        headers: list[str] = []
        for idx, raw in enumerate(ws.iter_rows(values_only=True), start=1):
            values = [_cell_to_str(c) for c in raw]
            if idx == header_row:
                while values and values[-1] == "":
                    values.pop()
                headers = dedupe_headers([normalize_header(v, i) for i, v in enumerate(values)])
                continue
            if idx < header_row:
                continue
            if len(values) < len(headers):
                values = values + [""] * (len(headers) - len(values))
            elif len(values) > len(headers):
                values = values[: len(headers)]
            rows.append((idx, values))
            if max_rows and len(rows) >= max_rows:
                break
        return headers, rows
    finally:
        wb.close()


def _sniff_delimiter(sample: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        return ","


def read_csv_text(text: str, header_row: int = 1, max_rows: int | None = None) -> tuple[list[str], list[tuple[int, list[str]]]]:
    delimiter = _sniff_delimiter("\n".join(text.splitlines()[:20]) or ",")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    headers: list[str] = []
    rows: list[tuple[int, list[str]]] = []
    for idx, values in enumerate(reader, start=1):
        if idx == header_row:
            headers = dedupe_headers([normalize_header(v, i) for i, v in enumerate(values)])
            continue
        if idx < header_row:
            continue
        if not headers:
            continue
        if len(values) < len(headers):
            values = values + [""] * (len(headers) - len(values))
        rows.append((idx, [str(v).strip() for v in values[: len(headers)]]))
        if max_rows and len(rows) >= max_rows:
            break
    return headers, rows


def read_json_text(text: str, max_rows: int | None = None) -> tuple[list[str], list[tuple[int, list[str]]]]:
    payload = json.loads(text)
    if isinstance(payload, dict):
        candidate = None
        for key in ("data", "items", "records", "rows", "list"):
            if isinstance(payload.get(key), list):
                candidate = payload[key]
                break
        if candidate is None:
            lists = [v for v in payload.values() if isinstance(v, list)]
            candidate = lists[0] if lists else [payload]
        payload = candidate
    if not isinstance(payload, list):
        raise ValueError("JSON root must be an array or contain an array")
    records = [item for item in payload if isinstance(item, dict)]
    headers: list[str] = []
    for rec in records:
        for key in rec.keys():
            if key not in headers:
                headers.append(str(key))
    headers = dedupe_headers([normalize_header(h, i) for i, h in enumerate(headers)])
    rows = []
    for i, rec in enumerate(records, start=2):
        rows.append((i, [_cell_to_str(rec.get(h, "")) for h in headers]))
        if max_rows and len(rows) >= max_rows:
            break
    return headers, rows


def parse_file(path: str, extension: str, sheet: str | None, header_row: int = 1, max_rows: int | None = None):
    ext = extension.lower()
    if ext in (".xlsx", ".xlsm"):
        if not sheet:
            raise ValueError("sheet is required for xlsx")
        return read_xlsx(path, sheet, header_row, max_rows)
    if ext == ".csv":
        with open(path, "rb") as fh:
            raw = fh.read()
        text, encoding, conf = decode_text(raw)
        headers, rows = read_csv_text(text, header_row, max_rows)
        return headers, rows, encoding, conf
    if ext == ".json":
        with open(path, "rb") as fh:
            raw = fh.read()
        text, encoding, conf = decode_text(raw)
        headers, rows = read_json_text(text, max_rows)
        return headers, rows, encoding, conf
    raise ValueError(f"unsupported extension {extension}")


HEX_RE = re.compile(r"[0-9a-fA-F]{64}")


def sha256_hex(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def is_blank_row(values: list[str]) -> bool:
    return all((v is None or str(v).strip() == "") for v in values)


def sanitize_identifier(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = re.sub(r"[^a-zA-Z0-9_]", "_", text).strip("_").lower()
    if not text:
        text = "unknown"
    if text[0].isdigit():
        text = f"f_{text}"
    return text[:120]
