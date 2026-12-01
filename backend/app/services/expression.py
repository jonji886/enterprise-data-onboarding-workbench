from __future__ import annotations

import ast
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.errors import RuleSandboxError

MAX_EXPRESSION_LENGTH = 500


def _to_decimal(v: Any) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, bool):
        return Decimal(1 if v else 0)
    try:
        return Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _regex_extract(value: Any, pattern: str, group: int = 0) -> str | None:
    m = re.search(pattern, str(value or ""))
    if not m:
        return None
    try:
        return m.group(group)
    except IndexError:
        return None


def _datefmt(value: Any, formats: Any = None, out: str = "%Y-%m-%d") -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, (date, datetime)):
        return value.strftime(out)
    fmts = formats if isinstance(formats, (list, tuple)) else ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]
    text = str(value).strip()
    for fmt in fmts:
        try:
            return datetime.strptime(text, fmt).strftime(out)
        except ValueError:
            continue
    return None


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _norm_code(value: Any, prefix: str = "C", width: int = 6) -> str | None:
    if value in (None, ""):
        return None
    digits = _digits(value)
    if not digits:
        return str(value).strip().upper()
    return f"{prefix}{digits.lstrip('0').zfill(width)}" if digits else None


def _phone_norm(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    text = re.sub(r"[\s\-\(\)]", "", text)
    if text.startswith("+86"):
        text = text[3:]
    elif text.startswith("0086"):
        text = text[4:]
    elif text.startswith("86") and len(text) == 13:
        text = text[2:]
    return text


def _to_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "y", "是", "有"}:
        return True
    if text in {"false", "0", "no", "n", "否", "无"}:
        return False
    return None


def _percent(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    is_pct = text.endswith("%")
    text = text.rstrip("%").replace(",", "")
    d = _to_decimal(text)
    if d is None:
        return None
    return d / Decimal(100) if is_pct else d


def _coalesce(*args: Any) -> Any:
    for a in args:
        if a is not None and a != "":
            return a
    return None


FUNCS: dict[str, Any] = {
    "len": lambda v: len(str(v or "")),
    "upper": lambda v: str(v).upper() if v is not None else None,
    "lower": lambda v: str(v).lower() if v is not None else None,
    "strip": lambda v: str(v).strip() if v is not None else None,
    "replace": lambda v, a, b: str(v).replace(a, b) if v is not None else None,
    "split": lambda v, sep=None: str(v).split(sep) if v is not None else [],
    "int": lambda v: int(_to_decimal(v)) if _to_decimal(v) is not None else None,
    "float": lambda v: float(_to_decimal(v)) if _to_decimal(v) is not None else None,
    "str": lambda v: None if v is None else str(v),
    "Decimal": _to_decimal,
    "abs": lambda v: abs(v) if isinstance(v, (int, float, Decimal)) else None,
    "min": min,
    "max": max,
    "round": round,
    "coalesce": _coalesce,
    "regex_extract": _regex_extract,
    "datefmt": _datefmt,
    "digits": _digits,
    "norm_code": _norm_code,
    "phone_norm": _phone_norm,
    "to_bool": _to_bool,
    "percent": _percent,
    "zfill": lambda v, w: str(v).zfill(int(w)) if v is not None else None,
    "concat": lambda *args: "".join(str(a) for a in args if a not in (None, "")),
}

_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.Call,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.IfExp,
    ast.List,
    ast.Tuple,
    ast.And,
    ast.Or,
    ast.Not,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
    ast.FloorDiv,
    ast.USub,
    ast.UAdd,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Is,
    ast.IsNot,
)

_SAFE_GLOBALS = {"__builtins__": {}, "None": None, "True": True, "False": False}


def validate_expression(expr: str, allowed_names: set[str] | None = None) -> ast.Expression:
    if not expr or len(expr) > MAX_EXPRESSION_LENGTH:
        raise RuleSandboxError("表达式为空或过长")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise RuleSandboxError(f"表达式语法错误: {exc.msg}") from exc

    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise RuleSandboxError(f"表达式包含不允许的语法: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCS:
                raise RuleSandboxError("表达式调用了未授权的函数")
            if node.keywords:
                raise RuleSandboxError("函数调用不允许关键字参数")
        if isinstance(node, ast.Name) and node.id not in FUNCS and node.id not in {"None", "True", "False"}:
            if allowed_names is not None and node.id not in allowed_names:
                raise RuleSandboxError(f"表达式引用了未知字段: {node.id}")
        if isinstance(node, ast.Attribute):
            raise RuleSandboxError("不允许属性访问")
    return tree


class CompiledExpression:
    def __init__(self, expr: str, allowed_names: set[str] | None = None):
        self.expr = expr
        self.tree = validate_expression(expr, allowed_names)
        self.code = compile(self.tree, "<rule>", "eval")

    def evaluate(self, context: dict[str, Any]) -> Any:
        scope = {**FUNCS, **context, "None": None, "True": True, "False": False}
        try:
            return eval(self.code, _SAFE_GLOBALS, scope)  # noqa: S307 - sandboxed AST validated above
        except Exception as exc:  # noqa: BLE001
            raise RuleSandboxError(f"表达式执行失败: {exc}") from exc
