#!/bin/sh
# 容器入口：迁移数据库 → 可选写入演示种子 → 启动 API
set -e

alembic upgrade head

if [ "${SEED_DEMO_DATA:-false}" = "true" ]; then
  echo "[entrypoint] seeding demo tenant/users/templates"
  python -m app.seed
fi

exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers "${UVICORN_WORKERS:-2}"
