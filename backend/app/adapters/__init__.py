from __future__ import annotations

from app.adapters import crm, ecommerce, manufacturing, marketing
from app.adapters.base import EntitySpec

SPECS: dict[tuple[str, str], EntitySpec] = {}
INDUSTRIES: dict[str, str] = {
    "crm": "CRM / 客户主数据（演示）",
    "manufacturing": "制造业",
    "ecommerce": "电商",
    "marketing": "红人营销",
}

for module in (crm, manufacturing, ecommerce, marketing):
    for spec in module.SPECS:
        SPECS[(spec.industry, spec.entity)] = spec


def get_spec(industry: str, entity: str) -> EntitySpec:
    try:
        return SPECS[(industry, entity)]
    except KeyError as exc:
        raise KeyError(f"unknown template {industry}/{entity}") from exc


def list_templates() -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for (industry, _entity), spec in SPECS.items():
        grouped.setdefault(industry, []).append(
            {
                "entity": spec.entity,
                "name": spec.name,
                "description": spec.description,
                "field_count": len(spec.fields),
                "natural_key": spec.natural_key,
                "physical_table": spec.physical_table,
            }
        )
    return [
        {"code": code, "name": name, "entities": grouped.get(code, [])}
        for code, name in INDUSTRIES.items()
        if grouped.get(code)
    ]
