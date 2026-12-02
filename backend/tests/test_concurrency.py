"""并发安全与故障恢复测试。

原则：断言数据库最终状态，而不是只看 HTTP 码。
- 并发：多线程 + 独立 TestClient + 真实 PostgreSQL
- 故障：真实抛错，验证事务回滚与批次状态不被污染
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.db import engine
from app.main import app


def _create(client, headers, project, target, key: str, **extra):
    return client.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=headers,
        json={"target_schema_id": target["id"], "idempotency_key": key, **extra},
    )


def _batch_count(project_id: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text("select count(*) from migration_batches where project_id = :p"), {"p": uuid.UUID(project_id)}
            ).scalar()
            or 0
        )


def _target_rows(target: dict) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f'select count(*) from "{target["physical_table"]}"')).scalar() or 0)


def test_concurrent_same_idempotency_key_does_not_create_duplicates(client, admin_headers, ready_pipeline):
    """同 key 并发提交：不得产生 500，也不得写入两条批次。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    key = f"race-{uuid.uuid4().hex}"

    def worker() -> int:
        with TestClient(app) as local:
            resp = _create(local, admin_headers, project, target, key)
            return resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(lambda _: worker(), range(2)))

    assert all(code in (201, 409) for code in codes), codes
    with engine.connect() as conn:
        rows = conn.execute(
            text("select count(*) from migration_batches where idempotency_key = :k"), {"k": key}
        ).scalar()
    assert int(rows) == 1, "同一幂等键只能存在一条批次"


def test_active_batch_blocks_second_batch_on_same_target(client, admin_headers, ready_pipeline):
    """同一目标表存在 READY 批次时，第二个批次必须 409。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]

    # 先通过 API 建批次，再手动退回 READY（模拟「已创建未执行」的窗口）
    first = _create(client, admin_headers, project, target, f"first-{uuid.uuid4().hex}")
    assert first.status_code == 201, first.text
    batch_id = first.json()["id"]
    with engine.begin() as conn:
        conn.execute(
            text("update migration_batches set status = 'READY' where id = :b"), {"b": uuid.UUID(batch_id)}
        )

    second = _create(client, admin_headers, project, target, f"second-{uuid.uuid4().hex}")
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "MIGRATION_CONFLICT"
    assert second.json()["error"]["details"]["active_batch_id"] == batch_id


def test_running_batch_rejects_concurrent_execution(client, admin_headers, ready_pipeline):
    """批次处于 RUNNING 且未超时：另一个执行请求必须 409。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    created = _create(client, admin_headers, project, target, f"run-{uuid.uuid4().hex}")
    assert created.status_code == 201, created.text
    batch_id = created.json()["id"]

    with engine.begin() as conn:
        conn.execute(
            text("update migration_batches set status = 'RUNNING', started_at = now() where id = :b"),
            {"b": uuid.UUID(batch_id)},
        )

    resp = client.post(f"/api/v1/migrations/{batch_id}/retry", headers=admin_headers, json={})
    assert resp.status_code in (409, 422), resp.text
    with engine.connect() as conn:
        status = conn.execute(
            text("select status from migration_batches where id = :b"), {"b": uuid.UUID(batch_id)}
        ).scalar()
    assert status == "RUNNING", "并发请求不得改变批次状态"


