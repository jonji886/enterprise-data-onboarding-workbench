#!/usr/bin/env bash
# 每日备份：PostgreSQL 逻辑备份 + 原始文件归档快照
# 用法：PGPASSWORD=xxx ./deploy/backup.sh /backup/edow
set -euo pipefail

TARGET_DIR="${1:-/backup/edow}"
STAMP="$(date '+%Y%m%d-%H%M%S')"
PGHOST="${PGHOST:-127.0.0.1}"
PGUSER="${PGUSER:-edow}"
PGDATABASE="${PGDATABASE:-edow}"
STORAGE_DIR="${STORAGE_DIR:-./backend/storage}"

mkdir -p "$TARGET_DIR"

pg_dump -h "$PGHOST" -U "$PGUSER" -d "$PGDATABASE" --format=custom \
  --file "$TARGET_DIR/edow-$STAMP.dump"

tar -czf "$TARGET_DIR/storage-$STAMP.tar.gz" -C "$(dirname "$STORAGE_DIR")" "$(basename "$STORAGE_DIR")"

# 保留最近 14 天
find "$TARGET_DIR" -name 'edow-*.dump' -mtime +14 -delete
find "$TARGET_DIR" -name 'storage-*.tar.gz' -mtime +14 -delete

echo "backup done: $TARGET_DIR (dump + storage), keep 14 days"
