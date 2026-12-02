from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_name: str = "Enterprise Data Onboarding Workbench"
    app_env: str = "development"
    api_prefix: str = "/api/v1"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://edow:edow_dev_pwd@localhost:5432/edow"
    db_echo: bool = False

    auth_secret: str = "dev-secret-change-me"
    auth_token_ttl_hours: int = 12

    storage_dir: str = str(BASE_DIR / "storage")
    max_upload_mb: int = 50
    # 批次停在 RUNNING 超过该秒数视为 Worker 崩溃，允许新请求接管
    migration_stale_seconds: int = 900
    chunk_size: int = 500
    allowed_extensions: tuple[str, ...] = (".xlsx", ".xlsm", ".csv", ".json")
    preview_limit: int = 50

    # AI
    ai_provider: str = "heuristic"  # heuristic | deepseek | qwen | openai_compatible
    ai_api_key: str = ""
    ai_base_url: str = ""
    ai_model: str = ""
    ai_timeout_seconds: float = 20.0
    ai_max_retries: int = 2
    ai_temperature: float = 0.0
    ai_confidence_threshold: float = 0.75
    ai_max_samples: int = 5
    # 成本估算单价（美元 / 百万 token）。未配置时报告记 0 并标注 cost_known=false。
    ai_price_input_per_1m: float = 0.0
    ai_price_output_per_1m: float = 0.0
    prompt_version: str = "mapping-v1.2.0"

    # security / demo
    mask_sensitive: bool = True
    # 故障注入是演示用后门，默认关闭；dev/demo 环境显式打开
    allow_fault_injection: bool = False
    # 演示种子（租户/用户/模板）默认不写库，必须显式开启
    seed_demo_data: bool = False
    # prod 下即便误开 SEED_DEMO_DATA，也要这个变量才允许启动
    allow_demo_seed_in_prod: bool = False
    # 演示账号密码：dev/demo 有文档化的固定值；prod 必须显式提供
    demo_admin_password: str = ""
    # 首次管理员初始化（不提供默认密码，必须命令行显式创建）
    initial_admin_email: str = ""
    initial_admin_password: str = ""
    # 请求体上限（MB），默认比上传上限略大，留给 multipart 边界
    max_request_mb: int = 60
    # 登录失败限制：同一 IP + 邮箱在窗口内失败 N 次后锁一段时间
    login_max_attempts: int = 5
    login_lockout_seconds: int = 300
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    @property
    def storage_path(self) -> Path:
        p = Path(self.storage_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def is_prod(self) -> bool:
        return self.app_env.strip().lower() in {"prod", "production"}

    @property
    def is_demo_env(self) -> bool:
        return self.app_env.strip().lower() in {"demo", "development", "test"}

    @property
    def ai_enabled(self) -> bool:
        return self.ai_provider in {"deepseek", "qwen", "openai_compatible"} and bool(self.ai_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()


settings = get_settings()

DEV_SECRET_PREFIXES = ("dev-", "please-", "change-me", "changeme")
MIN_SECRET_LENGTH = 32


def assert_safe_settings(s: "Settings") -> None:
    """启动前自检：把「生产环境绝不能出现」的组合挡在进程启动阶段。

    APP_ENV 同时接受 `prod` 与 `production`：历史上 compose 里写的是 `prod`，
    而旧的判断只认 `production`，导致生产护栏整体失效——这里统一收敛。
    """
    if not s.is_prod:
        return
    secret = (s.auth_secret or "").strip()
    if len(secret) < MIN_SECRET_LENGTH or secret.lower().startswith(DEV_SECRET_PREFIXES):
        raise RuntimeError(
            "Refusing to start: APP_ENV=prod 需要至少 32 位的 AUTH_SECRET（不能使用示例/开发密钥）"
        )
    if s.seed_demo_data and not s.allow_demo_seed_in_prod:
        raise RuntimeError(
            "Refusing to start: APP_ENV=prod 且 SEED_DEMO_DATA=true。"
            "演示种子会写入固定演示账号，生产默认拒绝启动；"
            "确需在演示机以 prod 模式运行，请显式设置 ALLOW_DEMO_SEED_IN_PROD=true"
        )
    if s.seed_demo_data and not (s.demo_admin_password or "").strip():
        raise RuntimeError(
            "Refusing to start: prod 环境开启演示种子时必须提供 DEMO_ADMIN_PASSWORD（不允许内置默认密码）"
        )
    if s.allow_fault_injection:
        raise RuntimeError(
            "Refusing to start: APP_ENV=prod 不允许开启 ALLOW_FAULT_INJECTION（故障注入是演示后门）"
        )


assert_safe_settings(settings)
# tests may point storage elsewhere before import
os.makedirs(settings.storage_dir, exist_ok=True)
