#!/bin/sh
# 容器入口：迁移数据库 → （可选）写入演示种子 → 启动 API
# 生产默认不写种子；APP_ENV=prod + SEED_DEMO_DATA=true 会被配置自检拒绝启动。
set -e

alembic upgrade head

if [ "${SEED_DEMO_DATA:-false}" = "true" ]; then
  echo "[entrypoint] SEED_DEMO_DATA=true → 写入演示租户/用户/模板（APP_ENV=${APP_ENV:-development}）"
  python -m app.seed
else
  echo "[entrypoint] 跳过演示种子；首次部署请显式初始化管理员："
  echo "  echo '<口令>' | python -m app.cli.create_admin --tenant <租户> --email <邮箱> --password-stdin"
fi

exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers "${UVICORN_WORKERS:-2}"
