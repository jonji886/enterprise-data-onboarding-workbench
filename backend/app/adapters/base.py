from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EntitySpec:
    """Declarative description of a migration target. No execution logic here."""

    industry: str
    entity: str
    name: str
    description: str
    fields: list[dict[str, Any]]
    natural_key: list[str]
    aliases: dict[str, list[str]] = field(default_factory=dict)
    transform_rules: list[dict[str, Any]] = field(default_factory=list)
    validation_rules: list[dict[str, Any]] = field(default_factory=list)

    @property
    def physical_table(self) -> str:
        return f"tgt_{self.industry}_{self.entity}"

    def to_template(self) -> dict[str, Any]:
        return {
            "code": self.industry,
            "entity": self.entity,
            "name": self.name,
            "description": self.description,
            "fields": self.fields,
            "natural_key": self.natural_key,
            "synonyms": self.aliases,
            "default_rules": {"transform": self.transform_rules, "validation": self.validation_rules},
        }


def f(
    name: str,
    type_: str,
    *,
    required: bool = False,
    description: str = "",
    aliases: list[str] | None = None,
    pii: bool = False,
    enum: list[str] | None = None,
    max_length: int | None = None,
    precision: int | None = None,
    scale: int | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "type": type_,
        "required": required,
        "description": description,
        "aliases": aliases or [],
        "pii": pii,
        "enum": enum,
        "max_length": max_length,
        "precision": precision,
        "scale": scale,
    }


def tr(target_field: str, rule_type: str, config: dict[str, Any] | None = None, name: str = "", priority: int = 10):
    return {
        "target_field": target_field,
        "rule_type": rule_type,
        "config": config or {},
        "name": name or f"{rule_type} on {target_field}",
        "priority": priority,
    }


def vr(
    code: str,
    name: str,
    rule_type: str,
    target_fields: list[str],
    config: dict[str, Any] | None = None,
    severity: str = "ERROR",
    message: str = "",
):
    return {
        "code": code,
        "name": name,
        "rule_type": rule_type,
        "target_fields": target_fields,
        "config": config or {},
        "severity": severity,
        "message_template": message,
    }
