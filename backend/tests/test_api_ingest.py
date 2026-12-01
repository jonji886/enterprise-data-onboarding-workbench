from __future__ import annotations

import io

import pytest


def _profile(client, headers, schema_id):
    resp = client.get(f"/api/v1/source-schemas/{schema_id}/profile", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_upload_ingest_preview_profile(client, admin_headers, project, sample_xlsx):
    with open(sample_xlsx, "rb") as fh:
        resp = client.post(
            f"/api/v1/projects/{project['id']}/files",
            headers=admin_headers,
            files={"file": ("customer.xlsx", fh, "application/octet-stream")},
        )
    assert resp.status_code == 201, resp.text
    file = resp.json()
    assert file["sheet_names"] == ["客户主表", "说明"]
    assert file["version"] == 1
    assert file["duplicate"] is False

    preview = client.get(f"/api/v1/files/{file['id']}/preview?sheet=客户主表", headers=admin_headers)
    assert preview.status_code == 200
    assert "客户编号" in preview.json()["headers"]

    resp = client.post(f"/api/v1/files/{file['id']}/ingest", headers=admin_headers, json={"sheets": ["客户主表"]})
    assert resp.status_code == 200, resp.text
    schema = resp.json()["items"][0]
    assert schema["row_count"] == 4  # empty row ignored
    assert schema["column_count"] == 9

    p1 = _profile(client, admin_headers, schema["id"])
    p2 = _profile(client, admin_headers, schema["id"])
    assert p1 == p2, "profiling must be deterministic"
    assert p1["total_rows"] == 4
    cols = {c["name"]: c for c in p1["columns"]}
    assert cols["客户编号"]["unique_count"] == 4
    assert cols["客户名称"]["null_count"] == 1
    assert cols["联系电话"]["format_anomalies"]["count"] >= 1
    assert cols["客户等级"]["null_count"] == 1

    rows = client.get(f"/api/v1/source-schemas/{schema['id']}/rows?page=1&page_size=2", headers=admin_headers).json()
    assert rows["total"] == 4 and len(rows["items"]) == 2
    assert rows["items"][0]["row_number"] == 2


def test_duplicate_upload_returns_existing(client, admin_headers, project, sample_xlsx):
    ids = []
    for _ in range(2):
        with open(sample_xlsx, "rb") as fh:
            resp = client.post(
                f"/api/v1/projects/{project['id']}/files",
                headers=admin_headers,
                files={"file": ("customer.xlsx", fh, "application/octet-stream")},
            )
        ids.append(resp.json())
    assert ids[0]["id"] == ids[1]["id"]
    assert ids[1]["duplicate"] is True
    assert ids[1]["version"] == 1


def test_reject_bad_extension_and_fake_xlsx(client, admin_headers, project):
    resp = client.post(
        f"/api/v1/projects/{project['id']}/files",
        headers=admin_headers,
        files={"file": ("evil.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert resp.status_code == 415
    assert resp.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    resp = client.post(
        f"/api/v1/projects/{project['id']}/files",
        headers=admin_headers,
        files={"file": ("fake.xlsx", b"not a zip at all", "application/octet-stream")},
    )
    assert resp.status_code == 415


def test_reject_empty_file(client, admin_headers, project):
    resp = client.post(
        f"/api/v1/projects/{project['id']}/files",
        headers=admin_headers,
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert resp.status_code == 422


def test_filename_traversal_is_sanitized(client, admin_headers, project):
    payload = "客户编号,客户名称\nC1,测试\n".encode()
    resp = client.post(
        f"/api/v1/projects/{project['id']}/files",
        headers=admin_headers,
        files={"file": ("../../etc/passwd.csv", io.BytesIO(payload), "text/csv")},
    )
    assert resp.status_code == 201, resp.text
    name = resp.json()["original_filename"]
    assert "/" not in name and ".." not in name


def test_csv_gbk_encoding_detected(client, admin_headers, project):
    text = "客户编号,客户名称\nC1,上海恒信科技有限公司\nC2,北京博远贸易\n"
    resp = client.post(
        f"/api/v1/projects/{project['id']}/files",
        headers=admin_headers,
        files={"file": ("gbk.csv", io.BytesIO(text.encode("gb18030")), "text/csv")},
    )
    assert resp.status_code == 201
    assert resp.json()["encoding"] in ("gb18030", "gbk")
    resp2 = client.post(f"/api/v1/files/{resp.json()['id']}/ingest", headers=admin_headers, json={"sheets": None})
    assert resp2.status_code == 200, resp2.text
    assert resp2.json()["items"][0]["row_count"] == 2


def test_ingest_invalid_sheet(client, admin_headers, project, sample_xlsx):
    with open(sample_xlsx, "rb") as fh:
        file = client.post(
            f"/api/v1/projects/{project['id']}/files",
            headers=admin_headers,
            files={"file": ("c.xlsx", fh, "application/octet-stream")},
        ).json()
    resp = client.post(f"/api/v1/files/{file['id']}/ingest", headers=admin_headers, json={"sheets": ["不存在"]})
    assert resp.status_code == 422
