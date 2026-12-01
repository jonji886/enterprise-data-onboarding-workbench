from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import RuleSandboxError, ValidationRuleError
from app.services.expression import FUNCS, CompiledExpression, validate_expression
from app.services.transform import TransformContext, apply_rule, run_chain, validate_config
from app.services.transform import test_rule as simulate_rule


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').system('echo hacked')",
        "open('/etc/passwd').read()",
        "value.__class__",
        "value[0]",
        "(lambda: 1)()",
        "[x for x in range(10)]",
        "value and __builtins__",
    ],
)
def test_sandbox_rejects_dangerous_expressions(expr):
    with pytest.raises(RuleSandboxError):
        validate_expression(expr, {"value"})


def test_sandbox_allows_whitelisted_functions():
    compiled = CompiledExpression("upper(strip(value)) + norm_code(value)", {"value"})
    assert compiled.evaluate({"value": " 12 "}) == "12C000012"


def test_unknown_field_rejected():
    with pytest.raises(RuleSandboxError):
        CompiledExpression("unknown_field + 1", {"value"})


def test_currency_parse_handles_symbols_thousands_and_negative():
    assert apply_rule("currency_parse", {"quantize": "0.01"}, "USD 1,000.00", {}, TransformContext()) == Decimal("1000.00")
    assert apply_rule("currency_parse", {}, "¥12,345.67", {}, TransformContext()) == Decimal("12345.67")
    assert apply_rule("currency_parse", {}, "(1,200.00)", {}, TransformContext()) == Decimal("-1200.00")
    assert apply_rule("currency_parse", {"default": "0"}, "", {}, TransformContext()) == Decimal("0.00")


def test_currency_parse_rejects_garbage():
    with pytest.raises(Exception):
        apply_rule("currency_parse", {}, "abc", {}, TransformContext())


def test_enum_map_case_insensitive_and_unknown_policy():
    config = {"case_insensitive": True, "mapping": {"KA": "KEY_ACCOUNT", "normal": "STANDARD"}}
    assert apply_rule("enum_map", config, "ka", {}, TransformContext()) == "KEY_ACCOUNT"
    assert apply_rule("enum_map", config, "Normal", {}, TransformContext()) == "STANDARD"
    assert apply_rule("enum_map", config, "黑金", {}, TransformContext()) == "黑金"
    with pytest.raises(Exception):
        apply_rule("enum_map", {**config, "on_unknown": "error"}, "黑金", {}, TransformContext())


def test_enum_map_default_for_empty():
    assert apply_rule("enum_map", {"mapping": {"A": "X"}, "default": "UNKNOWN"}, "", {}, TransformContext()) == "UNKNOWN"


def test_date_parse_formats_and_invalid():
    assert str(apply_rule("date_parse", {"formats": ["%Y/%m/%d"]}, "2024/02/03", {}, TransformContext())) == "2024-02-03"
    with pytest.raises(Exception):
        apply_rule("date_parse", {"formats": ["%Y-%m-%d"]}, "2024-13-45", {}, TransformContext())


def test_phone_normalize_and_code_normalize():
    assert apply_rule("phone_normalize", {}, "+86 138-0000-1111", {}, TransformContext()) == "13800001111"
    assert apply_rule("phone_normalize", {}, "008613800001111", {}, TransformContext()) == "13800001111"
    assert apply_rule("normalize_code", {"prefix": "C", "width": 6}, "c-12", {}, TransformContext()) == "C000012"
    assert apply_rule("normalize_code", {"prefix": "C", "width": 6}, "CUST000031", {}, TransformContext()) == "C000031"


def test_multi_value_split_and_concat():
    assert apply_rule("multi_value_split", {"separator": "|", "join": " / "}, "红|M|棉", {}, TransformContext()) == "红 / M / 棉"
    assert apply_rule("multi_value_split", {"separator": "|", "index": 1}, "红|M", {}, TransformContext()) == "M"
    row = {"省": "上海", "市": "上海市"}
    assert apply_rule("concat", {"fields": ["省", "市"], "separator": "-"}, None, row, TransformContext()) == "上海-上海市"


def test_expression_rule_sees_row_fields():
    ctx = TransformContext(allowed_fields={"first", "last"})
    out = apply_rule("expression", {"expr": "upper(first) + '.' + upper(last)"}, None, {"first": "a", "last": "b"}, ctx)
    assert out == "A.B"


def test_lookup_only_if_empty_and_fallback():
    ctx = TransformContext(lookups={"ds": {"C1": "KA"}})
    cfg = {"dataset": "ds", "key_field": "code", "value_field": "tier", "only_if_empty": True, "fallback_to_value": True}
    assert apply_rule("lookup", cfg, "", {"code": "C1"}, ctx) == "KA"
    assert apply_rule("lookup", cfg, "VIP", {"code": "C1"}, ctx) == "VIP"
    assert apply_rule("lookup", cfg, "", {"code": "C9"}, ctx) == ""


def test_run_chain_records_versions():
    ctx = TransformContext()
    rules = [
        {"id": "1", "rule_type": "trim", "config": {}, "version": 2},
        {"id": "2", "rule_type": "upper", "config": {}, "version": 1},
    ]
    value, applied = run_chain(" ab ", rules, {}, ctx)
    assert value == "AB"
    assert [a["version"] for a in applied] == [2, 1]


def test_config_validation_errors():
    with pytest.raises(ValidationRuleError):
        validate_config("regex_replace", {"pattern": "("})
    with pytest.raises(ValidationRuleError):
        validate_config("enum_map", {"mapping": {}})
    with pytest.raises(ValidationRuleError):
        validate_config("expression", {"expr": "__import__('os')"})
    with pytest.raises(ValidationRuleError):
        validate_config("unknown_rule", {})
    with pytest.raises(ValidationRuleError):
        validate_config("lookup", {"dataset": "x"})


def test_test_rule_reports_per_value_errors():
    results = simulate_rule("currency_parse", {}, ["10.00", "abc"])
    assert results[0]["ok"] and results[1]["ok"] is False
    assert results[1]["error"]


def test_func_catalog_does_not_expose_eval():
    assert "eval" not in FUNCS and "exec" not in FUNCS and "open" not in FUNCS
