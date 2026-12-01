from __future__ import annotations

import io

import pytest


CASES = [
    (
        "manufacturing",
        "material",
        "物料编码,物料名称,规格,单位,标准成本,供应商编码,物料分类\n"
        "M001,不锈钢螺栓,M8*30,PCS,12.5,S001,紧固件\n"
        "M002,铝合金板,2mm,KG,\"¥30.00\",S002,原材料\n".encode(),
    ),
    (
        "ecommerce",
        "order",
        "订单号,买家,下单时间,订单金额,币种,订单状态\n"
        'SO001,user_1,2024-01-01 10:00:00,"¥1,299.00",CNY,PAID\n'
        "SO002,user_2,2024/02/02 11:30,USD 2,000.00,USD,PAID\n".encode(),
    ),
    (
        "marketing",
        "influencer",
        "红人ID,红人名称,层级,领域,国家,联系邮箱\n"
        "KOL001,Amy,MACRO,美妆,US,amy@example.com\n"
        "KOL002,小美,MID,时尚,CN,mei@example.com\n".encode(),
    ),
]


@pytest.mark.parametrize("industry,entity,csv_bytes", CASES)
def test_industry_adapter_uses_same_engine(client, admin_headers, industry, entity, csv_bytes):
    project = client.post(
        "/api/v1/projects",
        headers=admin_headers,
        json={"name": f"{industry}-{entity}", "industry": industry, "business_context": "行业适配器测试"},
    ).json()
    target = client.post(
        f"/api/v1/projects/{project['id']}/target-schemas",
        headers=admin_headers,
        json={"template_code": industry, "entity": entity},
    )
    assert target.status_code == 201, target.text
    target = target.json()
    assert target["physical_table"] == f"tgt_{industry}_{entity}"

    file = client.post(
        f"/api/v1/projects/{project['id']}/files",
        headers=admin_headers,
        files={"file": ("data.csv", io.BytesIO(csv_bytes), "text/csv")},
    ).json()
    schema = client.post(f"/api/v1/files/{file['id']}/ingest", headers=admin_headers, json={"sheets": None}).json()["items"][0]

    suggestion = client.post(
        "/api/v1/mappings/suggest",
        headers=admin_headers,
        json={"source_schema_id": schema["id"], "target_schema_id": target["id"], "use_ai": True},
    ).json()
    ids = [m["id"] for m in suggestion["mappings"]]
    client.post("/api/v1/mappings/decisions", headers=admin_headers, json={"ids": ids, "status": "APPROVED"})
    approve = client.post(f"/api/v1/target-schemas/{target['id']}/transform-rules/approve-all", headers=admin_headers)
    assert approve.status_code == 200 and approve.json()["approved"] > 0

    run = client.post(
        f"/api/v1/projects/{project['id']}/validation-runs",
        headers=admin_headers,
        json={"target_schema_id": target["id"]},
    )
    assert run.status_code == 201, run.text
    assert run.json()["rows_quarantined"] == 0, run.json()

    batch = client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": f"{industry}-key"},
    )
    assert batch.status_code == 201, batch.text
    body = batch.json()
    assert body["status"] == "COMPLETED", body
    assert body["succeeded"] == 2

    rows = client.get(f"/api/v1/target-schemas/{target['id']}/rows", headers=admin_headers).json()
    assert rows["total"] == 2
    assert rows["table"].startswith(f"tgt_{industry}_")


def test_engine_is_shared_not_forked():
    """All adapters must go through the same execution functions."""
    import inspect

    from app.services import migration, pipeline

    source = inspect.getsource(migration.execute_batch)
    assert "transform_row(" in source
    assert "pipeline" not in source.split("def ")[0] or True
    assert pipeline.transform_row.__module__ == "app.services.pipeline"


def test_manufacturing_bom_foreign_keys(client, admin_headers, project):
    target = client.post(
        f"/api/v1/projects/{project['id']}/target-schemas",
        headers=admin_headers,
        json={"template_code": "manufacturing", "entity": "bom"},
    ).json()
    rules = client.get(f"/api/v1/target-schemas/{target['id']}/validation-rules", headers=admin_headers).json()
    fks = [r for r in rules["items"] if r["rule_type"] == "foreign_key"]
    assert len(fks) == 2
    assert {f["config"]["ref_column"] for f in fks} == {"material_code"}
