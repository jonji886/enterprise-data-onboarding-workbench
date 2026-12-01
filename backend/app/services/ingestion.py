from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import ApiError
from app.models import MigrationProject, SourceFile, SourceRow, SourceSchema, User
from app.services import audit
from app.services.parsing import (
    build_fields,
    decode_text,
    is_blank_row,
    parse_file,
    sha256_hex,
    xlsx_sheet_names,
)

ALLOWED_MIME = {
    ".xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",
        "application/zip",
    },
    ".xlsm": {
        "application/vnd.ms-excel.sheet.macroEnabled.12",
        "application/octet-stream",
        "application/zip",
    },
    ".csv": {"text/csv", "application/csv", "text/plain", "application/vnd.ms-excel", "application/octet-stream"},
    ".json": {"application/json", "text/json", "text/plain", "application/octet-stream"},
}

SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._\u4e00-\u9fa5 -]")


def sanitize_filename(name: str) -> str:
    base = os.path.basename((name or "").replace("\\", "/"))
    base = base.replace("\x00", "").strip()
    base = SAFE_NAME_RE.sub("_", base)
    base = base.lstrip(".")
    base = re.sub(r"\.{2,}", ".", base)
    if not base:
        base = "upload"
    return base[:120]


def validate_upload(filename: str, content_type: str | None, head: bytes, size: int) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in settings.allowed_extensions:
        raise ApiError("UNSUPPORTED_FILE_TYPE", f"不支持的文件类型 {ext or '(none)'}", 415)
    if size <= 0:
        raise ApiError("VALIDATION_FAILED", "空文件", 422)
    if size > settings.max_upload_mb * 1024 * 1024:
        raise ApiError("FILE_TOO_LARGE", f"文件超过 {settings.max_upload_mb}MB 限制", 413)
    if content_type and content_type.split(";")[0].strip() not in ALLOWED_MIME.get(ext, set()):
        raise ApiError("UNSUPPORTED_FILE_TYPE", f"Content-Type 不被允许: {content_type}", 415)
    if ext in (".xlsx", ".xlsm"):
        if not head.startswith(b"PK\x03\x04"):
            raise ApiError("UNSUPPORTED_FILE_TYPE", "文件不是合法的 xlsx（缺少 ZIP 签名）", 415)
    else:
        if b"\x00" in head[:4096]:
            raise ApiError("UNSUPPORTED_FILE_TYPE", "文件包含二进制内容，疑似伪造扩展名", 415)
    return ext


def _project(db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID) -> MigrationProject:
    project = db.scalar(
        select(MigrationProject).where(
            MigrationProject.id == project_id, MigrationProject.tenant_id == tenant_id
        )
    )
    if not project:
        raise ApiError("NOT_FOUND", "项目不存在", 404)
    return project


