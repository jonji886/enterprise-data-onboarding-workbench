from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.errors import RuleSandboxError, ValidationRuleError
from app.services.expression import CompiledExpression
from app.services.parsing import DATE_FORMATS, DATETIME_FORMATS

MAX_VALUE_LENGTH = 2000


class TransformError(Exception):
    pass


@dataclass
class TransformContext:
    lookups: dict[str, dict[str, str]] = field(default_factory=dict)
    allowed_fields: set[str] = field(default_factory=set)
    expression_cache: dict[str, CompiledExpression] = field(default_factory=dict)

    def expression(self, expr: str) -> CompiledExpression:
        if expr not in self.expression_cache:
            self.expression_cache[expr] = CompiledExpression(expr, self.allowed_fields | {"value"})
        return self.expression_cache[expr]


RULE_CATALOG: dict[str, dict[str, Any]] = {
    "trim": {"label": "去空格", "config": {}},
    "lower": {"label": "转小写", "config": {}},
    "upper": {"label": "转大写", "config": {}},
    "default": {"label": "空值默认", "config": {"value": "any"}},
    "regex_replace": {"label": "正则替换", "config": {"pattern": "str", "replacement": "str"}},
    "enum_map": {
        "label": "枚举映射",
        "config": {"mapping": "object", "case_insensitive": "bool", "default": "str|null"},
    },
    "date_parse": {"label": "日期解析", "config": {"formats": "list", "as_datetime": "bool"}},
    "number_parse": {"label": "数字解析", "config": {"quantize": "str", "default": "str", "percent": "bool"}},
    "currency_parse": {"label": "金额规范化", "config": {"quantize": "str", "default": "str"}},
    "boolean_parse": {"label": "布尔解析", "config": {}},
    "phone_normalize": {"label": "手机号标准化", "config": {}},
    "normalize_code": {"label": "编码标准化", "config": {"prefix": "str", "width": "int"}},
    "multi_value_split": {"label": "多值拆分", "config": {"separator": "str", "join": "str", "index": "int"}},
    "concat": {"label": "字段合并", "config": {"fields": "list", "separator": "str"}},
    "lookup": {"label": "关联查找", "config": {"dataset": "str", "key_field": "str", "value_field": "str", "fallback": "str"}},
    "expression": {"label": "受控表达式", "config": {"expr": "str"}},
}

NUMERIC_TYPES = {"decimal", "number_parse", "currency_parse"}


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = text.replace(",", "").replace(" ", "").replace("\u00a0", "")
    from app.services.parsing import expand_quantity

    text = expand_quantity(text)
    text = re.sub(r"^[¥$€£]|^[A-Z]{3}\s?", "", text, flags=re.IGNORECASE)
    if text.endswith("%"):
        text = text[:-1]
        try:
            return Decimal(text) / Decimal(100)
        except InvalidOperation:
            return None
    try:
        d = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return -d if negative else d


def _parse_date(value: Any, formats: list[str] | None, as_datetime: bool) -> date | datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if as_datetime else value.date()
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time()) if as_datetime else value
    text = str(value).strip()
    # 历史系统常用 Unix 时间戳（10 位秒 / 13 位毫秒）。仅在合理年份范围内启用，
    # 避免把 8 位业务编号（如 20240701）误判为时间戳。
    if text.isdigit() and len(text) in (10, 13):
        seconds = int(text) / (1000 if len(text) == 13 else 1)
        if 946684800 <= seconds <= 4102444800:  # 2000-01-01 ~ 2100-01-01
            from datetime import timezone

            parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
            return parsed if as_datetime else parsed.date()
    fmts = formats or (list(DATETIME_FORMATS) if as_datetime else list(DATE_FORMATS))
    for fmt in fmts:
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed if as_datetime else parsed.date()
        except ValueError:
            continue
    raise TransformError(f"无法解析日期: {text[:40]}")


def validate_config(rule_type: str, config: dict[str, Any], allowed_fields: set[str] | None = None) -> None:
    if rule_type not in RULE_CATALOG:
        raise ValidationRuleError(f"未知的规则类型: {rule_type}")
    if not isinstance(config, dict):
        raise ValidationRuleError("规则 config 必须是对象")
    if rule_type == "regex_replace":
        pattern = config.get("pattern")
        if not pattern or not isinstance(pattern, str):
            raise ValidationRuleError("regex_replace 需要 pattern")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValidationRuleError(f"正则表达式非法: {exc}") from exc
    if rule_type == "enum_map":
        mapping = config.get("mapping")
        if not isinstance(mapping, dict) or not mapping:
            raise ValidationRuleError("enum_map 需要非空 mapping")
    if rule_type == "concat":
        fields = config.get("fields")
        if not isinstance(fields, list) or not fields:
            raise ValidationRuleError("concat 需要 fields 列表")
        if allowed_fields:
            unknown = [f for f in fields if f not in allowed_fields]
            if unknown:
                raise ValidationRuleError(f"concat 引用了不存在的字段: {unknown}")
    if rule_type == "expression":
        expr = config.get("expr")
        if not isinstance(expr, str) or not expr.strip():
            raise ValidationRuleError("expression 需要 expr")
        try:
            CompiledExpression(expr, (allowed_fields or set()) | {"value"})
        except RuleSandboxError as exc:
            raise ValidationRuleError(str(exc)) from exc
    if rule_type == "lookup":
        for key in ("dataset", "key_field", "value_field"):
            if not config.get(key):
                raise ValidationRuleError(f"lookup 缺少 {key}")
    if rule_type == "normalize_code":
        width = config.get("width", 6)
        if not isinstance(width, int) or width < 1 or width > 20:
            raise ValidationRuleError("normalize_code.width 必须在 1-20")
    if rule_type in ("number_parse", "currency_parse"):
        q = config.get("quantize", "0.01")
        try:
            Decimal(str(q))
        except InvalidOperation as exc:
            raise ValidationRuleError("quantize 必须是合法小数") from exc


