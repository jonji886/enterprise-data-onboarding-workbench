# 部署辅助

| 文件 | 用途 |
|---|---|
| `../docker-compose.yml` | 单机一键启动（postgres + api + web） |
| `../backend/Dockerfile` | API 镜像：`alembic upgrade head` → 可选 seed → uvicorn |
| `../frontend/Dockerfile` | 多阶段构建 → nginx 静态站点 + `/api` 反代 |
| `backup.sh` | 每日备份：`pg_dump` + 文件归档，保留 14 天 |

## 生产检查

1. `.env`：`AUTH_SECRET` 用 `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` 生成；
   `ALLOW_FAULT_INJECTION=false`；`APP_ENV=prod`。
2. 只暴露 `WEB_PORT`（默认 8080），API 端口按需内网访问。
3. 备份接入 cron：
   ```cron
   0 2 * * * cd /srv/edow && ./deploy/backup.sh /backup/edow >> /var/log/edow-backup.log 2>&1
   ```
4. 恢复：
   ```bash
   pg_restore -h 127.0.0.1 -U edow -d edow --clean --if-exists /backup/edow/edow-<stamp>.dump
   tar -xzf /backup/edow/storage-<stamp>.tar.gz -C /data
   ```
5. 升级：`docker compose pull && docker compose up -d`，API 容器启动时自动执行 Alembic 迁移。