def test_stale_running_batch_can_be_taken_over(client, admin_headers, ready_pipeline):
    """RUNNING 超过阈值视为 Worker 崩溃，允许接管并完成。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    created = _create(client, admin_headers, project, target, f"stale-{uuid.uuid4().hex}")
    batch_id = created.json()["id"]

    with engine.begin() as conn:
        conn.execute(
            text(
                "update migration_batches set status = 'RUNNING', started_at = now() - interval '2 hours' "
                "where id = :b"
            ),
            {"b": uuid.UUID(batch_id)},
        )

    resp = client.post(f"/api/v1/migrations/{batch_id}/retry", headers=admin_headers, json={})
    # 接口层只允许 PARTIAL_SUCCESS/FAILED 重试；直接调用执行入口验证接管逻辑
    if resp.status_code == 422:
        from app.core.db import SessionLocal
        from app.services import migration as migration_service
        from app.models import MigrationBatch

        with SessionLocal() as db:
            batch = db.get(MigrationBatch, uuid.UUID(batch_id))
            result = migration_service.execute_batch(db, batch=batch)
            assert result.status == "COMPLETED"
    else:
        assert resp.status_code == 200, resp.text

    with engine.connect() as conn:
        final = conn.execute(
            text("select status, retry_count from migration_batches where id = :b"), {"b": uuid.UUID(batch_id)}
        ).one()
    assert final[0] == "COMPLETED"
    assert final[1] >= 1, "接管需要留下重试计数"


def test_rollback_failure_does_not_mark_batch_rolled_back(
    client, client_no_raise, admin_headers, ready_pipeline, monkeypatch
):
    """回滚过程中抛错：批次保持原状态，目标行不得被部分删除。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    created = _create(client, admin_headers, project, target, f"rb-fail-{uuid.uuid4().hex}")
    batch_id = created.json()["id"]
    before = _target_rows(target)
    assert before > 0

    from app.services import audit as audit_service

    real_log = audit_service.log

    def boom(db, **kwargs):
        if kwargs.get("action") == "migration.rolled_back":
            raise RuntimeError("simulated connection lost during rollback")
        return real_log(db, **kwargs)

    monkeypatch.setattr(audit_service, "log", boom)

    resp = client_no_raise.post(
        f"/api/v1/migrations/{batch_id}/rollback", headers=admin_headers, json={"confirm": True}
    )
    assert resp.status_code >= 400, resp.text
    assert _target_rows(target) == before, "失败的回滚不得留下部分删除"

    with engine.connect() as conn:
        status = conn.execute(
            text("select status from migration_batches where id = :b"), {"b": uuid.UUID(batch_id)}
        ).scalar()
    assert status == "COMPLETED", f"回滚失败不得改变批次状态，实际 {status}"


def test_fault_injection_retry_is_idempotent(client, admin_headers, ready_pipeline):
    """故障注入 + 重试后：目标行数等于成功行数，且自然键无重复。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    created = _create(
        client,
        admin_headers,
        project,
        target,
        f"fault-{uuid.uuid4().hex}",
        inject_fault_at=2,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] in ("PARTIAL_SUCCESS", "FAILED"), body

    retried = client.post(f"/api/v1/migrations/{body['id']}/retry", headers=admin_headers, json={})
    assert retried.status_code == 200, retried.text
    final = retried.json()
    assert final["status"] == "COMPLETED"

    with engine.connect() as conn:
        duplicate = conn.execute(
            text(
                f'select count(*) from (select customer_code, count(*) c from "{target["physical_table"]}" '
                "group by 1 having count(*) > 1) x"
            )
        ).scalar()
    assert int(duplicate or 0) == 0, "重试不得产生重复自然键"
    assert _target_rows(target) == final["succeeded"] + final["updated"]


def test_checkpoint_does_not_skip_failed_row(client, admin_headers, ready_pipeline):
    """断点必须回退到失败行之前，重试时该行会被重新处理。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    created = _create(
        client, admin_headers, project, target, f"cp-{uuid.uuid4().hex}", inject_fault_at=3
    )
    body = created.json()
    checkpoint = body.get("checkpoint") or {}
    # 故障点之前的行已落库，checkpoint 不应越过故障行
    assert int(checkpoint.get("last_row_number", 0)) < 3 or checkpoint.get("last_row_number") is None

    retried = client.post(f"/api/v1/migrations/{body['id']}/retry", headers=admin_headers, json={})
    assert retried.json()["status"] == "COMPLETED"


