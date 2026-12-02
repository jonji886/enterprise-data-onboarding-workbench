"""部署与运行安全（P1）。

关注点：生产默认值是否安全、错误配置能不能启动、限流与请求体上限是否真的生效。
配置类断言必须验「拒绝启动」，不是只看代码里有 if。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.core.config import Settings, assert_safe_settings
from app.core.ratelimit import LoginThrottle

ROOT = Path(__file__).resolve().parents[2]
SAFE_SECRET = "0123456789abcdef0123456789abcdef0123456789ab"


def _prod(**kw) -> Settings:
    base = {
        "app_env": "prod",
        "auth_secret": SAFE_SECRET,
        "seed_demo_data": False,
        "allow_demo_seed_in_prod": False,
        "allow_fault_injection": False,
    }
    base.update(kw)
    return Settings(**base)  # type: ignore[arg-type]


def test_prod_rejects_weak_or_example_secret():
    for secret in ("dev-secret-change-me", "dev-anything", "please-change-this", "short"):
        with pytest.raises(RuntimeError, match="AUTH_SECRET"):
            assert_safe_settings(_prod(auth_secret=secret))


def test_prod_and_production_are_treated_the_same():
    """历史缺陷：代码只认 production，compose 写的是 prod，导致生产护栏整体失效。"""
    assert Settings(app_env="prod", auth_secret=SAFE_SECRET).is_prod is True
    assert Settings(app_env="production", auth_secret=SAFE_SECRET).is_prod is True
    assert Settings(app_env="demo", auth_secret=SAFE_SECRET).is_prod is False


def test_prod_refuses_demo_seed_by_default():
    with pytest.raises(RuntimeError, match="SEED_DEMO_DATA"):
        assert_safe_settings(_prod(seed_demo_data=True))


def test_prod_allows_demo_seed_only_with_explicit_optin_and_password():
    with pytest.raises(RuntimeError, match="DEMO_ADMIN_PASSWORD"):
        assert_safe_settings(_prod(seed_demo_data=True, allow_demo_seed_in_prod=True))
    # 显式双重确认后才允许
    assert_safe_settings(
        _prod(seed_demo_data=True, allow_demo_seed_in_prod=True, demo_admin_password="S3cure-Passw0rd!")
    )


def test_prod_refuses_fault_injection():
    with pytest.raises(RuntimeError, match="FAULT_INJECTION"):
        assert_safe_settings(_prod(allow_fault_injection=True))


def test_demo_env_is_not_blocked():
    assert_safe_settings(
        Settings(app_env="demo", auth_secret="dev-secret", seed_demo_data=True, allow_fault_injection=True)
    )


def test_seed_refuses_to_write_demo_accounts_in_prod():
    from app import seed as seed_module

    with pytest.raises(RuntimeError, match="演示种子"):
        seed_module.seed(_prod(seed_demo_data=True))
    # prod 且缺密码时也不能悄悄用兜底口令
    with pytest.raises(RuntimeError, match="DEMO_ADMIN_PASSWORD"):
        seed_module.demo_password("admin@demo.local", _prod())


def test_login_lockout_after_repeated_failures(client):
    """真实登录接口：连续失败后返回 429，而不是继续允许爆破。"""
    email = f"nobody-{uuid.uuid4().hex[:8]}@example.com"
    last = None
    for i in range(5):
        last = client.post("/api/v1/auth/login", json={"email": email, "password": "WrongPass123!"})
        assert last.status_code == 401, last.text
    blocked = client.post("/api/v1/auth/login", json={"email": email, "password": "WrongPass123!"})
    assert blocked.status_code == 429, blocked.text
    assert blocked.json()["error"]["code"] == "TOO_MANY_REQUESTS"
    assert blocked.json()["error"]["details"]["retry_after_seconds"] > 0
    # 第 5 次失败即触发锁定：返回 locked=true，并在下一次请求升级为 429
    assert last is not None and last.json()["error"]["details"].get("locked") is True


def test_throttle_window_resets_on_success():
    throttle = LoginThrottle(max_attempts=3, lockout_seconds=60)
    assert throttle.register_failure("k") == 2
    throttle.reset("k")
    assert throttle.retry_after("k") == 0
    assert throttle.register_failure("k") == 2


def test_oversized_request_is_rejected(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "max_request_mb", 0)
    resp = client.post("/api/v1/auth/login", json={"email": "a@b.com", "password": "x"})
    assert resp.status_code == 413, resp.text
    assert resp.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_security_headers_present(client):
    resp = client.get("/healthz")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert "geolocation=()" in resp.headers["Permissions-Policy"]


def test_compose_does_not_expose_db_and_api_in_prod_baseline():
    text = (ROOT / "docker-compose.yml").read_text()
    db_block = text.split("  api:", 1)[0]
    api_block = text.split("  api:", 1)[1].split("  web:", 1)[0]
    assert "ports:" not in db_block, "生产基线不得把数据库端口映射到主机"
    assert "ports:" not in api_block, "生产基线不得把 API 端口映射到主机"
    assert "SEED_DEMO_DATA: ${SEED_DEMO_DATA:-false}" in text
    assert "ALLOW_FAULT_INJECTION: ${ALLOW_FAULT_INJECTION:-false}" in text

    demo = (ROOT / "docker-compose.demo.yml").read_text()
    assert 'SEED_DEMO_DATA: "true"' in demo
    assert "APP_ENV: demo" in demo


def test_env_example_has_no_real_credentials():
    text = (ROOT / ".env.example").read_text()
    for leaked in ("Demo1234!", "Engineer1234!", "edow_dev_pwd", "compose-verify"):
        assert leaked not in text, f".env.example 不应包含真实口令：{leaked}"
    assert "SEED_DEMO_DATA=false" in text
    assert "ALLOW_FAULT_INJECTION=false" in text


def test_entrypoint_does_not_seed_by_default():
    text = (ROOT / "backend" / "entrypoint.sh").read_text()
    assert 'SEED_DEMO_DATA:-false' in text
    assert "app.cli.create_admin" in text, "首次管理员必须显式创建，不能被 entrypoint 自动建"
