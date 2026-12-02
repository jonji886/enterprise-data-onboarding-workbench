"""End-to-end acceptance scenario (20 steps) against a running API.

Usage: python3 scripts/demo_e2e.py [--base-url http://127.0.0.1:8000] [--project-name ...]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "demo_data"
ARTIFACTS = ROOT / "docs" / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)

STEP = 0


def log(msg: str) -> None:
    global STEP
    STEP += 1
    print(f"[{STEP:02d}] {msg}")


class Api:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/") + "/api/v1"
        self.client = httpx.Client(timeout=120.0)
        self.token = None

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def call(self, method: str, path: str, **kwargs):
        resp = self.client.request(method, self.base + path, headers=self._headers(), **kwargs)
        if resp.status_code >= 400:
            raise RuntimeError(f"{method} {path} -> {resp.status_code}: {resp.text[:1500]}")
        return resp.json() if resp.content else {}

    def login(self, email: str, password: str) -> None:
        data = self.call("POST", "/auth/login", json={"email": email, "password": password})
        self.token = data["access_token"]

    def upload(self, project_id: str, path: Path):
        with open(path, "rb") as fh:
            return self.call(
                "POST",
                f"/projects/{project_id}/files",
                files={"file": (path.name, fh, "application/octet-stream")},
            )


def approve_mappings(api: "Api", mappings: list[dict], note: str) -> tuple[int, int]:
    """按目标字段去重后审批：同一目标字段只保留置信度最高的一条。

    审批接口对"多个源字段抢同一目标字段"返回 409 MAPPING_CONFLICT，
    这里模拟 FDE 的决策过程：保留最优、拒绝其余，并把结果打印出来。
    """
    best: dict[str, dict] = {}
    for m in mappings:
        cur = best.get(m["target_field"])
        if cur is None or float(m["confidence"]) > float(cur["confidence"]):
            best[m["target_field"]] = m
    keep = [m["id"] for m in best.values()]
    keep_ids = set(keep)
    drop = [m["id"] for m in mappings if m["id"] not in keep_ids]
    api.call("POST", "/mappings/decisions", json={"ids": keep, "status": "APPROVED", "note": note})
    if drop:
        api.call(
            "POST",
            "/mappings/decisions",
            json={"ids": drop, "status": "REJECTED", "note": "同一目标字段已保留置信度更高的候选"},
        )
    return len(keep), len(drop)


def reset_demo_db() -> None:
    """把演示库恢复到干净状态：删除业务表与动态目标表，重新建表并写入种子数据。"""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.core.db import Base, engine
    from app.seed import seed

    with engine.begin() as conn:
        dynamic = [
            r[0]
            for r in conn.execute(
                text("select tablename from pg_tables where schemaname='public' and tablename like 'tgt\\_%'")
            ).all()
        ]
        for name in dynamic:
            conn.execute(text(f'DROP TABLE IF EXISTS "{name}" CASCADE'))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    seed()
    print("demo database reset: schema recreated + seeded")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--project-name", default="CRM 客户数据迁移（演示）")
    parser.add_argument("--reset", action="store_true", help="重建演示库（drop/create + seed），保证 20 步可重复执行")
    args = parser.parse_args()

    if args.reset:
        reset_demo_db()

    api = Api(args.base_url)
    artifacts: dict = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "steps": []}

    log("登录（ADMIN，用于回滚权限）")
    api.login("admin@demo.local", "Demo1234!")

    log("创建迁移项目")
    project = api.call(
        "POST",
        "/projects",
        json={
            "name": args.project_name,
            "description": "旧 CRM → 新 CRM 客户主数据迁移，含联系人与等级补充",
            "industry": "crm",
            "source_system": "LegacyCRM 4.2",
            "target_system": "CloudCRM 2026",
            "business_context": "客户主数据迁移：客户等级需要与等级表关联补齐；联系人必须挂到有效客户上。",
        },
    )
    pid = project["id"]
    print(f"    project_id={pid}")

    log("从行业模板创建目标 Schema：crm/customer")
    target = api.call("POST", f"/projects/{pid}/target-schemas", json={"template_code": "crm", "entity": "customer"})
    tid = target["id"]
    print(f"    target={target['physical_table']} fields={len(target['fields'])}")

    log("上传 customer_old.xlsx（xlsx 多 Sheet）")
    f1 = api.upload(pid, DATA / "customer_old.xlsx")
    print(f"    sheets={f1['sheet_names']} version={f1['version']} duplicate={f1['duplicate']}")

    log("解析「客户主表」Sheet 并生成源 Schema")
    ingested = api.call("POST", f"/files/{f1['id']}/ingest", json={"sheets": ["客户主表"], "header_row": 1})
    schema_old = ingested["items"][0]
    print(f"    rows={schema_old['row_count']} columns={schema_old['column_count']}")

    log("生成数据画像（确定性）")
    profile = api.call("GET", f"/source-schemas/{schema_old['id']}/profile")
    for col in profile["columns"]:
        print(
            f"    {col['name']:<8} type={col['inferred_type']:<8} null={col['null_count']:>3} "
            f"({col['null_ratio']:.1%}) unique={col['unique_count']:>3} anomalies={col['format_anomalies']['count']}"
        )
    artifacts["profile_customer_old"] = profile

    log("上传并解析 customer_level.xlsx（用于等级关联补齐）")
    f2 = api.upload(pid, DATA / "customer_level.xlsx")
    ingested2 = api.call("POST", f"/files/{f2['id']}/ingest", json={"sheets": ["客户等级表"]})
    schema_level = ingested2["items"][0]
    print(f"    level rows={schema_level['row_count']}")

    log("上传并解析 customer_contacts.csv（GBK 编码）")
    f3 = api.upload(pid, DATA / "customer_contacts.csv")
    ingested3 = api.call("POST", f"/files/{f3['id']}/ingest", json={"sheets": None})
    schema_contacts = ingested3["items"][0]
    print(f"    encoding={f3['encoding']} rows={schema_contacts['row_count']}")

    log("重复上传同一文件，验证去重与版本控制")
    dup = api.upload(pid, DATA / "customer_old.xlsx")
    assert dup["duplicate"] is True and dup["id"] == f1["id"], "duplicate upload must hit existing file"
    print(f"    duplicate=True, same file id, version={dup['version']}")

    log("AI/规则基线生成字段映射建议")
    suggestion = api.call(
        "POST",
        "/mappings/suggest",
        json={
            "source_schema_id": schema_old["id"],
            "target_schema_id": tid,
            "use_ai": True,
            "business_context": project["business_context"],
        },
    )
    print(f"    ai_status={suggestion['ai_status']} proposals={len(suggestion['mappings'])}")
    for m in suggestion["mappings"]:
        print(
            f"    {m['source_field']:<8} -> {m['target_field']:<16} {m['status']:<13} "
            f"conf={m['confidence']:.2f} method={m['method']}"
        )
    artifacts["mapping_suggestions"] = suggestion

    log("人工审批映射（同一目标字段冲突时保留最优，其余拒绝）")
    kept, rejected = approve_mappings(api, suggestion["mappings"], "演示：人工复核通过")
    print(f"    approved={kept} rejected={rejected}")

    log("审批清洗规则，并新增「客户等级关联补齐」规则")
    rules = api.call("GET", f"/target-schemas/{tid}/transform-rules")
    print(f"    模板规则={len(rules['items'])}（DRAFT，需审批）")
    approved = api.call("POST", f"/target-schemas/{tid}/transform-rules/approve-all")
    print(f"    approved={approved['approved']}")
    lookup_rule = api.call(
        "POST",
        f"/target-schemas/{tid}/transform-rules",
        json={
            "target_field": "customer_tier",
            "name": "客户等级从等级表补齐",
            "rule_type": "lookup",
            "config": {
                "dataset": schema_level["id"],
                "key_field": "客户编号",
                "value_field": "客户等级",
                "only_if_empty": True,
                "fallback_to_value": True,
            },
            "priority": 12,
            "rationale": "主表缺失等级时，按客户编号从 customer_level.xlsx 补齐",
        },
    )
    api.call("POST", f"/transform-rules/{lookup_rule['id']}/approve")
    print(f"    lookup rule approved priority=12")

    log("规则测试：验证金额/手机号/枚举转换")
    all_rules = api.call("GET", f"/target-schemas/{tid}/transform-rules")["items"]
    credit_rule = next(r for r in all_rules if r["rule_type"] == "currency_parse")
    test = api.call("POST", f"/transform-rules/{credit_rule['id']}/test", json={"values": ["USD 1,000.00", "¥12,345.67", "", "-500"]})
    for r in test["results"]:
        print(f"    {r['input']!r:<18} -> {r['output']!r} ok={r['ok']} err={r['error']}")
    artifacts["rule_test_amount"] = test

    log("清洗执行预览（仅 APPROVED 规则）")
    preview = api.call("POST", f"/target-schemas/{tid}/transform-preview?source_schema_id={schema_old['id']}", json={"rows": 5})
    for item in preview["items"][:3]:
        print(f"    row={item['row_number']} {item['transformed']}")
    artifacts["transform_preview"] = preview

    log("执行数据质量校验")
    run = api.call("POST", f"/projects/{pid}/validation-runs", json={"target_schema_id": tid})
    print(
        f"    rows={run['rows_total']} passed={run['rows_passed']} failed={run['rows_failed']} "
        f"quarantined={run['rows_quarantined']} duration={run['duration_ms']}ms"
    )
    print(f"    failures_by_rule={run['summary'].get('failures_by_rule')}")
    artifacts["validation_customer"] = run

    log("查看隔离区异常样本")
    quarantine = api.call("GET", f"/projects/{pid}/quarantine?run_id={run['id']}&page_size=10")
    print(f"    quarantined results={quarantine['total']}")
    for item in quarantine["items"][:5]:
        print(f"    row={item['row_number']} {item['rule_code']}: {item['message']}")
    artifacts["quarantine_sample"] = quarantine

    log("AI/规则引擎解释一条异常")
    if quarantine["items"]:
        explanation = api.call("POST", "/ai/explain-anomaly", json={"validation_result_id": quarantine["items"][0]["id"]})
        print(f"    source={explanation.get('source')} cause={explanation.get('likely_cause')[:80]}")
        artifacts["anomaly_explanation"] = explanation

    log("执行迁移（注入第 15 行故障，演示失败定位）")
    batch1 = api.call(
        "POST",
        f"/projects/{pid}/migrations",
        json={"target_schema_id": tid, "chunk_size": 20, "inject_fault_at": 15, "idempotency_key": f"demo-{pid}-1"},
    )
    print(f"    status={batch1['status']} succeeded={batch1['succeeded']} failed={batch1['failed']} quarantined={batch1['quarantined']}")
    print(f"    failure={batch1['error_summary'].get('failures')}")
    assert batch1["status"] == "PARTIAL_SUCCESS", batch1["status"]
    artifacts["batch_failed"] = batch1

    log("执行回滚（批次级，删除前校验冲突）")
    rollback = api.call("POST", f"/migrations/{batch1['id']}/rollback", json={"confirm": True})
    print(f"    deleted={rollback['deleted']} restored={rollback.get('restored', 0)} message={rollback['message']}")
    rows_after = api.call("GET", f"/migrations/{batch1['id']}/target-rows?page_size=1")
    print(f"    target rows after rollback={rows_after['total']}")
    assert rows_after["total"] == 0, "rollback must remove batch rows"
    artifacts["rollback"] = rollback

    log("重新迁移（无故障）")
    batch2 = api.call(
        "POST",
        f"/projects/{pid}/migrations",
        json={"target_schema_id": tid, "chunk_size": 20, "idempotency_key": f"demo-{pid}-2"},
    )
    print(
        f"    status={batch2['status']} succeeded={batch2['succeeded']} updated={batch2['updated']} "
        f"failed={batch2['failed']} skipped={batch2['skipped']} quarantined={batch2['quarantined']}"
    )
    assert batch2["status"] == "COMPLETED", batch2
    artifacts["batch_success"] = batch2

    log("验证幂等性：同一数据再次迁移")
    before = api.call("GET", f"/target-schemas/{tid}/rows?page_size=1")["total"]
    batch3 = api.call(
        "POST",
        f"/projects/{pid}/migrations",
        json={"target_schema_id": tid, "chunk_size": 20, "idempotency_key": f"demo-{pid}-3"},
    )
    after = api.call("GET", f"/target-schemas/{tid}/rows?page_size=1")["total"]
    print(f"    status={batch3['status']} skipped={batch3['skipped']} new_success={batch3['succeeded']} target_rows={before}->{after}")
    assert before == after, "idempotent rerun must not add rows"
    assert batch3["succeeded"] == 0
    artifacts["batch_idempotent"] = batch3

    log("核对迁移报告（数量/主键/字段/关联/金额）")
    report = api.call("GET", f"/migrations/{batch2['id']}/report")
    print(f"    counts={report['counts']}")
    print(f"    identity_ok={report['identity']['ok']} pk_ok={report['primary_key_check']['ok']} "
          f"field_ok={report['field_level_diff']['ok']}")
    for amount in report["amount_check"]:
        print(f"    amount {amount['field']}: src={amount['source_total']} tgt={amount['target_total']} diff={amount['difference']}")
    artifacts["report_customer"] = report

    log("获取目标记录并做数据溯源")
    target_rows = api.call("GET", f"/migrations/{batch2['id']}/target-rows?page_size=5")
    sample_key = target_rows["items"][0]["customer_code"]
    lineage = api.call("GET", f"/lineage/target/{sample_key}?table={target['physical_table']}")
    print(f"    target={sample_key} file={lineage['source']['file']} sheet={lineage['source']['sheet']} "
          f"row={lineage['source']['row_number']} batch={lineage['batch']['batch_no']}")
    print(f"    mappings={len(lineage['mappings'])} rules_applied={len(lineage['rules_applied'])} "
          f"validation_results={len(lineage['validation'])}")
    artifacts["lineage_sample"] = lineage

    log("处理联系人：映射 → 审批 → 规则 → 校验 → 迁移")
    target_contact = api.call("POST", f"/projects/{pid}/target-schemas", json={"template_code": "crm", "entity": "customer_contact"})
    ctid = target_contact["id"]
    ct_suggestion = api.call(
        "POST",
        "/mappings/suggest",
        json={"source_schema_id": schema_contacts["id"], "target_schema_id": ctid, "use_ai": True},
    )
    ct_kept, ct_rejected = approve_mappings(api, ct_suggestion["mappings"], "联系人映射复核")
    print(f"    contact mappings approved={ct_kept} rejected={ct_rejected}")
    api.call("POST", f"/target-schemas/{ctid}/transform-rules/approve-all")
    ct_run = api.call("POST", f"/projects/{pid}/validation-runs", json={"target_schema_id": ctid})
    print(f"    contact validation rows={ct_run['rows_total']} quarantined={ct_run['rows_quarantined']} "
          f"rules={ct_run['summary']['failures_by_rule']}")
    ct_batch = api.call(
        "POST",
        f"/projects/{pid}/migrations",
        json={"target_schema_id": ctid, "chunk_size": 50, "idempotency_key": f"demo-{pid}-contacts"},
    )
    print(f"    contact migration status={ct_batch['status']} succeeded={ct_batch['succeeded']} "
          f"failed={ct_batch['failed']} quarantined={ct_batch['quarantined']}")
    artifacts["contacts"] = {"validation": ct_run, "batch": ct_batch}
    ct_report = api.call("GET", f"/migrations/{ct_batch['id']}/report")
    artifacts["report_contacts"] = ct_report
    print(f"    contact FK orphans={[x for x in ct_report['relationship_check']]}")

    log("导出 Markdown 报告")
    md = api.client.get(
        f"{api.base}/migrations/{batch2['id']}/report.md", headers=api._headers()
    )
    md.raise_for_status()
    (ARTIFACTS / "migration_report_customer.md").write_text(md.text, encoding="utf-8")
    md2 = api.client.get(f"{api.base}/migrations/{ct_batch['id']}/report.md", headers=api._headers())
    if md2.status_code == 200:
        (ARTIFACTS / "migration_report_contacts.md").write_text(md2.text, encoding="utf-8")
    print(f"    written to {ARTIFACTS}")

    log("查看项目审计日志")
    audits = api.call("GET", f"/projects/{pid}/audit-logs?page_size=10")
    print(f"    audit entries (latest {len(audits['items'])} of {audits['total']}):")
    for a in audits["items"][:6]:
        print(f"    {a['action']:<28} by {a['actor_email']}")
    assert not any("138" in json.dumps(a["detail"], ensure_ascii=False) for a in audits["items"]), "audit leaked phone"
    artifacts["audit_sample"] = audits

    log("检查迁移数据是否可被目标系统直接读取")
    verify = api.call("GET", f"/migrations/{batch2['id']}/target-rows?page_size=3")
    for row in verify["items"]:
        print(f"    {row['customer_code']} | {row['customer_name'][:18]} | tier={row['customer_tier']} | "
              f"phone={row['phone']} | credit={row['credit_limit']}")
    artifacts["target_rows_sample"] = verify

    artifacts["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    artifacts["project_id"] = pid
    (ARTIFACTS / "demo_run.json").write_text(json.dumps(artifacts, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("\n=== DEMO PASSED ===")
    print(f"project_id={pid} customer_batch={batch2['id']} contacts_batch={ct_batch['id']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print("\n=== DEMO FAILED ===")
        print(exc)
        sys.exit(1)