def store_file(
    db: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    filename: str,
    stream: BinaryIO,
    content_type: str | None,
    user: User,
    ip: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
) -> tuple[SourceFile, bool]:
    project = _project(db, project_id, tenant_id)
    safe_name = sanitize_filename(filename)
    ext = Path(safe_name).suffix.lower()

    tmp_path = settings.storage_path / f".tmp-{uuid.uuid4().hex}{ext}"
    hasher = __import__("hashlib").sha256()
    size = 0
    with open(tmp_path, "wb") as out:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > settings.max_upload_mb * 1024 * 1024:
                out.close()
                tmp_path.unlink(missing_ok=True)
                raise ApiError("FILE_TOO_LARGE", f"文件超过 {settings.max_upload_mb}MB 限制", 413)
            hasher.update(chunk)
            out.write(chunk)
    digest = hasher.hexdigest()
    with open(tmp_path, "rb") as fh:
        head = fh.read(4096)
    try:
        validate_upload(safe_name, content_type, head, size)
    except ApiError:
        tmp_path.unlink(missing_ok=True)
        raise

    existing = db.scalar(
        select(SourceFile).where(SourceFile.project_id == project_id, SourceFile.content_sha256 == digest)
    )
    if existing:
        tmp_path.unlink(missing_ok=True)
        audit.log(
            db,
            tenant_id=tenant_id,
            project_id=project_id,
            action="file.duplicate_upload",
            entity_type="source_file",
            entity_id=str(existing.id),
            actor=user,
            detail={"filename": safe_name, "sha256": digest, "existing_version": existing.version},
            ip=ip,
            user_agent=user_agent,
            request_id=request_id,
        )
        return existing, True

    version = int(
        db.scalar(
            select(func.coalesce(func.max(SourceFile.version), 0)).where(
                SourceFile.project_id == project_id, SourceFile.original_filename == safe_name
            )
        )
        or 0
    ) + 1

    target_dir = settings.storage_path / str(tenant_id) / str(project.id)
    target_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    stored_path = target_dir / stored_name
    shutil.move(str(tmp_path), stored_path)
    os.chmod(stored_path, 0o444)

    encoding = "binary"
    encoding_conf = 1.0
    sheet_names: list[str] = []
    meta: dict[str, Any] = {}
    if ext in (".xlsx", ".xlsm"):
        try:
            sheet_names = xlsx_sheet_names(str(stored_path))
        except Exception as exc:  # noqa: BLE001
            stored_path.unlink(missing_ok=True)
            raise ApiError("VALIDATION_FAILED", f"无法读取 Excel 文件: {exc}", 422) from exc
        meta["sheet_count"] = len(sheet_names)
    else:
        raw = stored_path.read_bytes()
        _, encoding, encoding_conf = decode_text(raw)
        try:
            if ext == ".csv":
                text = raw.decode(encoding, errors="replace")
                meta["line_count_estimate"] = text.count("\n") + 1
            else:
                json.loads(raw.decode(encoding, errors="replace"))
        except Exception as exc:  # noqa: BLE001
            stored_path.unlink(missing_ok=True)
            raise ApiError("VALIDATION_FAILED", f"文件内容无法解析: {exc}", 422) from exc

    record = SourceFile(
        tenant_id=tenant_id,
        project_id=project.id,
        original_filename=safe_name,
        stored_path=str(stored_path.relative_to(settings.storage_path)),
        content_sha256=digest,
        size_bytes=size,
        mime_type=(content_type or "").split(";")[0].strip(),
        extension=ext,
        encoding=encoding,
        encoding_confidence=encoding_conf,
        sheet_names=sheet_names,
        version=version,
        status="STORED",
        meta=meta,
        uploaded_by=user.id,
    )
    db.add(record)
    db.flush()
    audit.log(
        db,
        tenant_id=tenant_id,
        project_id=project_id,
        action="file.uploaded",
        entity_type="source_file",
        entity_id=str(record.id),
        actor=user,
        detail={"filename": safe_name, "bytes": size, "sha256": digest, "version": version, "sheets": sheet_names},
        ip=ip,
        user_agent=user_agent,
        request_id=request_id,
    )
    return record, False


def absolute_path(file: SourceFile) -> Path:
    path = (settings.storage_path / file.stored_path).resolve()
    root = settings.storage_path.resolve()
    if root not in path.parents:
        raise ApiError("FORBIDDEN", "非法文件路径", 403)
    if not path.exists():
        raise ApiError("NOT_FOUND", "原始文件缺失", 404)
    return path


def preview(db: Session, file_id: uuid.UUID, tenant_id: uuid.UUID, sheet: str | None, limit: int = 20) -> dict[str, Any]:
    record = db.scalar(select(SourceFile).where(SourceFile.id == file_id, SourceFile.tenant_id == tenant_id))
    if not record:
        raise ApiError("NOT_FOUND", "文件不存在", 404)
    ext = record.extension
    sheet_name = sheet or (record.sheet_names[0] if record.sheet_names else None)
    if ext in (".xlsx", ".xlsm") and not sheet_name:
        raise ApiError("VALIDATION_FAILED", "请指定 Sheet", 422)
    result = parse_file(str(absolute_path(record)), ext, sheet_name, 1, max_rows=limit)
    if ext in (".xlsx", ".xlsm"):
        headers, rows = result  # type: ignore[misc]
    else:
        headers, rows, _, _ = result  # type: ignore[misc]
    return {
        "file_id": str(record.id),
        "sheet": sheet_name,
        "headers": headers,
        "rows": [{"row_number": n, "values": values} for n, values in rows],
        "limit": limit,
    }