def test_single_row_failure_is_isolated(client, admin_headers, ready_pipeline):
    """场景 C：单行失败不影响同批次其他行，成功行已落库且计数自洽。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    created = _create(client, admin_headers, project, target, f"one-{uuid.uuid4().hex}", inject_fault_at=2)
    body = created.json()
    assert body["status"] == "PARTIAL_SUCCESS", body
    assert body["failed"] == 1, body
    assert body["succeeded"] + body["updated"] > 0
    assert _target_rows(target) == body["succeeded"] + body["updated"], "成功行必须落库，失败行不得写入"


def test_connection_drop_mid_batch_leaves_resumable_state(
    client_no_raise, admin_headers, ready_pipeline, monkeypatch
):
    """场景 B + D：分片 1 提交后连接断开，批次停在 RUNNING；接管重试后补齐且不重复。"""
    from app.core.db import SessionLocal
    from app.models import MigrationBatch
    from app.services import migration as migration_service

    project = ready_pipeline["project"]
    target = ready_pipeline["target"]

    real_persist = migration_service._persist_records
    calls = {"n": 0}

    def flaky(db, chunk_records, known):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("simulated connection lost while writing chunk 2")
        return real_persist(db, chunk_records, known)

    monkeypatch.setattr(migration_service, "_persist_records", flaky)

    resp = client_no_raise.post(
        f"/api/v1/projects/{project['id']}/migrations",
        headers=admin_headers,
        json={"target_schema_id": target["id"], "idempotency_key": f"drop-{uuid.uuid4().hex}", "chunk_size": 1},
    )
    assert resp.status_code >= 500, resp.text
    monkeypatch.setattr(migration_service, "_persist_records", real_persist)

    with engine.connect() as conn:
        row = conn.execute(
            text(
                "select id, status, succeeded from migration_batches "
                "where idempotency_key like 'drop-%' order by created_at desc limit 1"
            )
        ).one()
    batch_id, status, succeeded_after_chunk1 = row[0], row[1], int(row[2] or 0)
    assert status == "RUNNING", f"崩溃后批次应停在 RUNNING 等待接管，实际 {status}"
    # 样例 4 行里有 2 行被隔离，只有 2 行可迁移；chunk_size=1 时第一个成功行提交、第二个成功行断连
    assert _target_rows(target) == succeeded_after_chunk1 == 1, "已提交的分片保留，断连分片必须整体回滚"

    # Worker 重启：超过 stale 阈值后允许接管
    with engine.begin() as conn:
        conn.execute(
            text("update migration_batches set started_at = now() - interval '2 hours' where id = :b"),
            {"b": batch_id},
        )
    with SessionLocal() as db:
        batch = db.get(MigrationBatch, batch_id)
        result = migration_service.execute_batch(db, batch=batch)
        assert result.status == "COMPLETED"
        assert result.succeeded + result.updated == 2

    assert _target_rows(target) == 2, "接管后剩余可迁移行补齐，已提交行不重复"
    with engine.connect() as conn:
        dup = conn.execute(
            text(
                f'select count(*) from (select customer_code, count(*) c from "{target["physical_table"]}" '
                "group by 1 having count(*) > 1) x"
            )
        ).scalar()
    assert int(dup or 0) == 0, "接管重试不得产生重复自然键"


def test_crash_before_checkpoint_is_replayable(client, admin_headers, ready_pipeline):
    """场景 A：目标行已提交但断点仍是旧值（最坏情况），重放必须幂等。

    每分片「目标写入 + 断点 + 计数」在同一事务提交，正常崩溃不会出现断点落后于数据；
    这里手动把断点退回 0 模拟该最坏情况，验证重放既不重复插入，也不改变最终行数。
    """
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    created = _create(client, admin_headers, project, target, f"stale-cp-{uuid.uuid4().hex}", chunk_size=2)
    body = created.json()
    assert body["status"] == "COMPLETED", body
    rows_before = _target_rows(target)
    assert rows_before == body["succeeded"] + body["updated"]

    with engine.begin() as conn:
        conn.execute(
            text(
                "update migration_batches set status = 'FAILED', "
                "checkpoint = '{\"chunk_index\": 0, \"last_row_number\": 0}'::jsonb where id = :b"
            ),
            {"b": uuid.UUID(body["id"])},
        )

    retried = client.post(f"/api/v1/migrations/{body['id']}/retry", headers=admin_headers, json={})
    assert retried.status_code == 200, retried.text
    final = retried.json()
    assert final["status"] == "COMPLETED", final
    assert _target_rows(target) == rows_before, "断点回退重放不得重复插入"
    assert final["succeeded"] + final["updated"] == rows_before, "重放后计数必须与目标行数一致"


def _duplicate_source_row(schema_id: str) -> None:
    """复制首行并改一个业务列，制造「不同 source_record_id 命中同一自然键」。"""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO source_rows (id, tenant_id, project_id, source_file_id, source_schema_id,
                                         record_id, sheet_name, row_number, data, row_hash, is_empty)
                SELECT gen_random_uuid(), tenant_id, project_id, source_file_id, source_schema_id,
                       gen_random_uuid(), sheet_name,
                       (SELECT max(row_number) FROM source_rows WHERE source_schema_id = s.source_schema_id) + 1,
                       data || '{"客户名称": "甲公司(跨批次重复导入)"}'::jsonb,
                       md5(random()::text), false
                FROM source_rows s
                WHERE s.source_schema_id = :schema_id
                  AND s.row_number = (SELECT min(row_number) FROM source_rows WHERE source_schema_id = :schema_id)
                """
            ),
            {"schema_id": uuid.UUID(schema_id)},
        )


