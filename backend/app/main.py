from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import ai, auth, files, mappings, migrations, projects, reconciliation, rules, validation
from app.core.config import settings
from app.core.errors import ApiError, configure_logging
from app.core.db import engine
from sqlalchemy import text

configure_logging(settings.log_level)
logger = logging.getLogger("edow")

app = FastAPI(
    title="Enterprise Data Onboarding Workbench",
    version="1.0.0",
    description="AI-assisted enterprise data onboarding & migration workbench. LLM suggests, deterministic engines execute.",
    docs_url="/docs",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if settings.is_prod:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.middleware("http")
async def body_limit_middleware(request: Request, call_next):
    """请求体上限：先看 Content-Length 直接拒绝，避免把超大 body 读进内存。

    分块上传（无 Content-Length）由上传接口在读取文件后按 MAX_UPLOAD_MB 二次校验。
    """
    limit = settings.max_request_mb * 1024 * 1024
    raw = request.headers.get("content-length")
    if raw and raw.isdigit() and int(raw) > limit:
        return JSONResponse(
            status_code=413,
            content={
                "error": {
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": f"请求体超过 {settings.max_request_mb} MB 上限",
                    "details": {"limit_mb": settings.max_request_mb},
                }
            },
        )
    return await call_next(request)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_FAILED",
                "message": "请求参数校验失败",
                "details": {"errors": exc.errors()[:10]},
            }
        },
    )


@app.exception_handler(Exception)
async def unhandled_handler(request: Request, exc: Exception):
    logger.exception("unhandled error: %s", exc)
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": "服务内部错误，请查看服务日志", "details": {}}},
    )


for router in (auth.router, projects.router, files.router, mappings.router, rules.router,
               validation.router, migrations.router, reconciliation.router, ai.router):
    app.include_router(router, prefix=settings.api_prefix)


@app.get("/healthz", tags=["ops"])
def healthz():
    db_ok = True
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "db": "ok" if db_ok else "down", "version": app.version,
            "ai": {"provider": settings.ai_provider, "enabled": settings.ai_enabled}}