def ingest(
    db: Session,
    *,
    file_id: uuid.UUID,
    tenant_id: uuid.UUID,
    sheets: list[str] | None,
    header_row: int,
    user: User,
    ip: str | None = None,
    user_agent: str | None = None,
    request_id: str | None = None,
) -> list[SourceSchema]:
    record = db.scalar(select(SourceFile).where(SourceFile.id == file_id, SourceFile.tenant_id == tenant_id))
    if not record:
        raise ApiError("NOT_FOUND", "文件不存在", 404)
    ext = record.extension
    path = str(absolute_path(record))
    selected = sheets or ([record.sheet_names[0]] if record.sheet_names else [None])
    if ext in (".xlsx", ".xlsm"):
        available = record.sheet_names
        invalid = [s for s in selected if s not in available]
        if invalid:
            raise ApiError("VALIDATION_FAILED", f"Sheet 不存在: {invalid}", 422)

    created: list[SourceSchema] = []
    for sheet in selected:
        result = parse_file(path, ext, sheet, header_row)
        encoding = record.encoding
        encoding_conf = float(record.encoding_confidence)
        if ext in (".xlsx", ".xlsm"):
            headers, rows = result  # type: ignore[misc]
        else:
            headers, rows, encoding, encoding_conf = result  # type: ignore[misc]
        if not headers:
            raise ApiError("VALIDATION_FAILED", f"Sheet {sheet} 未找到表头", 422)

        prev_version = int(
            db.scalar(
                select(func.coalesce(func.max(SourceSchema.version), 0)).where(
                    SourceSchema.source_file_id == record.id,
                    SourceSchema.sheet_name == (sheet or ""),
                )
            )
            or 0
        )
        db.query(SourceSchema).filter(
            SourceSchema.source_file_id == record.id, SourceSchema.sheet_name == (sheet or "")
        ).update({"is_active": False})

        non_empty = [(n, vals) for n, vals in rows if not is_blank_row(vals)]
        fields = build_fields(headers, [vals for _, vals in non_empty])
        schema = SourceSchema(
            tenant_id=tenant_id,
            project_id=record.project_id,
            source_file_id=record.id,
            sheet_name=sheet or "",
            version=prev_version + 1,
            fields=fields,
            row_count=len(non_empty),
            column_count=len(headers),
            header_row=header_row,
            is_active=True,
        )
        db.add(schema)
        db.flush()

        batch: list[dict[str, Any]] = []
        for row_number, values in rows:
            data = {headers[i]: (values[i] if i < len(values) else "") for i in range(len(headers))}
            payload = json.dumps(data, ensure_ascii=False, sort_keys=True).encode()
            batch.append(
                {
                    "tenant_id": tenant_id,
                    "project_id": record.project_id,
                    "source_file_id": record.id,
                    "source_schema_id": schema.id,
                    "record_id": uuid.uuid4(),
                    "sheet_name": sheet or "",
                    "row_number": row_number,
                    "data": data,
                    "row_hash": sha256_hex(payload),
                    "is_empty": is_blank_row(values),
                }
            )
            if len(batch) >= 1000:
                db.bulk_insert_mappings(SourceRow, batch)  # type: ignore[arg-type]
                batch.clear()
        if batch:
            db.bulk_insert_mappings(SourceRow, batch)  # type: ignore[arg-type]

        record.encoding = encoding
        record.encoding_confidence = encoding_conf
        record.status = "PARSED"
        created.append(schema)

        audit.log(
            db,
            tenant_id=tenant_id,
            project_id=record.project_id,
            action="file.ingested",
            entity_type="source_schema",
            entity_id=str(schema.id),
            actor=user,
            detail={
                "file": record.original_filename,
                "sheet": sheet,
                "rows": len(non_empty),
                "columns": len(headers),
                "version": schema.version,
            },
            ip=ip,
            user_agent=user_agent,
            request_id=request_id,
        )
    db.flush()
    return created
