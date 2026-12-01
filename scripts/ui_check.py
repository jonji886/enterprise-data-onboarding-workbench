"""UI smoke check: login, visit all eight pages, capture screenshots and console errors."""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / "docs" / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)

PAGES = [
    ("/", "dashboard"),
    ("/import", "import"),
    ("/mapping", "mapping"),
    ("/cleaning", "cleaning"),
    ("/quality", "quality"),
    ("/migration", "migration"),
    ("/lineage", "lineage"),
    ("/reports", "reports"),
]


def main() -> int:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 950}, locale="zh-CN")
        page = ctx.new_page()
        page.on("console", lambda msg: errors.append(f"{msg.type}: {msg.text}") if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.goto("http://127.0.0.1:5173/login", wait_until="networkidle")
        page.screenshot(path=str(SHOTS / "00-login.png"))
        page.get_by_role("button", name="登录工作台").click()
        page.wait_for_url("http://127.0.0.1:5173/", timeout=20000)
        page.wait_for_timeout(1200)
        for path, name in PAGES:
            page.goto(f"http://127.0.0.1:5173{path}", wait_until="networkidle")
            page.wait_for_timeout(900)
            page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)
            print(f"captured {name}: {page.title()}")
        browser.close()
    if errors:
        print("\nCONSOLE ERRORS:")
        for e in errors[:30]:
            print(" -", e)
        return 1
    print("\nUI OK, no console errors")
    return 0


if __name__ == "__main__":
    sys.exit(main())
