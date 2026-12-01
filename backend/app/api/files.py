from __future__ import annotations

import uuid

from fastapi import APIRouter, File, Query, UploadFile
from sqlalchemy import func, select

from app.api import serializers
from app.api.deps import Ctx, CurrentUser, DbContext, EngineerUser
from app.core.config import settings
from app.core.errors import ApiError
from app.models import MigrationProject, SourceFile, SourceRow, SourceSchema
from app.schemas import IngestRequest
from app.services import ingestion, profiling

router = APIRouter(tags=["ingestion"])


def _project(db, project_id: uuid.UUID, tenant_id: uuid.UUID, *, active: bool = False) -> MigrationProject:
    project = db.scalar(
        select(MigrationProject).where(MigrationProject.id == project_id, MigrationProject.tenant_id == tenant_id)
    )
    if not project:
        raise ApiError("NOT_FOUND", "项目不存在", 404)
    if active and project.status == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，禁止继续导入数据", 409)
    return project


@router.post("/projects/{project_id}/files", status_code=201)
def upload_file(
    project_id: uuid.UUID,
    user: EngineerUser,
    db: DbContext,
    ctx: Ctx,
    file: UploadFile = File(...),
):
    _project(db, project_id, user.tenant_id, active=True)
    record, duplicate = ingestion.store_file(
        db,
        project_id=project_id,
        tenant_id=user.tenant_id,
        filename=file.filename or "upload",
        stream=file.file,
        content_type=file.content_type,
        user=user,
        ip=ctx.ip,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )
    db.commit()
    return serializers.file(record, duplicate)


@router.get("/projects/{project_id}/files")
def list_files(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    _project(db, project_id, user.tenant_id)
    rows = db.scalars(
        select(SourceFile).where(SourceFile.project_id == project_id).order_by(SourceFile.created_at.desc())
    ).all()
    return {"items": [serializers.file(f) for f in rows], "total": len(rows)}


@router.get("/files/{file_id}")
def file_detail(file_id: uuid.UUID, user: CurrentUser, db: DbContext):
    record = db.scalar(select(SourceFile).where(SourceFile.id == file_id, SourceFile.tenant_id == user.tenant_id))
    if not record:
        raise ApiError("NOT_FOUND", "文件不存在", 404)
    schemas = db.scalars(
        select(SourceSchema)
        .where(SourceSchema.source_file_id == record.id, SourceSchema.is_active.is_(True))
        .order_by(SourceSchema.sheet_name)
    ).all()
    return {**serializers.file(record), "source_schemas": [serializers.source_schema(s) for s in schemas]}


@router.get("/files/{file_id}/preview")
def preview_file(
    file_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    sheet: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
):
    return ingestion.preview(db, file_id, user.tenant_id, sheet, limit)


@router.post("/files/{file_id}/ingest")
def ingest_file(file_id: uuid.UUID, payload: IngestRequest, user: EngineerUser, db: DbContext, ctx: Ctx):
    schemas = ingestion.ingest(
        db,
        file_id=file_id,
        tenant_id=user.tenant_id,
        sheets=payload.sheets,
        header_row=payload.header_row,
        user=user,
        ip=ctx.ip,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )
    db.commit()
    return {"items": [serializers.source_schema(s) for s in schemas]}


@router.get("/projects/{project_id}/source-schemas")
def list_source_schemas(project_id: uuid.UUID, user: CurrentUser, db: DbContext):
    _project(db, project_id, user.tenant_id)
    rows = db.scalars(
        select(SourceSchema)
        .where(SourceSchema.project_id == project_id, SourceSchema.is_active.is_(True))
        .order_by(SourceSchema.created_at.desc())
    ).all()
    return {"items": [serializers.source_schema(s) for s in rows], "total": len(rows)}


@router.get("/source-schemas/{schema_id}")
def source_schema_detail(schema_id: uuid.UUID, user: CurrentUser, db: DbContext):
    schema = db.scalar(
        select(SourceSchema).where(SourceSchema.id == schema_id, SourceSchema.tenant_id == user.tenant_id)
    )
    if not schema:
        raise ApiError("NOT_FOUND", "源 Schema 不存在", 404)
    return {**serializers.source_schema(schema), "file": serializers.file(db.get(SourceFile, schema.source_file_id))}


@router.get("/source-schemas/{schema_id}/rows")
def source_rows(
    schema_id: uuid.UUID,
    user: CurrentUser,
    db: DbContext,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
):
    schema = db.scalar(
        select(SourceSchema).where(SourceSchema.id == schema_id, SourceSchema.tenant_id == user.tenant_id)
    )
    if not schema:
        raise ApiError("NOT_FOUND", "源 Schema 不存在", 404)
    total = int(
        db.scalar(
            select(func.count(SourceRow.id)).where(
                SourceRow.source_schema_id == schema.id, SourceRow.is_empty.is_(False)
            )
        )
        or 0
    )
    rows = db.scalars(
        select(SourceRow)
        .where(SourceRow.source_schema_id == schema.id, SourceRow.is_empty.is_(False))
        .order_by(SourceRow.row_number)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "items": [
            {
                "id": str(r.id),
                "record_id": str(r.record_id),
                "row_number": r.row_number,
                "data": r.data,
                "row_hash": r.row_hash,
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/source-schemas/{schema_id}/profile")
def schema_profile(schema_id: uuid.UUID, user: CurrentUser, db: DbContext):
    return profiling.profile_of(db, schema_id, user.tenant_id)