def apply_rule(
    rule_type: str,
    config: dict[str, Any],
    value: Any,
    row: dict[str, Any],
    ctx: TransformContext,
) -> Any:
    if rule_type == "trim":
        return value.strip() if isinstance(value, str) else value
    if rule_type == "lower":
        return value.lower() if isinstance(value, str) else value
    if rule_type == "upper":
        return value.upper() if isinstance(value, str) else value
    if rule_type == "default":
        return config.get("value") if value in (None, "") else value
    if rule_type == "regex_replace":
        if value is None:
            return None
        return re.sub(str(config["pattern"]), str(config.get("replacement", "")), str(value))
    if rule_type == "enum_map":
        if value is None or value == "":
            fallback = config.get("default")
            return fallback if fallback not in (None, "") else value
        mapping: dict[str, Any] = config["mapping"]
        text = str(value).strip()
        if config.get("case_insensitive"):
            lowered = {str(k).strip().lower(): v for k, v in mapping.items()}
            if text.lower() in lowered:
                return lowered[text.lower()]
        if text in mapping:
            return mapping[text]
        fallback = config.get("default")
        if fallback not in (None, ""):
            return fallback
        if config.get("on_unknown", "keep") == "error":
            raise TransformError(f"枚举值未映射: {text[:40]}")
        return text
    if rule_type == "date_parse":
        return _parse_date(value, config.get("formats"), bool(config.get("as_datetime")))
    if rule_type in ("number_parse", "currency_parse"):
        if value is None or value == "":
            default = config.get("default")
            if default in (None, ""):
                return None
            d = _to_decimal(default)
        else:
            d = _to_decimal(value)
            if d is None:
                raise TransformError(f"无法解析数字: {str(value)[:40]}")
            if config.get("percent") and isinstance(value, str) and not value.strip().endswith("%"):
                d = d / Decimal(100)
        if d is None:
            return None
        quant = Decimal(str(config.get("quantize", "0.01")))
        return d.quantize(quant)
    if rule_type == "boolean_parse":
        from app.services.expression import _to_bool

        result = _to_bool(value)
        if result is None and value not in (None, ""):
            raise TransformError(f"无法解析布尔值: {str(value)[:40]}")
        return result
    if rule_type == "phone_normalize":
        from app.services.expression import _phone_norm

        return _phone_norm(value)
    if rule_type == "normalize_code":
        from app.services.expression import _norm_code

        return _norm_code(value, config.get("prefix", "C"), int(config.get("width", 6)))
    if rule_type == "multi_value_split":
        if value is None or value == "":
            return None
        sep = config.get("separator", "|")
        parts = [p.strip() for p in str(value).split(sep) if p.strip()]
        if "index" in config:
            idx = int(config["index"])
            return parts[idx] if 0 <= idx < len(parts) else None
        return config.get("join", " / ").join(parts)
    if rule_type == "concat":
        fields = config.get("fields", [])
        sep = config.get("separator", "")
        parts = [str(row.get(f)).strip() for f in fields if row.get(f) not in (None, "")]
        return sep.join(parts) if parts else None
    if rule_type == "lookup":
        if config.get("only_if_empty") and value not in (None, ""):
            return value
        dataset = str(config["dataset"])
        table = ctx.lookups.get(dataset, {})
        key_field = config.get("key_field")
        key_value = row.get(key_field) if key_field and key_field in row else value
        if key_value in (None, ""):
            return value if config.get("fallback_to_value") else config.get("fallback")
        found = table.get(str(key_value).strip())
        if found is None:
            return value if config.get("fallback_to_value") else config.get("fallback")
        return found
    if rule_type == "expression":
        result = ctx.expression(str(config["expr"])).evaluate({"value": value, **row})
        return result
    raise TransformError(f"未知规则类型 {rule_type}")


def run_chain(
    value: Any,
    rules: list[dict[str, Any]],
    row: dict[str, Any],
    ctx: TransformContext,
) -> tuple[Any, list[dict[str, Any]]]:
    applied: list[dict[str, Any]] = []
    current = value
    for rule in rules:
        before = current
        current = apply_rule(rule["rule_type"], rule.get("config") or {}, current, row, ctx)
        applied.append(
            {
                "rule_id": str(rule.get("id", "")),
                "rule_type": rule["rule_type"],
                "version": rule.get("version", 1),
                "before": _safe_preview(before),
                "after": _safe_preview(current),
            }
        )
    return current, applied


def _safe_preview(value: Any, limit: int = 80) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…"
    return value


def test_rule(rule_type: str, config: dict[str, Any], values: list[Any], allowed_fields: set[str] | None = None) -> list[dict[str, Any]]:
    validate_config(rule_type, config, allowed_fields)
    ctx = TransformContext(allowed_fields=allowed_fields or set())
    out = []
    for v in values:
        try:
            result = apply_rule(rule_type, config, v, {}, ctx)
            out.append({"input": v, "output": _safe_preview(result), "ok": True, "error": None})
        except (TransformError, RuleSandboxError) as exc:
            out.append({"input": v, "output": None, "ok": False, "error": str(exc)})
    return out