def test_two_batches_hitting_same_natural_key_update_not_duplicate(client, admin_headers, ready_pipeline):
    """场景 F：两个批次命中同一自然键时必须 UPSERT，不能插入第二行。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    schema = ready_pipeline["schema"]

    first = _create(client, admin_headers, project, target, f"nk1-{uuid.uuid4().hex}")
    first_body = first.json()
    assert first_body["status"] == "COMPLETED", first_body
    rows_after_first = _target_rows(target)

    _duplicate_source_row(schema["id"])

    second = _create(client, admin_headers, project, target, f"nk2-{uuid.uuid4().hex}")
    second_body = second.json()
    assert second_body["status"] == "COMPLETED", second_body
    assert second_body["updated"] >= 1, "同一自然键应走 UPDATE 分支"
    assert _target_rows(target) == rows_after_first, "同一自然键不得产生第二行"

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                f'select "_row_version", "_migration_id", "_source_record_id" from "{target["physical_table"]}" '
                "where \"_migration_id\" = :b"
            ),
            {"b": uuid.UUID(second_body["id"])},
        ).all()
    assert len(rows) == 1, "第二批只应改写同一自然键的那一行"
    assert int(rows[0][0]) >= 2, "UPSERT 命中需递增行版本"


def test_rollback_rejects_rows_modified_by_later_batch(client, admin_headers, ready_pipeline):
    """场景 H：行已被后续批次改写时，回滚早期批次必须拒绝且不动数据。"""
    project = ready_pipeline["project"]
    target = ready_pipeline["target"]
    schema = ready_pipeline["schema"]

    first = _create(client, admin_headers, project, target, f"h1-{uuid.uuid4().hex}")
    first_body = first.json()
    assert first_body["status"] == "COMPLETED", first_body

    _duplicate_source_row(schema["id"])
    second = _create(client, admin_headers, project, target, f"h2-{uuid.uuid4().hex}")
    second_body = second.json()
    assert second_body["updated"] >= 1, second_body

    rows_before = _target_rows(target)
    resp = client.post(
        f"/api/v1/migrations/{first_body['id']}/rollback", headers=admin_headers, json={"confirm": True}
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "ROLLBACK_CONFLICT"
    assert _target_rows(target) == rows_before, "拒绝回滚时不得删除任何行"

    with engine.connect() as conn:
        owned = conn.execute(
            text(f'select count(*) from "{target["physical_table"]}" where "_migration_id" = :b'),
            {"b": uuid.UUID(second_body["id"])},
        ).scalar()
        status = conn.execute(
            text("select status from migration_batches where id = :b"), {"b": uuid.UUID(first_body["id"])}
        ).scalar()
    assert int(owned) >= 1, "后续批次改写的行必须保持归属"
    assert status == "COMPLETED", f"拒绝回滚不得改变批次状态，实际 {status}"
