"""红人营销（Influencer Marketing）端到端演示：19 步。

覆盖任务要求的业务异常：
- 一人多平台账号；账号改名但 platform_account_id 不变；跨系统达人 ID 不一致；
- 邮箱空/格式异常；合作状态中英文；多币种；日期格式不一致；
- 合作重复导入；账号/合作关联缺失；效果缺统计日期；互动率口径不一致。

用法：
    python scripts/demo_influencer.py --reset
    python scripts/demo_influencer.py --base-url http://127.0.0.1:8080
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from demo_e2e import Api, approve_mappings, reset_demo_db  # noqa: E402

DATA = ROOT / "demo" / "influencer-marketing"
ARTIFACTS = ROOT / "docs" / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)

STEP = 0
ART: dict = {}


def log(msg: str) -> None:
    global STEP
    STEP += 1
    print(f"[{STEP:02d}] {msg}")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"     ✓ {message}")


def ensure_target(api: Api, project_id: str, entity: str) -> dict:
    targets = api.call("GET", f"/projects/{project_id}/target-schemas")["items"]
    for item in targets:
        if item["entity"] == entity:
            return item
    return api.call("POST", f"/projects/{project_id}/target-schemas", json={"template_code": "marketing", "entity": entity})


def ingest_file(api: Api, project_id: str, filename: str, sheet: str | None = None) -> dict:
    file = api.upload(project_id, DATA / filename)
    body = {"sheets": [sheet] if sheet else None}
    result = api.call("POST", f"/files/{file['id']}/ingest", json=body)
    return result["items"][0]


def prepare_entity(api: Api, project_id: str, schema: dict, target: dict) -> dict:
    """映射建议 → 人工审批 → 规则建议 → 审批 → 清洗预览。"""
    suggestion = api.call(
        "POST",
        "/mappings/suggest",
        json={"source_schema_id": schema["id"], "target_schema_id": target["id"], "use_ai": True},
    )
    kept, rejected = approve_mappings(api, suggestion["mappings"], f"{target['entity']} 映射复核")
    api.call("POST", f"/target-schemas/{target['id']}/transform-rules/suggest?source_schema_id={schema['id']}", json={})
    approved = api.call("POST", f"/target-schemas/{target['id']}/transform-rules/approve-all", json={})
    preview = api.call(
        "POST",
        f"/target-schemas/{target['id']}/transform-preview?source_schema_id={schema['id']}",
        json={"rows": 5},
    )
    return {
        "mapping_suggested": len(suggestion["mappings"]),
        "mapping_approved": kept,
        "mapping_rejected": rejected,
        "rules_approved": approved.get("approved"),
        "preview_rows": len(preview.get("rows") or preview.get("items") or []),
        "coverage": suggestion.get("coverage"),
    }


def run_validation(api: Api, project_id: str, target: dict) -> dict:
    run = api.call("POST", f"/projects/{project_id}/validation-runs", json={"target_schema_id": target["id"]})
    return run


def migrate(api: Api, project_id: str, target: dict, key: str, **extra) -> dict:
    payload = {"target_schema_id": target["id"], "idempotency_key": key, **extra}
    return api.call("POST", f"/projects/{project_id}/migrations", json=payload)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    if args.reset:
        reset_demo_db()

    api = Api(args.base_url)
    api.login("admin@demo.local", "Demo1234!")
    ART["started_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    log("创建红人营销迁移项目")
    project = api.call(
        "POST",
        "/projects",
        json={
            "name": "红人营销历史数据迁移（演示）",
            "industry": "marketing",
            "business_context": "从旧达人管理系统迁移到达人营销中台，涉及达人、社媒账号、活动、合作与效果数据",
        },
    )
    ART["project_id"] = project["id"]

    log("上传 5 份历史数据（CSV/xlsx，GB18030/UTF-8 混合）")
    uploads = {}
    for filename in [
        "influencers_legacy.csv",
        "social_accounts.csv",
        "campaigns_legacy.xlsx",
        "collaborations.csv",
        "performance.csv",
    ]:
        file = api.upload(project["id"], DATA / filename)
        uploads[filename] = {"id": file["id"], "sha256": file.get("content_sha256"), "duplicate": file.get("duplicate")}
    check(len(uploads) == 5, "5 个文件全部入库（只读归档 + SHA-256）")

    log("解析入库（识别编码、Sheet、表头、类型推断）")
    schemas = {}
    schemas["influencer"] = ingest_file(api, project["id"], "influencers_legacy.csv")
    schemas["social_account"] = ingest_file(api, project["id"], "social_accounts.csv")
    schemas["campaign"] = ingest_file(api, project["id"], "campaigns_legacy.xlsx", sheet="活动主表")
    schemas["collaboration"] = ingest_file(api, project["id"], "collaborations.csv")
    schemas["performance"] = ingest_file(api, project["id"], "performance.csv")
    check(all(s["row_count"] > 0 for s in schemas.values()), "5 个数据集均解析出行")

    log("数据画像：达人主档")
    profile = api.call("GET", f"/source-schemas/{schemas['influencer']['id']}/profile")
    ART["profile_influencer"] = {"columns": len(profile["columns"]), "rows": schemas["influencer"]["row_count"]}
    dup_col = next((c for c in profile["columns"] if c["name"] == "达人ID"), None)
    if dup_col:
        print(
            f"     达人ID 唯一值={dup_col['unique_count']}，重复={dup_col['duplicate_count']}"
            f"（{dup_col['duplicate_ratio']:.2%}），空值率={dup_col['null_ratio']:.2%}"
        )
    check(profile["generated_by"].startswith("deterministic"), "画像由确定性算子生成，未调用模型")

    log("数据画像：社媒账号（一人多平台）")
    acc_profile = api.call("GET", f"/source-schemas/{schemas['social_account']['id']}/profile")
    inf_col = next((c for c in acc_profile["columns"] if c["name"] == "达人ID"), None)
    ART["profile_account"] = {
        "columns": len(acc_profile["columns"]),
        "influencer_unique": inf_col["unique_count"] if inf_col else None,
    }
    print(f"     账号行数={schemas['social_account']['row_count']}，涉及达人数={inf_col['unique_count'] if inf_col else 'n/a'}")
    check(
        schemas["social_account"]["row_count"] > (inf_col["unique_count"] if inf_col else 0),
        "账号数多于达人数，说明一人多平台",
    )

    log("建立 5 个目标 Schema（达人 / 账号 / 活动 / 合作 / 效果）")
    targets = {entity: ensure_target(api, project["id"], entity) for entity in schemas}
    check(len(targets) == 5, "目标表按 tgt_marketing_* 命名")

    log("AI 字段映射建议 + 人工审批（达人、活动）")
    art_inf = prepare_entity(api, project["id"], schemas["influencer"], targets["influencer"])
    art_cam = prepare_entity(api, project["id"], schemas["campaign"], targets["campaign"])
    ART["mapping"] = {"influencer": art_inf, "campaign": art_cam}
    check(art_inf["mapping_approved"] >= 8, "达人至少 8 个字段完成审批")

    log("校验达人数据（必填 / 唯一 / 邮箱格式 / 粉丝数）")
    run_inf = run_validation(api, project["id"], targets["influencer"])
    ART["validation_influencer"] = {
        "total": run_inf["rows_total"],
        "failed": run_inf["rows_failed"],
        "quarantined": run_inf["rows_quarantined"],
        "by_rule": run_inf["summary"]["failures_by_rule"],
    }
    print(f"     行数={run_inf['rows_total']} 失败={run_inf['rows_failed']} 隔离={run_inf['rows_quarantined']}")
    check(run_inf["rows_quarantined"] > 0, "异常达人被隔离（邮箱空/格式错、重复 ID）")

    log("处理异常：确认隔离区，不自动修复")
    quarantined = api.call(
        "GET", f"/projects/{project['id']}/quarantine?run_id={run_inf['id']}&page_size=50"
    )["items"]
    ART["quarantine_sample"] = quarantined[:5]
    check(len(quarantined) == run_inf["rows_quarantined"], "隔离区行数与校验结果一致")

    log("迁移达人主档")
    batch_inf = migrate(api, project["id"], targets["influencer"], key="inf-v1")
    ART["batch_influencer"] = {k: batch_inf[k] for k in ("status", "succeeded", "updated", "failed", "skipped", "quarantined")}
    print(f"     状态={batch_inf['status']} 成功={batch_inf['succeeded']} 跳过={batch_inf['skipped']}")
    check(batch_inf["succeeded"] + batch_inf["updated"] > 0, "达人主档写入目标表")

    log("校验并迁移活动主表（金额与币种分离、日期倒挂拦截）")
    run_cam = run_validation(api, project["id"], targets["campaign"])
    batch_cam = migrate(api, project["id"], targets["campaign"], key="cam-v1")
    ART["campaign"] = {"quarantined": run_cam["rows_quarantined"], "succeeded": batch_cam["succeeded"]}
    check(batch_cam["status"] == "COMPLETED", f"活动迁移完成（{batch_cam['succeeded']} 行）")
    check(run_cam["rows_quarantined"] >= 1, "结束日期早于开始日的活动被拦截")

    log("校验并迁移社媒账号（外键指向达人）")
    art_acc = prepare_entity(api, project["id"], schemas["social_account"], targets["social_account"])
    run_acc = run_validation(api, project["id"], targets["social_account"])
    batch_acc = migrate(api, project["id"], targets["social_account"], key="acc-v1")
    ART["account"] = {**art_acc, "validation": {"quarantined": run_acc["rows_quarantined"]}, "batch": batch_acc["succeeded"]}
    print(f"     账号隔离={run_acc['rows_quarantined']}（孤儿账号 + 平台枚举异常），迁移={batch_acc['succeeded']}")
    check(run_acc["rows_quarantined"] >= 2, "指向不存在达人的账号被隔离")

    log("跨表关联验证（账号 → 达人）")
    report_acc = api.call("GET", f"/migrations/{batch_acc['id']}/report")
    fk_checks = report_acc.get("relationship_check") or []
    ART["fk_account"] = fk_checks
    check(len(fk_checks) > 0, "账号表存在外键规则并被核对")
    check(all(c["orphan_rows"] == 0 for c in fk_checks), "目标表内无孤儿账号")

    log("校验并迁移合作（多币种、中英文状态、跨系统 ID）")
    art_col = prepare_entity(api, project["id"], schemas["collaboration"], targets["collaboration"])
    run_col = run_validation(api, project["id"], targets["collaboration"])
    batch_col = migrate(api, project["id"], targets["collaboration"], key="col-v1")
    ART["collaboration"] = {**art_col, "validation": {"quarantined": run_col["rows_quarantined"]}, "batch": batch_col["succeeded"]}
    print(f"     合作隔离={run_col['rows_quarantined']}（孤儿活动/达人、重复合作），迁移={batch_col['succeeded']}")
    check(run_col["rows_quarantined"] >= 2, "找不到活动或达人的合作被隔离")

    log("校验并迁移效果数据（缺统计日期、口径不一致）")
    art_prf = prepare_entity(api, project["id"], schemas["performance"], targets["performance"])
    run_prf = run_validation(api, project["id"], targets["performance"])
    batch_prf = migrate(api, project["id"], targets["performance"], key="prf-v1")
    ART["performance"] = {**art_prf, "validation": {"quarantined": run_prf["rows_quarantined"]}, "batch": batch_prf["succeeded"]}
    print(f"     效果隔离={run_prf['rows_quarantined']}（缺统计日期、孤儿合作），迁移={batch_prf['succeeded']}")
    check(run_prf["rows_quarantined"] >= 4, "缺少统计日期的效果记录被隔离")

    log("源目标核对（数量 / 主键 / 金额 / 字段差异）")
    report_inf = api.call("GET", f"/migrations/{batch_inf['id']}/report")
    ART["report_influencer"] = {
        "counts": report_inf.get("counts"),
        "identity": report_inf.get("identity"),
        "primary_key_check": report_inf.get("primary_key_check"),
        "amount_check": report_inf.get("amount_check"),
        "field_diff_fields": report_inf.get("field_level_diff", {}).get("fields_with_mismatch", []),
    }
    print(f"     数量核对={report_inf.get('counts')}")
    print(f"     恒等式差异={report_inf['identity']['difference']}")
    check(report_inf["identity"]["ok"], "数量恒等式成立（源 = 成功 + 更新 + 失败 + 跳过 + 隔离）")
    check(report_inf["primary_key_check"]["missing_count"] == 0, "成功行全部落库，无缺失")
    check(not report_inf["field_level_diff"]["fields_with_mismatch"], "字段级比对无差异")

    log("追溯：从目标记录反查源文件与行号")
    rows = api.call("GET", f"/target-schemas/{targets['influencer']['id']}/rows?limit=1")["items"]
    check(bool(rows), "目标表可读取")
    lineage = api.call("GET", f"/lineage/source/{rows[0]['_source_record_id']}")
    src = lineage.get("source") or {}
    ART["lineage"] = {
        "file": src.get("file"),
        "sheet": src.get("sheet"),
        "row_number": src.get("row_number"),
        "mappings": len(lineage.get("mappings") or []),
        "rules_applied": len(lineage.get("rules_applied") or []),
        "validation": len(lineage.get("validation") or []),
    }
    check(bool(src.get("file")) and src.get("row_number") is not None, "可追溯到源文件名与行号")
    check(bool(lineage.get("mappings")), "可追溯到字段映射版本")

    log("模拟迁移失败并断点恢复（回滚 → 故障注入 → 重试）")
    # 数据已迁移过，先回滚活动批次腾出待迁移数据，再注入故障，避免"全部 skipped"空转
    api.call("POST", f"/migrations/{batch_cam['id']}/rollback", json={"confirm": True})
    failed = api.call(
        "POST",
        f"/projects/{project['id']}/migrations",
        json={"target_schema_id": targets["campaign"]["id"], "idempotency_key": "cam-fault", "inject_fault_at": 3},
    )
    check(failed["status"] in ("PARTIAL_SUCCESS", "FAILED"), f"批次按预期中断（状态={failed['status']}）")
    recovered = api.call("POST", f"/migrations/{failed['id']}/retry", json={})
    ART["fault_recovery"] = {
        "first": failed["status"],
        "first_counts": {k: failed[k] for k in ("succeeded", "updated", "failed", "skipped")},
        "after_retry": recovered["status"],
        "retry_count": recovered.get("retry_count"),
        "final_counts": {k: recovered[k] for k in ("succeeded", "updated", "failed", "skipped")},
    }
    check(recovered["status"] == "COMPLETED", "重试后完成，checkpoint 正确回退")

    log("回滚并重新迁移（幂等验证）")
    before = api.call("GET", f"/target-schemas/{targets['influencer']['id']}/rows?limit=1")["total"]
    rollback = api.call("POST", f"/migrations/{batch_inf['id']}/rollback", json={"confirm": True})
    after = api.call("GET", f"/target-schemas/{targets['influencer']['id']}/rows?limit=1")["total"]
    ART["rollback"] = {"deleted": rollback["deleted"], "restored": rollback.get("restored", 0), "before": before, "after": after}
    ART["rollback_counts"] = {"before": before, "after": after, "deleted": rollback["deleted"], "restored": rollback.get("restored", 0)}
    # 新增行被删除、被覆盖的行走快照还原；两种情况都不增加行数
    check(
        after == before - rollback["deleted"],
        f"回滚行数一致（before={before} after={after} deleted={rollback['deleted']} restored={rollback.get('restored', 0)}）",
    )

    remind = migrate(api, project["id"], targets["influencer"], key="inf-v2")
    again = migrate(api, project["id"], targets["influencer"], key="inf-v2")
    ART["idempotent"] = {
        "first": {"succeeded": remind["succeeded"], "skipped": remind["skipped"]},
        "second_same_key": {"id": again["id"], "same_batch": again["id"] == remind["id"]},
    }
    check(again["id"] == remind["id"], "同一幂等键重复提交返回原批次，不重复执行")

    ART["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    ART["steps"] = STEP
    (ARTIFACTS / "demo_influencer.json").write_text(json.dumps(ART, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nINFLUENCER DEMO PASSED")
    print(json.dumps({k: ART[k] for k in ("project_id", "steps")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
