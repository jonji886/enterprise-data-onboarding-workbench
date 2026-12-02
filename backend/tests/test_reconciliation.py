"""数据核对与差异分析测试。

两类用例：
1. 正常迁移必须**全部通过**（防误报）；
2. 人为改数必须被对应维度识别（防漏报），且差异可定位到源行与目标行。
"""

from __future__ import annotations

import uuid

from sqlalchemy import text

from app.core.db import engine


def _batch(client, headers, pipeline, **extra) -> dict:
    resp = client.post(
        f"/api/v1/projects/{pipeline['project']['id']}/migrations",
        headers=headers,
        json={"target_schema_id": pipeline["target"]["id"], "idempotency_key": f"rec-{uuid.uuid4().hex}", **extra},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _run(client, headers, batch_id: str) -> dict:
    resp = client.post(f"/api/v1/migrations/{batch_id}/reconciliation", headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _check(result: dict, name: str) -> dict:
    for item in result["checks"]:
        if item["name"] == name:
            return item
    raise AssertionError(f"缺少核对维度 {name}")


def _target(batch: dict, sql: str, **params):
    with engine.begin() as conn:
        return conn.execute(text(sql.replace("{table}", batch["report"]["target_table"])), params)


def _keys(batch: dict) -> list[str]:
    with engine.connect() as conn:
        return [
            r[0]
            for r in conn.execute(
                text(f'select customer_code from "{batch["report"]["target_table"]}" order by customer_code')
            ).all()
        ]


def test_checks_structure_and_pass_on_clean_batch(client, admin_headers, ready_pipeline):
    """12 个维度齐全、结构统一；干净批次必须全部 PASS/SKIP，不得误报。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    result = _run(client, admin_headers, batch["id"])

    assert len(result["checks"]) == 12, [c["name"] for c in result["checks"]]
    for check in result["checks"]:
        assert set(check) == {
            "name", "label", "status", "expected", "actual", "difference", "error_count", "details", "checked_at"
        }, check["name"]
        assert check["status"] in ("PASS", "FAIL", "SKIP")

    failed = [c["name"] for c in result["checks"] if c["status"] == "FAIL"]
    assert not failed, f"干净批次不应出现差异，实际失败维度：{failed}"
    assert result["status"] == "PASS"
    assert result["summary"]["differences"] == 0
    assert result["summary"]["check_count"] == 12

    # 关键维度必须真算过，而不是恒真
    assert _check(result, "row_count")["actual"] == 2
    assert _check(result, "identity_accounting")["difference"] == 0
    assert _check(result, "field_value")["details"]["rows_compared"] == 2
    assert _check(result, "lineage_traceability")["details"]["rows_checked"] == 2


def test_missing_target_row_is_detected(client, admin_headers, ready_pipeline):
    """删掉一行目标数据：必须报 MISSING_IN_TARGET，并可定位到源文件行号。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    _target(batch, 'delete from "{table}" where customer_code = :k', k="C000002")

    result = _run(client, admin_headers, batch["id"])
    check = _check(result, "row_count")
    assert check["status"] == "FAIL"
    assert check["difference"] == -1
    assert check["details"]["missing"] == 1

    item = next(d for d in result["differences"] if d["difference_type"] == "MISSING_IN_TARGET")
    assert item["dimension"] == "row_count"
    assert item["target_ref"]["natural_key"] == "C000002"
    assert item["source_ref"]["source_record_id"], "差异必须能跳回源记录"
    assert item["source_ref"]["source_file"] == "客户主表"


def test_tampered_value_is_detected(client, admin_headers, ready_pipeline):
    """改一个业务字段：字段值一致性失败，差异带字段名与脱敏前后值。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    _target(batch, 'update "{table}" set customer_name = :v where customer_code = :k', v="被篡改公司", k="C000001")

    result = _run(client, admin_headers, batch["id"])
    check = _check(result, "field_value")
    assert check["status"] == "FAIL"
    assert check["error_count"] == 1
    assert check["details"]["fields_with_mismatch"] == {"customer_name": 1}

    item = next(d for d in result["differences"] if d["dimension"] == "field_value")
    assert item["difference_type"] == "VALUE_MISMATCH"
    assert item["target_ref"]["field"] == "customer_name"
    assert item["expected"]["value"] == "甲公司"
    assert item["actual"]["value"] == "被篡改公司"


def test_extra_target_row_is_detected(client, admin_headers, ready_pipeline):
    """目标表多出一行归属本批次的数据：报 EXTRA_IN_TARGET。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    _target(
        batch,
        'insert into "{table}" (customer_code, customer_name, "_source_record_id", "_migration_id", "_row_version") '
        "values (:k, :v, :sid, :mid, 1)",
        k="ZZ-EXTRA",
        v="多余行",
        sid=uuid.uuid4(),
        mid=uuid.UUID(batch["id"]),
    )

    result = _run(client, admin_headers, batch["id"])
    check = _check(result, "row_count")
    assert check["status"] == "FAIL"
    assert check["details"]["extra"] == 1
    assert any(d["difference_type"] == "EXTRA_IN_TARGET" for d in result["differences"])


def test_blank_required_field_is_detected(client, admin_headers, ready_pipeline):
    """必填字段被写成空串：报 NULL_VIOLATION，且差异定位到字段。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    _target(batch, 'update "{table}" set customer_name = \'\' where customer_code = :k', k="C000001")

    result = _run(client, admin_headers, batch["id"])
    check = _check(result, "required_field_null")
    assert check["status"] == "FAIL"
    assert check["error_count"] >= 1
    item = next(d for d in result["differences"] if d["dimension"] == "required_field_null")
    assert item["difference_type"] == "NULL_VIOLATION"
    assert item["target_ref"]["field"] == "customer_name"


def test_amount_tamper_is_detected(client, admin_headers, ready_pipeline):
    """改金额：金额汇总差额非零，且字段值一致性同时命中。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    with engine.connect() as conn:
        before = conn.execute(
            text(f'select sum(credit_limit) from "{batch["report"]["target_table"]}"')
        ).scalar()
    _target(batch, 'update "{table}" set credit_limit = credit_limit + 100 where customer_code = :k', k="C000001")

    result = _run(client, admin_headers, batch["id"])
    amount = _check(result, "amount_reconciliation")
    assert amount["status"] == "FAIL"
    assert amount["difference"] != 0
    fields = amount["details"]["fields"]
    assert fields and fields[0]["difference"] == "100.00", fields
    assert float(before or 0) > 0
    assert any(d["difference_type"] == "COUNT_MISMATCH" for d in result["differences"])


def test_lineage_tamper_is_detected(client, admin_headers, ready_pipeline):
    """抹掉溯源标识：溯源可追溯性失败。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    # 目标列 NOT NULL，所以用「指向一个不存在的源记录」模拟溯源断裂
    _target(batch, 'update "{table}" set "_source_record_id" = gen_random_uuid() where customer_code = :k', k="C000001")

    result = _run(client, admin_headers, batch["id"])
    check = _check(result, "lineage_traceability")
    assert check["status"] == "FAIL"
    assert check["error_count"] == 1
    item = next(d for d in result["differences"] if d["dimension"] == "lineage_traceability")
    assert item["difference_type"] == "MISSING_IN_TARGET"
    assert item["source_ref"]["source_record_id"]


def test_pii_values_are_masked_in_differences(client, admin_headers, ready_pipeline):
    """手机号等 PII 在差异里必须脱敏，不能把明文写进核对结果。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    _target(batch, 'update "{table}" set phone = :v where customer_code = :k', v="13900009999", k="C000001")

    result = _run(client, admin_headers, batch["id"])
    item = next(
        d
        for d in result["differences"]
        if d["dimension"] == "field_value" and d["target_ref"]["field"] == "phone"
    )
    assert item["actual"]["value"] == "139****9999"
    assert "13900009999" not in str(item)


def test_differences_api_and_csv_export(client, admin_headers, ready_pipeline):
    """差异可筛选、可分页、可导出；导出做公式注入防护。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    _target(batch, 'update "{table}" set customer_name = :v where customer_code = :k', v="=1+1", k="C000001")
    result = _run(client, admin_headers, batch["id"])
    run_id = result["run_id"]

    listed = client.get(
        f"/api/v1/reconciliation/runs/{run_id}/differences",
        headers=admin_headers,
        params={"dimension": "field_value"},
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1
    assert body["items"][0]["target_ref"]["field"] == "customer_name"

    empty = client.get(
        f"/api/v1/reconciliation/runs/{run_id}/differences",
        headers=admin_headers,
        params={"difference_type": "ORPHAN_REFERENCE"},
    )
    assert empty.json()["total"] == 0

    exported = client.get(f"/api/v1/reconciliation/runs/{run_id}/export.csv", headers=admin_headers)
    assert exported.status_code == 200
    assert "difference_type" in exported.text.splitlines()[0]
    # 值以 = 开头时必须加前导单引号，避免 Excel 执行公式
    assert "'=1+1" in exported.text

    latest = client.get(f"/api/v1/migrations/{batch['id']}/reconciliation", headers=admin_headers)
    assert latest.status_code == 200
    assert latest.json()["run_id"] == run_id
    assert latest.json()["difference_counts"]["field_value"] == 1


def test_latest_returns_not_run_before_first_check(client, admin_headers, ready_pipeline):
    """没核对过不是错误：GET 返回 200 + NOT_RUN，前端不会把它当异常刷控制台。"""
    batch = _batch(client, admin_headers, ready_pipeline)
    resp = client.get(f"/api/v1/migrations/{batch['id']}/reconciliation", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_id"] is None
    assert body["status"] == "NOT_RUN"
    assert body["checks"] == []
