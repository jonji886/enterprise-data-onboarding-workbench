from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import TokenError, decode_access_token
from app.models import User

bearer = HTTPBearer(auto_error=False)

ROLE_RANK = {"VIEWER": 1, "ENGINEER": 2, "ADMIN": 3}


@dataclass
class RequestContext:
    ip: str | None
    user_agent: str | None
    request_id: str | None


def request_context(request: Request) -> RequestContext:
    return RequestContext(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=request.headers.get("x-request-id"),
    )


def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    if not credentials:
        raise ApiError("UNAUTHORIZED", "缺少访问令牌", 401)
    try:
        payload = decode_access_token(credentials.credentials)
    except TokenError as exc:
        raise ApiError("UNAUTHORIZED", f"令牌无效: {exc}", 401) from exc
    user = db.scalar(
        select(User).where(User.id == uuid.UUID(payload["sub"]), User.tenant_id == uuid.UUID(payload["tenant"]))
    )
    if not user or not user.is_active:
        raise ApiError("UNAUTHORIZED", "用户不存在或已停用", 401)
    return user


def require_role(*roles: str):
    def checker(user: Annotated[User, Depends(current_user)]) -> User:
        # 允许角色列表是"任一满足"，因此下界取最小角色等级（此前误用 max 导致
        # require_role("ENGINEER", "ADMIN") 实际只放行 ADMIN）
        if ROLE_RANK.get(user.role, 0) < min(ROLE_RANK.get(r, 99) for r in roles):
            raise ApiError("FORBIDDEN", f"需要角色 {'/'.join(roles)}", 403)
        return user

    return checker


CurrentUser = Annotated[User, Depends(current_user)]
EngineerUser = Annotated[User, Depends(require_role("ENGINEER", "ADMIN"))]
AdminUser = Annotated[User, Depends(require_role("ADMIN"))]
DbContext = Annotated[Session, Depends(get_db)]
Ctx = Annotated[RequestContext, Depends(request_context)]
