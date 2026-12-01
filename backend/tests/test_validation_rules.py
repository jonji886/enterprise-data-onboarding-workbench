from __future__ import annotations

import pytest


def _new_rule(client, headers, target_id, **body):
    payload = {
        "code": body.pop("code", "T-RULE"),
        "name": body.pop("name", "测试规则"),
        "severity": body.pop("severity", "ERROR"),
        "target_fields": body.pop("target_fields", []),
        "config": body.pop("config", {}),
        **body,
    }
    return client.post(f"/api/v1/target-schemas/{target_id}/validation-rules", headers=headers, json=payload)


def _run(client, headers, project_id, target_id) -> dict:
    resp = client.post(
        f"/api/v1/projects/{project_id}/validation-runs",
        headers=headers,
        json={"target_schema_id": target_id},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _quarantine(client, headers, project_id, run_id=None) -> dict:
    url = f"/api/v1/projects/{project_id}/quarantine?page_size=100"
    if run_id:
        url += f"&run_id={run_id}"
    resp = client.get(url, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_validation_catalog_exposes_eight_rule_types(client, admin_headers, ready_pipeline):
    resp = client.get(f"/api/v1/target-schemas/{ready_pipeline['target']['id']}/validation-rules", headers=admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body["types"]) == {
        "required",
        "unique",
        "regex",
        "range",
        "enum",
        "cross_field",
        "foreign_key",
        "expression",
    }
    codes = {r["code"] for r in body["items"]}
    assert {"CRM-REQ-CODE", "CRM-UNQ-CODE", "CRM-FMT-PHONE", "CRM-RNG-CREDIT"} <= codes


def test_validation_run_groups_failures_by_rule(client, admin_headers, ready_pipeline):
    run = ready_pipeline["validation"]
    assert run["status"] == "COMPLETED"
    assert run["rows_total"] == 4
    assert run["summary"]["failures_by_rule"], "运行摘要必须按规则分组统计"
    # 每一类失败的计数都来自真实执行，必须与总失败数自洽
    assert sum(run["summary"]["failures_by_rule"].values()) >= run["rows_quarantined"]


def test_transform_failure_is_recorded_without_rule_id(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    run = ready_pipeline["validation"]
    items = client.get(
        f"/api/v1/projects/{project['id']}/validation-results?run_id={run['id']}&page_size=100",
        headers=admin_headers,
    ).json()["items"]
    transform_failures = [i for i in items if i["rule_code"] == "TRANSFORM"]
    assert transform_failures, "清洗阶段失败的行必须单独记录（rule_id 为空）"
    row_numbers = {i["row_number"] for i in _quarantine(client, admin_headers, project["id"])["items"]}
    for item in transform_failures:
        assert item["is_quarantined"] is True


def test_range_rule_flags_negative_credit_limit(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    resp = _new_rule(
        client,
        admin_headers,
        target["id"],
        code="T-RANGE-CREDIT",
        rule_type="range",
        target_fields=["credit_limit"],
        config={"min": 0, "max": 100000000},
    )
    assert resp.status_code == 201, resp.text
    run = _run(client, admin_headers, project["id"], target["id"])
    assert run["summary"]["failures_by_rule"].get("T-RANGE-CREDIT", 0) >= 1
    rows = _quarantine(client, admin_headers, project["id"], run["id"])
    assert any(item["row_number"] == 5 for item in rows["items"])  # 第 5 行额度 -100


def test_enum_rule_flags_unexpected_status(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    resp = _new_rule(
        client,
        admin_headers,
        target["id"],
        code="T-ENUM-STATUS",
        rule_type="enum",
        target_fields=["status"],
        config={"allowed": ["ACTIVE"]},
    )
    assert resp.status_code == 201, resp.text
    run = _run(client, admin_headers, project["id"], target["id"])
    assert run["summary"]["failures_by_rule"].get("T-ENUM-STATUS", 0) >= 1


def test_expression_rule_is_sandboxed(client, admin_headers, ready_pipeline):
    target = ready_pipeline["target"]
    ok = _new_rule(
        client,
        admin_headers,
        target["id"],
        code="T-EXPR-OK",
        rule_type="expression",
        target_fields=["credit_limit"],
        config={"expression": "credit_limit is None or credit_limit < 1000000"},
    )
    assert ok.status_code == 201, ok.text
    bad = _new_rule(
        client,
        admin_headers,
        target["id"],
        code="T-EXPR-BAD",
        rule_type="expression",
        target_fields=["credit_limit"],
        config={"expression": "__import__('os').system('id')"},
    )
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "VALIDATION_FAILED"


@pytest.mark.parametrize(
    "rule_type,target_fields,config",
    [
        ("required", ["not_a_field"], {}),
        ("regex", ["phone"], {"pattern": "([a-z"}),
        ("range", ["credit_limit"], {}),
        ("enum", ["status"], {"allowed": []}),
        ("foreign_key", ["region"], {"ref_table": "tgt; DROP TABLE x", "ref_column": "id"}),
        ("expression", ["credit_limit"], {"expression": "credit_limit.__class__"}),
        ("unknown_type", ["status"], {}),
    ],
)
def test_invalid_rule_configs_are_rejected(client, admin_headers, ready_pipeline, rule_type, target_fields, config):
    resp = _new_rule(
        client,
        admin_headers,
        ready_pipeline["target"]["id"],
        code=f"T-BAD-{rule_type}",
        rule_type=rule_type,
        target_fields=target_fields,
        config=config,
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "VALIDATION_FAILED"


def test_waive_clears_quarantine_for_a_row(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    run = ready_pipeline["validation"]
    before = _quarantine(client, admin_headers, project["id"], run["id"])
    assert before["total"] >= 1
    target_result = before["items"][0]
    resp = client.post(
        f"/api/v1/validation-results/{target_result['id']}/waive",
        headers=admin_headers,
        json={"reason": "客户已确认该值可接受"},
    )
    assert resp.status_code == 200, resp.text
    after = _quarantine(client, admin_headers, project["id"], run["id"])
    assert after["total"] == before["total"] - 1


def test_quarantined_rows_are_not_migrated(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    resp = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": "quarantine-guard"},
    )
    assert resp.status_code == 201, resp.text
    batch = resp.json()
    assert batch["quarantined"] >= 1
    assert batch["succeeded"] + batch["quarantined"] == batch["total_records"]
    rows = client.get(f"/api/v1/target-schemas/{target['id']}/rows?page_size=100", headers=admin_headers).json()
    assert rows["total"] == batch["succeeded"] + batch["updated"]
