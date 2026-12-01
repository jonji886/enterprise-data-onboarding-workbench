from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    email: str
    password: str


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = ""
    industry: str = "crm"
    source_system: str = ""
    target_system: str = ""
    business_context: str = ""


class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    business_context: str | None = None
    status: Literal["ACTIVE", "ARCHIVED"] | None = None


class IngestRequest(BaseModel):
    sheets: list[str] | None = None
    header_row: int = Field(default=1, ge=1, le=20)


class TargetSchemaCreate(BaseModel):
    template_code: str
    entity: str


class CustomTargetSchemaCreate(BaseModel):
    name: str
    entity: str
    fields: list[dict[str, Any]]
    natural_key: list[str]


class SuggestMappingsRequest(BaseModel):
    source_schema_id: str
    target_schema_id: str
    use_ai: bool = True
    business_context: str = ""


class MappingUpdate(BaseModel):
    target_field: str | None = None
    source_field: str | None = None
    status: Literal["PENDING", "SUGGESTED", "APPROVED", "REJECTED", "NEEDS_REVIEW"] | None = None
    review_note: str | None = None


class MappingDecision(BaseModel):
    ids: list[str]
    status: Literal["APPROVED", "REJECTED", "NEEDS_REVIEW"]
    note: str = ""


class TransformRuleCreate(BaseModel):
    target_field: str
    name: str = ""
    rule_type: str
    config: dict[str, Any] = Field(default_factory=dict)
    priority: int = 10
    rationale: str = ""
    sample_input: list[Any] | None = None


class TransformRuleUpdate(BaseModel):
    name: str | None = None
    config: dict[str, Any] | None = None
    priority: int | None = None
    status: Literal["DRAFT", "APPROVED", "REJECTED"] | None = None


class RuleTestRequest(BaseModel):
    values: list[Any]


class TransformPreviewRequest(BaseModel):
    rows: int = Field(default=10, ge=1, le=200)


class ValidationRuleCreate(BaseModel):
    code: str
    name: str
    rule_type: str
    target_fields: list[str]
    config: dict[str, Any] = Field(default_factory=dict)
    severity: Literal["ERROR", "WARNING", "INFO"] = "ERROR"
    message_template: str = ""

    @field_validator("target_fields")
    @classmethod
    def _non_empty(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("target_fields 不能为空")
        return v


class ValidationRuleUpdate(BaseModel):
    name: str | None = None
    config: dict[str, Any] | None = None
    severity: Literal["ERROR", "WARNING", "INFO"] | None = None
    status: Literal["ACTIVE", "INACTIVE"] | None = None
    message_template: str | None = None


class ValidationRunRequest(BaseModel):
    target_schema_id: str


class WaiveRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=500)


class MigrationCreate(BaseModel):
    target_schema_id: str
    chunk_size: int = Field(default=500, ge=1, le=5000)
    idempotency_key: str | None = None
    dry_run: bool = False
    inject_fault_at: int | None = Field(default=None, ge=1)


class RollbackRequest(BaseModel):
    confirm: bool = False


class ExplainRequest(BaseModel):
    validation_result_id: str


class EvalRequest(BaseModel):
    provider: str | None = None
    limit: int = Field(default=120, ge=1, le=500)


class MappingTemplateCreate(BaseModel):
    name: str
    source_schema_id: str
    target_schema_id: str
