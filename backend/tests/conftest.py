from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

os.environ["DATABASE_URL"] = "postgresql+psycopg://edow:edow_dev_pwd@localhost:5432/edow_test"
os.environ["STORAGE_DIR"] = "/tmp/edow-test-storage"
os.environ["APP_ENV"] = "test"
os.environ["AUTH_SECRET"] = "test-secret-key"
os.environ["AI_PROVIDER"] = "heuristic"
# 故障注入默认在生产/默认配置下关闭；测试需要显式打开（不依赖本地 .env 是否存在）
os.environ["ALLOW_FAULT_INJECTION"] = "true"
os.environ["SEED_DEMO_DATA"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    shutil.rmtree("/tmp/edow-test-storage", ignore_errors=True)
    Path("/tmp/edow-test-storage").mkdir(parents=True, exist_ok=True)
    with engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.commit()
    Base.metadata.create_all(engine)
    seed()
    yield
    engine.dispose()


_KEEP_TABLES = {"tenants", "users", "alembic_version", "schema_templates", "industry_templates"}


@pytest.fixture(autouse=True)
def clean_state(database):
    """每个用例后清空业务表与动态目标表，保证用例之间互不干扰。

    目标表按行业实体命名（tgt_<industry>_<entity>），多个用例共享同一张物理表，
    因此必须清理，否则自然键冲突会让后一个用例读到前一个用例的数据。
    """
    yield
    with engine.begin() as conn:
        names = [
            r[0]
            for r in conn.execute(text("select tablename from pg_tables where schemaname = 'public'")).all()
        ]
        targets = [n for n in names if n not in _KEEP_TABLES]
        if targets:
            conn.execute(text("TRUNCATE TABLE " + ", ".join(f'"{n}"' for n in targets) + " CASCADE"))


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="session")
def client_no_raise():
    """不把服务端未捕获异常重新抛给测试的客户端。

    Starlette 的 TestClient 默认会把 500 的原始异常 raise 出来（raise_server_exceptions=True），
    这样测试就无法观察「接口返回 500 之后数据库最终状态」。这个客户端用于故障注入类用例。
    """
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin_headers(client):
    return _login(client, "admin@demo.local", "Demo1234!")


@pytest.fixture(scope="session")
def engineer_headers(client):
    return _login(client, "engineer@demo.local", "Engineer1234!")


@pytest.fixture(scope="session")
def viewer_headers(client):
    return _login(client, "viewer@demo.local", "Viewer1234!")


@pytest.fixture()
def project(client, admin_headers):
    resp = client.post(
        "/api/v1/projects",
        headers=admin_headers,
        json={
            "name": f"测试项目-{uuid.uuid4().hex[:6]}",
            "industry": "crm",
            "source_system": "Legacy",
            "target_system": "Cloud",
            "business_context": "客户主数据迁移测试",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture()
def target_schema(client, admin_headers, project):
    resp = client.post(
        f"/api/v1/projects/{project['id']}/target-schemas",
        headers=admin_headers,
        json={"template_code": "crm", "entity": "customer"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture()
def sample_xlsx(tmp_path) -> Path:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "客户主表"
    ws.append(["客户编号", "客户名称", "客户等级", "联系电话", "电子邮箱", "信用额度", "状态", "地区", "创建日期"])
    rows = [
        ["C1", "甲公司", "KA", "13800001111", "a@example.com", "¥1,000.00", "ACTIVE", "上海", "2024-01-01"],
        ["c-2", "乙公司", "VIP", "+86 138-0000-2222", "b@example.com", "USD 2,000.00", "ACTIVE", "北京", "2024/02/03"],
        ["3", "丙公司", "", "1380000", "", "", "INACTIVE", "广州", "2024-13-45"],
        ["4", "  ", "黑金", "13800004444", "d@example.com", "-100", "ACTIVE", "深圳", "2024-04-05"],
    ]
    for r in rows:
        ws.append(r)
    ws.append([])
    wb.create_sheet("说明").append(["备注"])
    path = tmp_path / "customer.xlsx"
    wb.save(path)
    return path


@pytest.fixture()
def ingested(client, admin_headers, project, sample_xlsx):
    with open(sample_xlsx, "rb") as fh:
        resp = client.post(
            f"/api/v1/projects/{project['id']}/files",
            headers=admin_headers,
            files={"file": ("customer.xlsx", fh, "application/octet-stream")},
        )
    assert resp.status_code == 201, resp.text
    file = resp.json()
    resp = client.post(
        f"/api/v1/files/{file['id']}/ingest",
        headers=admin_headers,
        json={"sheets": ["客户主表"]},
    )
    assert resp.status_code == 200, resp.text
    return {"file": file, "schema": resp.json()["items"][0]}


@pytest.fixture()
def ready_pipeline(client, admin_headers, project, target_schema, ingested):
    """Mapping approved, rules approved, validation completed."""
    schema = ingested["schema"]
    resp = client.post(
        "/api/v1/mappings/suggest",
        headers=admin_headers,
        json={"source_schema_id": schema["id"], "target_schema_id": target_schema["id"], "use_ai": True},
    )
    assert resp.status_code == 200, resp.text
    ids = [m["id"] for m in resp.json()["mappings"]]
    client.post("/api/v1/mappings/decisions", headers=admin_headers, json={"ids": ids, "status": "APPROVED"})
    resp = client.post(f"/api/v1/target-schemas/{target_schema['id']}/transform-rules/approve-all", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    resp = client.post(
        f"/api/v1/projects/{project['id']}/validation-runs",
        headers=admin_headers,
        json={"target_schema_id": target_schema["id"]},
    )
    assert resp.status_code == 201, resp.text
    return {
        "project": project,
        "target": target_schema,
        "schema": schema,
        "validation": resp.json(),
    }
