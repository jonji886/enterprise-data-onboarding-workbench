"""首次管理员初始化（生产环境唯一推荐路径）。

设计约束：
- **没有默认密码**：口令必须从 stdin 或环境变量读入，且 >= 12 位；命令行参数传口令会进 shell history，不支持。
- **必须显式执行**：容器启动只跑迁移，不会自动建管理员；没有用户时系统就是不能登录。
- 已存在同名用户默认拒绝，避免静默改掉线上口令；确需重置用 `--reset-password`。

用法：
    python -m app.cli.create_admin --tenant "Acme" --email admin@acme.com --role ADMIN
    echo 'S3cure-Passw0rd!' | python -m app.cli.create_admin --tenant Acme --email admin@acme.com --password-stdin
"""

from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy import select

from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import Tenant, User
from app.services import audit

MIN_PASSWORD_LENGTH = 12


def _read_password(args: argparse.Namespace) -> str:
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = os.environ.get("INITIAL_ADMIN_PASSWORD", "")
    if not password:
        raise SystemExit(
            "缺少口令：请用 --password-stdin 或环境变量 INITIAL_ADMIN_PASSWORD 提供（不支持命令行明文传参）"
        )
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"口令至少 {MIN_PASSWORD_LENGTH} 位")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="显式初始化管理员账号（无默认密码）")
    parser.add_argument("--tenant", required=True, help="租户名称；不存在会创建")
    parser.add_argument("--tenant-slug", default="", help="租户 slug，默认由名称派生")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default="Administrator")
    parser.add_argument("--role", default="ADMIN", choices=["ADMIN", "ENGINEER", "VIEWER"])
    parser.add_argument("--password-stdin", action="store_true", help="从标准输入读取口令")
    parser.add_argument("--reset-password", action="store_true", help="用户已存在时重置口令")
    args = parser.parse_args(argv)

    password = _read_password(args)
    email = args.email.strip().lower()
    slug = args.tenant_slug or "".join(
        c.lower() if c.isalnum() else "-" for c in args.tenant.strip()
    ).strip("-") or "default"

    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == slug))
        if not tenant:
            tenant = Tenant(name=args.tenant.strip(), slug=slug)
            db.add(tenant)
            db.flush()
            print(f"tenant created: {slug}")

        existing = db.scalar(select(User).where(User.tenant_id == tenant.id, User.email == email))
        if existing and not args.reset_password:
            raise SystemExit(f"用户 {email} 已存在；如需重置口令请加 --reset-password")
        if existing:
            existing.hashed_password = hash_password(password)
            existing.role = args.role
            existing.is_active = True
            action = "admin.password_reset"
            print(f"password reset: {email}")
        else:
            db.add(
                User(
                    tenant_id=tenant.id,
                    email=email,
                    full_name=args.name,
                    hashed_password=hash_password(password),
                    role=args.role,
                )
            )
            action = "admin.created"
            print(f"admin created: {email} ({args.role})")

        audit.log(
            db,
            tenant_id=tenant.id,
            action=action,
            entity_type="user",
            entity_id=email,
            detail={"role": args.role, "via": "cli"},
        )
        db.commit()
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
