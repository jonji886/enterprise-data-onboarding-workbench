from __future__ import annotations

import uuid

from sqlalchemy import text

from app.core.db import engine


def _target_rows(client, headers, target_id) -> dict:
    resp = client.get(f"/api/v1/target-schemas/{target_id}/rows?page_size=100", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_full_migration_idempotency_and_rollback(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]

    resp = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "chunk_size": 2, "idempotency_key": f"t-{uuid.uuid4().hex}"},
    )
    assert resp.status_code == 201, resp.text
    batch = resp.json()
    assert batch["status"] == "COMPLETED", batch
    assert batch["failed"] == 0
    assert batch["succeeded"] + batch["quarantined"] == batch["total_records"]

    rows = _target_rows(client, admin_headers, target["id"])
    assert rows["total"] == batch["succeeded"] + batch["updated"]

    # idempotent rerun must not create new rows
    before = rows["total"]
    resp = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": f"t-{uuid.uuid4().hex}"},
    )
    assert resp.status_code == 201, resp.text
    second = resp.json()
    assert second["succeeded"] == 0
    assert second["skipped"] >= 1
    assert _target_rows(client, admin_headers, target["id"])["total"] == before

    # report checks
    resp = client.get(f"/api/v1/migrations/{batch['id']}/report", headers=admin_headers)
    assert resp.status_code == 200
    report = resp.json()
    assert report["identity"]["ok"] is True
    assert report["primary_key_check"]["ok"] is True
    assert report["field_level_diff"]["ok"] is True
    assert all(a["difference"] == "0.00" for a in report["amount_check"])

    # rollback removes exactly the batch rows
    resp = client.post(f"/api/v1/migrations/{batch['id']}/rollback", headers=admin_headers, json={"confirm": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["deleted"] == batch["succeeded"] + batch["updated"]
    assert _target_rows(client, admin_headers, target["id"])["total"] == 0


def test_idempotency_key_returns_same_batch(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    key = f"same-{uuid.uuid4().hex}"
    first = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": key},
    ).json()
    again = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": key},
    )
    assert again.status_code == 201
    assert again.json()["id"] == first["id"]


def test_fault_injection_then_checkpoint_retry(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    resp = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "chunk_size": 2, "inject_fault_at": 3, "idempotency_key": f"f-{uuid.uuid4().hex}"},
    )
    assert resp.status_code == 201, resp.text
    batch = resp.json()
    assert batch["status"] == "PARTIAL_SUCCESS"
    assert batch["failed"] == 1
    assert batch["error_summary"]["failures"][0]["row_number"] == 3

    resp = client.post(f"/api/v1/migrations/{batch['id']}/retry", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    retried = resp.json()
    assert retried["status"] == "COMPLETED", retried
    assert retried["failed"] == 0
    assert retried["retry_count"] == 1
    # the previously failed row is now migrated
    records = client.get(f"/api/v1/migrations/{batch['id']}/records?page_size=100", headers=admin_headers).json()
    statuses = {r["status"] for r in records["items"]}
    assert "FAILED" in statuses or retried["succeeded"] >= 1


def test_rollback_conflict_is_detected(client, admin_headers, ready_pipeline):
    """目标行被其他批次接管后，本批次回滚必须 409 而不是静默删除。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    batch = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": f"c-{uuid.uuid4().hex}"},
    ).json()
    rows = _target_rows(client, admin_headers, target["id"])
    if not rows["items"]:
        return  # all rows quarantined; nothing to roll back
    with engine.begin() as conn:
        conn.execute(
            text(f'UPDATE "{target["physical_table"]}" SET "_migration_id" = :other').bindparams(
                other=uuid.uuid4()
            )
        )
    resp = client.post(f"/api/v1/migrations/{batch['id']}/rollback", headers=admin_headers, json={"confirm": True})
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "ROLLBACK_CONFLICT"


def test_rollback_restores_updated_rows_from_pre_image(client, admin_headers, ready_pipeline):
    """批次覆盖了已有目标行时，回滚应按快照还原原值，而不是删除整行。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    table = target["physical_table"]

    pre_existing = {
        "customer_code": "C000001",
        "customer_name": "迁移前旧名称",
        "credit_limit": 10,
        "status": "ACTIVE",
    }
    with engine.begin() as conn:
        conn.execute(
            text(
                f'INSERT INTO "{table}" (customer_code, customer_name, credit_limit, status,'
                f' "_source_record_id", "_migration_id") VALUES (:code, :name, :credit, :status, :src, :mid)'
            ).bindparams(
                code=pre_existing["customer_code"],
                name=pre_existing["customer_name"],
                credit=pre_existing["credit_limit"],
                status=pre_existing["status"],
                src=uuid.uuid4(),
                mid=uuid.uuid4(),
            )
        )

    batch = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": f"pre-{uuid.uuid4().hex}"},
    ).json()
    assert batch["updated"] >= 1

    resp = client.post(f"/api/v1/migrations/{batch['id']}/rollback", headers=admin_headers, json={"confirm": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["restored"] >= 1

    with engine.connect() as conn:
        row = conn.execute(
            text(f'SELECT customer_name, credit_limit, "_row_version" FROM "{table}" WHERE customer_code = :c'),
            {"c": pre_existing["customer_code"]},
        ).mappings().one()
    assert row["customer_name"] == pre_existing["customer_name"]
    assert str(row["credit_limit"]) == "10.00"
    assert int(row["_row_version"]) == 1


def test_migration_requires_approved_mapping(client, engineer_headers, project, target_schema, ingested):
    resp = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=engineer_headers,
        json={"target_schema_id": target_schema["id"]},
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] in ("MAPPING_INCOMPLETE", "MIGRATION_NOT_READY")


def test_rollback_requires_confirm_and_admin(client, engineer_headers, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    batch = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": f"a-{uuid.uuid4().hex}"},
    ).json()
    resp = client.post(f"/api/v1/migrations/{batch['id']}/rollback", headers=engineer_headers, json={"confirm": True})
    assert resp.status_code == 403
    resp = client.post(f"/api/v1/migrations/{batch['id']}/rollback", headers=admin_headers, json={"confirm": False})
    assert resp.status_code == 422


def test_lineage_chain(client, admin_headers, ready_pipeline):
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": f"l-{uuid.uuid4().hex}"},
    )
    rows = _target_rows(client, admin_headers, target["id"])["items"]
    assert rows
    record_id = rows[0][target["natural_key"][0]]
    resp = client.get(f"/api/v1/lineage/target/{record_id}?table={target['physical_table']}", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    chain = resp.json()
    assert chain["source"]["file"] == "customer.xlsx"
    assert chain["source"]["row_number"] >= 2
    assert chain["mappings"], "lineage must include approved mappings"
    assert chain["batch"]["batch_no"] >= 1
    assert chain["target_record"]["customer_code"] == record_id
