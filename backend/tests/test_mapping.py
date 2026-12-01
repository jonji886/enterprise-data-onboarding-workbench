from __future__ import annotations


def test_suggestions_and_coverage(client, admin_headers, project, target_schema, ingested):
    schema = ingested["schema"]
    resp = client.post(
        "/api/v1/mappings/suggest",
        headers=admin_headers,
        json={"source_schema_id": schema["id"], "target_schema_id": target_schema["id"], "use_ai": True},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ai_status"] == "DISABLED"  # no LLM key configured in tests
    items = data["mappings"]
    pairs = {m["source_field"]: m["target_field"] for m in items}
    assert pairs["客户编号"] == "customer_code"
    assert pairs["客户名称"] == "customer_name"
    assert pairs["联系电话"] == "phone"
    assert pairs["信用额度"] == "credit_limit"
    for m in items:
        assert m["requires_confirmation"] is True
        assert m["status"] in ("SUGGESTED", "NEEDS_REVIEW")

    cov = client.get(
        f"/api/v1/mappings/coverage?source_schema_id={schema['id']}&target_schema_id={target_schema['id']}",
        headers=admin_headers,
    ).json()
    assert cov["ready"] is False
    assert "customer_code" in cov["missing_required"]

    ids = [m["id"] for m in items]
    resp = client.post("/api/v1/mappings/decisions", headers=admin_headers, json={"ids": ids, "status": "APPROVED"})
    assert resp.status_code == 200
    assert resp.json()["updated"] == len(ids)

    cov = client.get(
        f"/api/v1/mappings/coverage?source_schema_id={schema['id']}&target_schema_id={target_schema['id']}",
        headers=admin_headers,
    ).json()
    assert cov["ready"] is True
    assert cov["missing_required"] == []


def test_rejected_mapping_blocks_readiness(client, admin_headers, project, target_schema, ingested):
    schema = ingested["schema"]
    items = client.post(
        "/api/v1/mappings/suggest",
        headers=admin_headers,
        json={"source_schema_id": schema["id"], "target_schema_id": target_schema["id"], "use_ai": True},
    ).json()["mappings"]
    target_code = next(m for m in items if m["target_field"] == "customer_code")
    client.post("/api/v1/mappings/decisions", headers=admin_headers, json={"ids": [target_code["id"]], "status": "REJECTED"})
    cov = client.get(
        f"/api/v1/mappings/coverage?source_schema_id={schema['id']}&target_schema_id={target_schema['id']}",
        headers=admin_headers,
    ).json()
    assert cov["ready"] is False
    assert "customer_code" in cov["missing_required"]


def test_validation_rules_seeded_and_have_versions(client, admin_headers, target_schema):
    rules = client.get(f"/api/v1/target-schemas/{target_schema['id']}/validation-rules", headers=admin_headers).json()
    codes = {r["code"] for r in rules["items"]}
    assert {"CRM-REQ-CODE", "CRM-UNQ-CODE", "CRM-FMT-PHONE", "CRM-ENUM-TIER"} <= codes
    assert all(r["version"] >= 1 for r in rules["items"])
