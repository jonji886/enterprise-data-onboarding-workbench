from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api import serializers
from app.api.deps import CurrentUser, Ctx, DbContext
from app.core.config import settings
from app.core.errors import ApiError
from app.core.ratelimit import make_throttle
from app.core.security import create_access_token, verify_password
from app.models import MigrationBatch, MigrationProject, User
from app.schemas import LoginRequest
from app.services import audit

router = APIRouter(tags=["auth"])

# 登录失败限流（进程内，单实例语义；多实例需换共享存储）
login_throttle = make_throttle(settings.login_max_attempts, settings.login_lockout_seconds)


def throttle_key(ip: str | None, email: str) -> str:
    return f"{(ip or 'unknown').strip()}::{(email or '').strip().lower()}"


@router.post("/auth/login")
def login(payload: LoginRequest, db: DbContext, ctx: Ctx):
    key = throttle_key(ctx.ip, payload.email)
    locked = login_throttle.retry_after(key)
    if locked:
        raise ApiError(
            "TOO_MANY_REQUESTS",
            f"登录失败次数过多，请 {locked} 秒后重试",
            429,
            {"retry_after_seconds": locked},
        )
    user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if not user or not verify_password(payload.password, user.hashed_password):
        remaining = login_throttle.register_failure(key)
        raise ApiError(
            "UNAUTHORIZED",
            "邮箱或密码错误",
            401,
            {"remaining_attempts": remaining} if remaining else {"locked": True},
        )
    if not user.is_active:
        raise ApiError("FORBIDDEN", "用户已停用", 403)
    from datetime import datetime, timezone

    login_throttle.reset(key)
    user.last_login_at = datetime.now(timezone.utc)
    audit.log(
        db,
        tenant_id=user.tenant_id,
        action="auth.login",
        entity_type="user",
        entity_id=str(user.id),
        actor=user,
        ip=ctx.ip,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )
    token, expires_at = create_access_token(str(user.id), str(user.tenant_id), user.role)
    db.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires_at,
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "tenant_id": str(user.tenant_id),
        },
    }


@router.get("/auth/me")
def me(user: CurrentUser, db: DbContext):
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "tenant_id": str(user.tenant_id),
        "last_login_at": serializers.dt(user.last_login_at),
    }


@router.post("/auth/logout")
def logout(user: CurrentUser, db: DbContext, ctx: Ctx):
    audit.log(
        db,
        tenant_id=user.tenant_id,
        action="auth.logout",
        entity_type="user",
        entity_id=str(user.id),
        actor=user,
        ip=ctx.ip,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"ok": True}


@router.get("/dashboard/summary")
def dashboard(user: CurrentUser, db: DbContext):
    tenant = user.tenant_id
    projects = db.scalars(select(MigrationProject).where(MigrationProject.tenant_id == tenant)).all()
    batches = db.scalars(
        select(MigrationBatch)
        .where(MigrationBatch.tenant_id == tenant)
        .order_by(MigrationBatch.created_at.desc())
        .limit(10)
    ).all()
    all_batches = db.scalars(select(MigrationBatch).where(MigrationBatch.tenant_id == tenant)).all()
    effective = [b for b in all_batches if b.status in ("COMPLETED", "PARTIAL_SUCCESS")]
    migrated = sum(b.succeeded + b.updated for b in effective)
    attempted = sum(b.succeeded + b.updated + b.failed for b in effective)
    quarantined = int(
        db.scalar(
            text(
                """
                SELECT COALESCE(SUM(rows_quarantined), 0) FROM (
                  SELECT DISTINCT ON (target_schema_id) rows_quarantined
                  FROM validation_runs
                  WHERE tenant_id = :tid
                  ORDER BY target_schema_id, created_at DESC
                ) latest
                """
            ).bindparams(tid=tenant)
        )
        or 0
    )
    project_names = {p.id: p.name for p in projects}
    return {
        "projects": len(projects),
        "batches_total": len(all_batches),
        "records_migrated": migrated,
        "quarantined_records": quarantined,
        "success_rate": round(migrated / attempted, 4) if attempted else None,
        "recent_batches": [
            {
                "id": str(b.id),
                "batch_no": b.batch_no,
                "project_name": project_names.get(b.project_id, "-"),
                "status": b.status,
                "succeeded": b.succeeded,
                "failed": b.failed,
                "quarantined": b.quarantined,
                "finished_at": serializers.dt(b.finished_at),
                "created_at": serializers.dt(b.created_at),
            }
            for b in batches
        ],
        "status_distribution": {
            status: sum(1 for b in all_batches if b.status == status)
            for status in sorted({b.status for b in all_batches})
        },
        "ai": {
            "provider": settings.ai_provider,
            "enabled": settings.ai_enabled,
            "mode": "llm" if settings.ai_enabled else "heuristic",
        },
    }
