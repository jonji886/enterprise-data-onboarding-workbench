from __future__ import annotations

from sqlalchemy import select

from app.adapters import SPECS
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import IndustryTemplate, Tenant, User

DEMO_USERS = [
    ("admin@demo.local", "Demo1234!", "Demo Admin", "ADMIN"),
    ("engineer@demo.local", "Engineer1234!", "FDE Engineer", "ENGINEER"),
    ("viewer@demo.local", "Viewer1234!", "Readonly Viewer", "VIEWER"),
]


def seed() -> None:
    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == "demo"))
        if not tenant:
            tenant = Tenant(name="Demo Enterprise", slug="demo")
            db.add(tenant)
            db.flush()
            print(f"tenant created: {tenant.id}")
        for email, password, name, role in DEMO_USERS:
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
            print(f"user created: {email} / {password} ({role})")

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
