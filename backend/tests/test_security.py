from __future__ import annotations

import json
import uuid

from sqlalchemy import select

from app.core.db import SessionLocal
from app.core.masking import mask_value
from app.core.security import hash_password
from app.models import Tenant, User


def _create_other_tenant_user() -> str:
    with SessionLocal() as db:
        tenant = Tenant(name="Other Corp", slug=f"other-{uuid.uuid4().hex[:6]}")
        db.add(tenant)
        db.flush()
        email = f"other-{uuid.uuid4().hex[:6]}@example.com"
        db.add(
            User(
                tenant_id=tenant.id,
                email=email,
                full_name="Other User",
                hashed_password=hash_password("Other1234!"),
                role="ADMIN",
            )
        )
        db.commit()
        return email


def test_viewer_is_readonly(client, viewer_headers, project):
    resp = client.get("/api/v1/projects", headers=viewer_headers)
    assert resp.status_code == 200
    resp = client.post("/api/v1/projects", headers=viewer_headers, json={"name": "hack", "industry": "crm"})
    assert resp.status_code == 403
    resp = client.post(f"/api/v1/projects/{project['id']}/files", headers=viewer_headers)
    assert resp.status_code == 403


def test_unauthenticated_is_rejected(client):
    assert client.get("/api/v1/projects").status_code == 401
    assert client.get("/api/v1/projects", headers={"Authorization": "Bearer forged.token"}).status_code == 401


def test_cross_tenant_isolation(client, project, ingested):
    email = _create_other_tenant_user()
    token = client.post("/api/v1/auth/login", json={"email": email, "password": "Other1234!"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get(f"/api/v1/projects/{project['id']}", headers=headers).status_code == 404
    assert client.get(f"/api/v1/files/{ingested['file']['id']}", headers=headers).status_code == 404
    assert client.get(f"/api/v1/source-schemas/{ingested['schema']['id']}/profile", headers=headers).status_code == 404
    assert client.get("/api/v1/projects", headers=headers).json()["total"] == 0


def test_rule_field_injection_rejected(client, admin_headers, target_schema):
    resp = client.post(
        f"/api/v1/target-schemas/{target_schema['id']}/transform-rules",
        headers=admin_headers,
        json={
            "target_field": 'customer_code"; DROP TABLE users; --',
            "rule_type": "trim",
            "config": {},
        },
    )
    assert resp.status_code == 422


def test_expression_injection_rejected(client, admin_headers, target_schema):
    resp = client.post(
        f"/api/v1/target-schemas/{target_schema['id']}/transform-rules",
        headers=admin_headers,
        json={
            "target_field": "customer_name",
            "rule_type": "expression",
            "config": {"expr": "__import__('os').system('id')"},
        },
    )
    assert resp.status_code == 422
    assert "未授权" in resp.json()["error"]["message"] or "不允许" in resp.json()["error"]["message"]


def test_foreign_key_rule_rejects_bad_identifier(client, admin_headers, target_schema):
    resp = client.post(
        f"/api/v1/target-schemas/{target_schema['id']}/validation-rules",
        headers=admin_headers,
        json={
            "code": "BAD-FK",
            "name": "bad",
            "rule_type": "foreign_key",
            "target_fields": ["customer_code"],
            "config": {"ref_table": "users; DROP TABLE users", "ref_column": "id"},
        },
    )
    assert resp.status_code == 422


def test_pii_is_masked_in_validation_details(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    run_id = ready_pipeline["validation"]["id"]
    results = client.get(
        f"/api/v1/projects/{project['id']}/validation-results?run_id={run_id}&page_size=100", headers=admin_headers
    ).json()
    phone_results = [r for r in results["items"] if r["rule_code"] == "CRM-FMT-PHONE"]
    assert phone_results
    for r in phone_results:
        value = str(r["details"].get("value") or "")
        assert "13800001111" not in value and "13800004444" not in value, f"raw phone leaked: {value}"
        assert "****" in value or value == ""


def test_audit_log_contains_no_raw_phone(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    audits = client.get(f"/api/v1/projects/{project['id']}/audit-logs?page_size=100", headers=admin_headers).json()
    serialized = json.dumps(audits, ensure_ascii=False)
    assert "13800001111" not in serialized
    assert "audit entries exist" and audits["total"] > 0


def test_mask_helpers():
    assert mask_value("phone", "13800001111") == "138****1111"
    assert mask_value("email", "alice@example.com") == "a***@example.com"
    assert mask_value("id_card", "310101199001011234").startswith("3101")
    assert mask_value("bank_card", "6222021234567890").startswith("****")
