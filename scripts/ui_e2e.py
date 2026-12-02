"""UI 端到端验收：真实浏览器走完 8 个页面，并对关键数据做断言。

前置条件：
  1) 后端运行在 http://127.0.0.1:8000
  2) 前端运行在 http://127.0.0.1:5173
  3) 已执行 scripts/demo_e2e.py（或任意一次完整迁移）

用法：python3 scripts/ui_e2e.py [--web http://127.0.0.1:5173] [--api http://127.0.0.1:8000]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx
from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs" / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)

CHECKS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append(f"{'PASS' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}")
    if not ok:
        raise AssertionError(f"{name} 失败 {detail}")


def latest_project(api: str) -> dict:
    with httpx.Client(timeout=30) as client:
        token = client.post(f"{api}/api/v1/auth/login", json={"email": "admin@demo.local", "password": "Demo1234!"}).json()[
            "access_token"
        ]
        headers = {"Authorization": f"Bearer {token}"}
        projects = client.get(f"{api}/api/v1/projects", headers=headers).json()["items"]
        assert projects, "没有项目，请先运行 scripts/demo_e2e.py"
        project = projects[0]
        batches = client.get(f"{api}/api/v1/projects/{project['id']}/migrations", headers=headers).json()["items"]
        summary = client.get(f"{api}/api/v1/projects/{project['id']}/reports/summary", headers=headers)
        return {
            "id": project["id"],
            "name": project["name"],
            "batches": batches,
            "summary": summary.json() if summary.status_code == 200 else {},
        }


def visit(page: Page, web: str, path: str, shot: str | None = None, full: bool = True) -> None:
    page.goto(f"{web}{path}", wait_until="networkidle")
    page.wait_for_timeout(700)
    if shot:
        page.screenshot(path=str(SHOTS / f"{shot}.png"), full_page=full)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web", default="http://127.0.0.1:5173")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    info = latest_project(args.api)
    completed = [b for b in info["batches"] if b["status"] == "COMPLETED"]
    assert completed, "没有已完成的批次，请先运行 scripts/demo_e2e.py"

    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 950}, locale="zh-CN")
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))

        # 1. 登录
        page.goto(f"{args.web}/login", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "00-login.png"))
        page.get_by_role("button", name="登录工作台").click()
        page.wait_for_url(f"{args.web}/", timeout=20000)
        page.evaluate("id => localStorage.setItem('edow_project', id)", info["id"])
        check("登录并进入工作台", True)

        # 2. 仪表盘：真实统计数字
        visit(page, args.web, "/", "dashboard")
        expect(page.get_by_role("heading", name="项目仪表盘")).to_be_visible()
        expect(page.get_by_text("成功迁移记录", exact=True)).to_be_visible()
        body = page.inner_text("body")
        migrated = info["summary"].get("records_migrated")
        if migrated is not None:
            check("仪表盘展示真实迁移记录数", str(migrated) in body.replace(",", ""), f"expect {migrated}")
        else:
            check("仪表盘展示迁移记录卡片", "成功迁移记录" in body)

        # 3. 数据导入：文件与数据集
        visit(page, args.web, "/import", "import")
        body = page.inner_text("body")
        check("导入页展示原始文件", "customer_old.xlsx" in body)
        check("导入页展示已解析数据集", "客户主表" in body)
        check("导入页展示画像统计", "数据画像" in body)

        # 4. Schema 映射：显式选择客户主表数据集
        visit(page, args.web, "/mapping")
        page.locator(".ant-select", has_text="CSV").first.click()
        page.wait_for_timeout(400)
        page.locator(".ant-select-item-option-content", has_text="客户主表").first.click()
        page.wait_for_timeout(1200)
        page.screenshot(path=str(SHOTS / "mapping.png"), full_page=True)
        body = page.inner_text("body")
        check("映射页展示字段映射", "customer_code" in body and "客户编号" in body)
        check("映射页展示审批状态", "已通过" in body or "待审批" in body)

        # 5. 数据清洗
        visit(page, args.web, "/cleaning", "cleaning")
        body = page.inner_text("body")
        check("清洗页展示规则链", "规则链" in body)
        check("清洗页展示清洗预览", "清洗预览" in body)

        # 6. 数据质量 + 隔离区
        visit(page, args.web, "/quality", "quality")
        body = page.inner_text("body")
        check("质量页展示校验结果", "数据质量" in body)
        check("质量页展示隔离异常", "隔离" in body)

        # 7. 数据迁移：批次状态与回滚入口
        visit(page, args.web, "/migration", "migration")
        body = page.inner_text("body")
        check("迁移页展示批次", "迁移批次" in body)
        check("迁移页展示完成状态", "已完成" in body)
        check("迁移页提供回滚操作", "回滚" in body)

        # 8. 数据追溯：查询已迁移记录
        visit(page, args.web, "/lineage", "lineage")
        page.get_by_placeholder("输入目标记录 ID，例如 C000002").fill("C000002")
        page.get_by_role("button", name="查询链路").click()
        page.wait_for_timeout(1500)
        body = page.inner_text("body")
        check("追溯页展示源文件", "customer_old.xlsx" in body)
        check("追溯页展示源行号", "行号" in body or "row_number" in body)
        page.screenshot(path=str(SHOTS / "lineage_result.png"), full_page=True)

        # 9. 数据核对：运行 12 维核对 → 看结论与维度表
        visit(page, args.web, "/reconciliation")
        page.get_by_role("button", name="运行核对").click()
        page.wait_for_timeout(2500)
        page.screenshot(path=str(SHOTS / "reconciliation.png"), full_page=True)
        body = page.inner_text("body")
        check("核对页展示 12 维度", body.count("自然键完整性") >= 1 and "溯源可追溯性" in body)
        check("核对页展示结论条", ("核对通过" in body) or ("核对未通过" in body))
        check("核对页展示差异明细区", "差异明细" in body)

        # 10. 迁移报告：数量核对 / 字段差异 / 金额核对
        visit(page, args.web, "/reports", "reports")
        body = page.inner_text("body")
        check("报告页展示数量核对", "数量核对" in body)
        check("报告页展示字段级差异", "字段级差异" in body)
        check("报告页展示金额核对", "金额汇总核对" in body)

        browser.close()

    if errors:
        print("CONSOLE ERRORS:")
        for e in errors[:20]:
            print(" -", e)
        return 1

    print("\n".join(CHECKS))
    print(f"\nUI E2E PASSED ({len(CHECKS)} assertions), screenshots in {SHOTS}")
    (SHOTS / "ui_e2e_result.json").write_text(json.dumps(CHECKS, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print("\n".join(CHECKS))
        print(f"\nUI E2E FAILED: {exc}")
        sys.exit(1)
