from __future__ import annotations

import secrets

from sqlalchemy import select

from app.adapters import SPECS
from app.core.config import Settings, settings as global_settings
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import IndustryTemplate, Tenant, User

# dev/demo 文档化的演示口令（README 与演示脚本使用）；prod 一律要求显式 DEMO_ADMIN_PASSWORD
DEMO_PASSWORDS = {
    "admin@demo.local": "Demo1234!",
    "engineer@demo.local": "Engineer1234!",
    "viewer@demo.local": "Viewer1234!",
}
DEMO_ACCCOUNTS = [
    ("admin@demo.local", "Demo Admin", "ADMIN"),
    ("engineer@demo.local", "FDE Engineer", "ENGINEER"),
    ("viewer@demo.local", "Readonly Viewer", "VIEWER"),
]


def demo_password(email: str, cfg: Settings) -> str:
    """演示账号口令。

    - prod：必须显式给 DEMO_ADMIN_PASSWORD，缺省直接报错（不内置默认管理员密码）
    - dev/demo：使用文档化口令并打印提醒
    """
    if cfg.is_prod:
        provided = (cfg.demo_admin_password or "").strip()
        if len(provided) < 12:
            raise RuntimeError("prod 环境写演示种子需要 DEMO_ADMIN_PASSWORD（>=12 位）")
        return provided
    return DEMO_PASSWORDS.get(email) or secrets.token_urlsafe(12)


def seed(cfg: Settings | None = None) -> None:
    cfg = cfg or global_settings
    if cfg.is_prod and not cfg.allow_demo_seed_in_prod:
        raise RuntimeError(
            "拒绝在 APP_ENV=prod 下写入演示种子：请设置 ALLOW_DEMO_SEED_IN_PROD=true 明确接受，"
            "或改用 `python -m app.cli.create_admin` 显式初始化管理员"
        )
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == "demo"))
        if not tenant:
            tenant = Tenant(name="Demo Enterprise", slug="demo")
            db.add(tenant)
            db.flush()
            print(f"tenant created: {tenant.id}")
        for email, name, role in DEMO_ACCCOUNTS:
            password = demo_password(email, cfg)
            existing = db.scalar(select(User).where(User.tenant_id == tenant.id, User.email == email))
            if existing:
                continue
            db.add(
                User(
                    tenant_id=tenant.id,
                    email=email,
                    full_name=name,
                    hashed_password=hash_password(password),
                    role=role,
                )
            )
            if cfg.is_prod:
                print(f"user created: {email} ({role})")
            else:
                print(f"user created: {email} / {password} ({role}) [demo only]")

        for spec in SPECS.values():
            existing = db.scalar(
                select(IndustryTemplate).where(
                    IndustryTemplate.code == spec.industry,
                    IndustryTemplate.entity == spec.entity,
                    IndustryTemplate.version == 1,
                )
            )
            if existing:
                continue
            template = spec.to_template()
            db.add(
                IndustryTemplate(
                    code=template["code"],
                    entity=template["entity"],
                    name=template["name"],
                    version=1,
                    description=template["description"],
                    fields=template["fields"],
                    natural_key=template["natural_key"],
                    default_rules=template["default_rules"],
                    synonyms=template["synonyms"],
                )
            )
        db.commit()
        print("seed completed")


if __name__ == "__main__":
    seed()
