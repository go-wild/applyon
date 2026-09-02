# ApplyOn operations

## Runtime status

```sh
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs --tail=100 api bot searcher caddy
curl -fsS https://api.<DOMAIN>/health
curl -I https://app.<DOMAIN>/
```

Только Caddy публикует TCP `80/443`. PostgreSQL, Redis, API, searcher и Mini App доступны внутри Docker network. Searcher не имеет публичного domain. n8n запускается только локальным compose и не входит в production stack.

## Updates

```sh
git pull --ff-only
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml up -d postgres redis
./scripts/migrate.sh
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```

После обновления проверьте health, логи и Mini App. Не используйте `docker compose down -v`.

## GitHub Actions deploy

При настроенном `.github/workflows/applyon.yml` push в `main` автоматически запускает checks и deploy на VPS. Для ручного запуска используйте GitHub Actions → `ApplyOn CI/CD` → `Run workflow`.

Если deploy остановился, проверьте job output и на VPS выполните:

```sh
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs --tail=100 api bot searcher caddy
curl -fsS https://api.<DOMAIN>/health
```

Не храните production `.env` или SSH private key в repository. Перед изменениями схемы сохраните backup; migration runner идемпотентен.

## Rollback basics

Перед рискованным обновлением сохраните PostgreSQL backup. Для отката к известному commit:

```sh
git fetch --tags
git checkout <KNOWN_GOOD_COMMIT>
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```

Если изменялась схема, сначала оцените совместимость migration; rollback базы выполняйте только через проверенный backup.

## Backup and restore

```sh
./scripts/backup-postgres.sh
./scripts/restore-postgres.sh backups/jobagent-<timestamp>.dump
```

Храните копии вне VPS. Restore заменяет объекты базы, поэтому перед ним нужен отдельный backup текущего состояния.

## Security checks

- Production `.env` должен иметь mode `600` и не попадать в Git.
- `MINIAPP_DEV_MODE=false`, `MINIAPP_DEV_CANDIDATE_ID` пустой.
- Telegram Mini App работает через HTTPS и передаёт production `initData`.
- PostgreSQL и Redis не имеют host ports.
- Не записывайте tokens, keys или database passwords в логи/issues.
