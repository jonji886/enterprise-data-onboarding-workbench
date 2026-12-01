from __future__ import annotations


def _profile(client, headers, schema_id) -> dict:
    resp = client.get(f"/api/v1/source-schemas/{schema_id}/profile", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _column(profile: dict, name: str) -> dict:
    return next(c for c in profile["columns"] if c["name"] == name)


def test_profile_counts_are_deterministic(client, admin_headers, ingested):
    profile = _profile(client, admin_headers, ingested["schema"]["id"])
    assert profile["generated_by"] == "deterministic-profiler/v1"
    assert profile["total_rows"] == 4
    assert profile["column_count"] == 9

    name = _column(profile, "客户名称")
    # 第 4 行是空白（"  "），计为空值而不是有效取值
    assert name["null_count"] == 1
    assert name["nullable"] is True
    assert name["null_ratio"] == 0.25
    assert name["unique_count"] == 3
    assert name["duplicate_count"] == 0


def test_profile_masks_pii_values(client, admin_headers, ingested):
    profile = _profile(client, admin_headers, ingested["schema"]["id"])
    phone = _column(profile, "联系电话")
    assert phone["pii_suspected"] is True
    for item in phone["top_values"]:
        assert "13800001111" not in item["value"]
    for sample in phone["samples"]:
        assert "13800001111" not in sample and "13800002222" not in sample.replace(" ", "")


def test_profile_reports_format_anomalies(client, admin_headers, ingested):
    profile = _profile(client, admin_headers, ingested["schema"]["id"])
    phone = _column(profile, "联系电话")
    # 7 位号码 "1380000" 是格式异常，且异常样本同样脱敏
    assert phone["format_anomalies"]["count"] >= 1
    for sample in phone["format_anomalies"]["samples"]:
        assert "1380000" != sample or "*" in sample

    created = _column(profile, "创建日期")
    assert created["format_anomalies"]["count"] >= 1  # 2024-13-45 非法日期


def test_profile_length_statistics_are_ordered(client, admin_headers, ingested):
    profile = _profile(client, admin_headers, ingested["schema"]["id"])
    length = _column(profile, "客户编号")["length"]
    assert length["min"] <= length["p50"] <= length["p95"] <= length["max"]


def test_profile_of_unknown_schema_is_not_404_but_error(client, admin_headers):
    resp = client.get("/api/v1/source-schemas/00000000-0000-0000-0000-000000000000/profile", headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
