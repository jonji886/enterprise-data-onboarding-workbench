from __future__ import annotations

import uuid


def _migrate(client, headers, project_id, target_id, **extra) -> dict:
    resp = client.post(
        f"/api/v1/projects/{project_id}/migrations",
        headers=headers,
        json={"target_schema_id": target_id, "idempotency_key": f"r-{uuid.uuid4().hex}", **extra},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_report_identity_equation_holds(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    batch = _migrate(client, admin_headers, project["id"], target["id"])
    report = client.get(f"/api/v1/migrations/{batch['id']}/report", headers=admin_headers).json()

    counts = report["counts"]
    accounted = (
        counts["succeeded"] + counts["updated"] + counts["failed"] + counts["skipped_duplicate"] + counts["quarantined"]
    )
    assert counts["source_total"] == accounted
    assert report["identity"]["ok"] is True
    assert report["identity"]["difference"] == 0


def test_report_detects_missing_and_extra_rows(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    batch = _migrate(client, admin_headers, project["id"], target["id"])
    # 人为删掉一条目标行，核对必须发现缺失
    from sqlalchemy import text

    from app.core.db import engine

    with engine.begin() as conn:
        row = conn.execute(
            text(f'SELECT id FROM "{target["physical_table"]}" ORDER BY id LIMIT 1')
        ).first()
        assert row is not None
        conn.execute(text(f'DELETE FROM "{target["physical_table"]}" WHERE id = :id'), {"id": row[0]})

    report = client.get(f"/api/v1/migrations/{batch['id']}/report", headers=admin_headers).json()
    assert report["primary_key_check"]["ok"] is False
    assert report["primary_key_check"]["missing_count"] == 1


def test_report_amount_sum_uses_decimal(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    batch = _migrate(client, admin_headers, project["id"], target["id"])
    report = client.get(f"/api/v1/migrations/{batch['id']}/report", headers=admin_headers).json()
    assert report["amount_check"], "存在 decimal 字段时必须做金额汇总核对"
    for item in report["amount_check"]:
        assert item["difference"] == "0.00"
        assert item["source_total"] == item["target_total"]


def test_report_markdown_is_downloadable(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    batch = _migrate(client, admin_headers, project["id"], target["id"])
    resp = client.get(f"/api/v1/migrations/{batch['id']}/report.md", headers=admin_headers)
    assert resp.status_code == 200
    assert "text/markdown" in resp.headers["content-type"]
    body = resp.text
    assert "迁移核对报告" in body
    assert "恒等式" in body or "identity" in body.lower()


def test_project_summary_reflects_real_batches(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    batch = _migrate(client, admin_headers, project["id"], target["id"])
    summary = client.get(f"/api/v1/projects/{project['id']}/reports/summary", headers=admin_headers).json()
    assert summary["batches"] >= 1
    assert summary["records_migrated"] == batch["succeeded"] + batch["updated"]


def test_archived_project_is_read_only_for_engineer(client, admin_headers, engineer_headers, project):
    resp = client.delete(f"/api/v1/projects/{project['id']}", headers=admin_headers)
    assert resp.status_code == 200
    detail = client.get(f"/api/v1/projects/{project['id']}", headers=admin_headers).json()
    assert detail["status"] == "ARCHIVED"

    # 归档后普通工程师不能继续改项目
    resp = client.patch(f"/api/v1/projects/{project['id']}", headers=engineer_headers, json={"name": "改名"})
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "PROJECT_ARCHIVED"

    resp = client.post(f"/api/v1/projects/{project['id']}/target-schemas", headers=engineer_headers, json={"template_code": "crm", "entity": "customer"})
    assert resp.status_code == 409, resp.text


def test_dashboard_aggregates_only_effective_batches(client, admin_headers, ready_pipeline):
    project, target = ready_pipeline["project"], ready_pipeline["target"]
    batch = _migrate(client, admin_headers, project["id"], target["id"])
    client.post(f"/api/v1/migrations/{batch['id']}/rollback", headers=admin_headers, json={"confirm": True})
    dash = client.get("/api/v1/dashboard/summary", headers=admin_headers).json()
    # 回滚后的批次不应计入已迁移记录数
    assert dash["records_migrated"] == 0
    assert dash["projects"] >= 1
    assert any(b["status"] == "ROLLED_BACK" for b in dash["recent_batches"]) or dash["recent_batches"]
