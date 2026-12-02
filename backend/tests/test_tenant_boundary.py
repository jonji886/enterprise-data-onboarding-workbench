"""单租户边界与权限边界（P1）。

本系统当前定位是**单租户**演示/交付形态，`tenant_id` 是数据分区键而非完整多租户实现。
这些用例锁定两件事：
1. 数据不会跨租户串号（后端强制，不依赖前端隐藏按钮）；
2. 角色权限在后端生效（VIEWER 不能执行核对/回滚）。
"""

from __future__ import annotations

import uuid

from sqlalchemy import text

from app.core.db import SessionLocal, engine
from app.core.security import hash_password
from app.models import Tenant, User


def _other_tenant_headers(client, role: str = "ADMIN") -> dict[str, str]:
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
                role=role,
            )
        )
        db.commit()
    token = client.post("/api/v1/auth/login", json={"email": email, "password": "Other1234!"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _batch_with_recon(client, headers, pipeline) -> tuple[dict, dict]:
    batch = client.post(
        f"/api/v1/projects/{pipeline['project']['id']}/migrations",
        headers=headers,
        json={"target_schema_id": pipeline["target"]["id"], "idempotency_key": f"tb-{uuid.uuid4().hex}"},
    ).json()
    result = client.post(f"/api/v1/migrations/{batch['id']}/reconciliation", headers=headers)
    assert result.status_code == 201, result.text
    return batch, result.json()


def test_batch_and_reconciliation_are_tenant_scoped(client, admin_headers, ready_pipeline):
    """跨租户访问批次、核对运行、差异、导出都必须 404（不能泄露存在性）。"""
    batch, recon = _batch_with_recon(client, admin_headers, ready_pipeline)
    other = _other_tenant_headers(client)

    for path in (
        f"/api/v1/migrations/{batch['id']}/reconciliation",
        f"/api/v1/reconciliation/runs/{recon['run_id']}",
        f"/api/v1/reconciliation/runs/{recon['run_id']}/differences",
        f"/api/v1/reconciliation/runs/{recon['run_id']}/export.csv",
        f"/api/v1/migrations/{batch['id']}/records",
    ):
        resp = client.get(path, headers=other)
        assert resp.status_code == 404, f"{path} 泄露了其他租户数据：{resp.status_code}"

    # 跨租户也不能触发核对
    resp = client.post(f"/api/v1/migrations/{batch['id']}/reconciliation", headers=other)
    assert resp.status_code == 404


def test_reconciliation_runs_carry_tenant_of_batch(client, admin_headers, ready_pipeline):
    batch, recon = _batch_with_recon(client, admin_headers, ready_pipeline)
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "select r.tenant_id, b.tenant_id from reconciliation_runs r "
                "join migration_batches b on b.id = r.batch_id where r.id = :r"
            ),
            {"r": uuid.UUID(recon["run_id"])},
        ).one()
    assert row[0] == row[1], "核对运行必须继承批次的租户归属"


def test_viewer_cannot_run_reconciliation(client, viewer_headers, ready_pipeline):
    batch = client.post(
        f"/api/v1/projects/{ready_pipeline['project']['id']}/migrations",
        headers={"Authorization": viewer_headers["Authorization"]},
        json={"target_schema_id": ready_pipeline["target"]["id"]},
    )
    # VIEWER 连创建批次都不允许（后端 403，与前端按钮是否展示无关）
    assert batch.status_code == 403, batch.text

    admin_batch = client.post(
        f"/api/v1/projects/{ready_pipeline['project']['id']}/migrations",
        headers={"Authorization": _admin_token(client)},
        json={"target_schema_id": ready_pipeline["target"]["id"], "idempotency_key": f"v-{uuid.uuid4().hex}"},
    ).json()
    resp = client.post(f"/api/v1/migrations/{admin_batch['id']}/reconciliation", headers=viewer_headers)
    assert resp.status_code == 403, resp.text


def _admin_token(client) -> str:
    login = client.post("/api/v1/auth/login", json={"email": "admin@demo.local", "password": "Demo1234!"})
    return f"Bearer {login.json()['access_token']}"


def test_engineer_can_reconcile_but_cannot_rollback(client, engineer_headers, ready_pipeline):
    batch = client.post(
        f"/api/v1/projects/{ready_pipeline['project']['id']}/migrations",
        headers=engineer_headers,
        json={"target_schema_id": ready_pipeline["target"]["id"], "idempotency_key": f"e-{uuid.uuid4().hex}"},
    ).json()
    assert client.post(f"/api/v1/migrations/{batch['id']}/reconciliation", headers=engineer_headers).status_code == 201
    rollback = client.post(
        f"/api/v1/migrations/{batch['id']}/rollback", headers=engineer_headers, json={"confirm": True}
    )
    assert rollback.status_code == 403, "回滚必须限定 ADMIN"


def test_reconciliation_tables_carry_partition_keys():
    """tenant_id 只是分区键：核对运行带 tenant_id，明细通过 run_id 归属，便于按租户清理。"""
    with engine.connect() as conn:
        def cols(table: str) -> set[str]:
            return {
                r[0]
                for r in conn.execute(
                    text("select column_name from information_schema.columns where table_name = :t"),
                    {"t": table},
                ).all()
            }

        run_cols = cols("reconciliation_runs")
        diff_cols = cols("reconciliation_differences")
    assert {"tenant_id", "project_id", "batch_id"} <= run_cols
    assert {"run_id", "project_id", "batch_id"} <= diff_cols
