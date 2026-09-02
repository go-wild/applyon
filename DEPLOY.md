# ApplyOn: production deployment

Документ описывает подготовку и запуск ApplyOn на VPS. Внешний сервер и GitHub remote в этом этапе не используются.

## 1. Требования к VPS

Нужны Linux VPS с Docker Engine и Docker Compose plugin. Откройте в firewall только TCP `22`, `80` и `443`.

Создайте DNS A-записи на IP VPS:

- `app.<DOMAIN>` — Mini App;
- `api.<DOMAIN>` — API;

Searcher, PostgreSQL и Redis не получают публичных DNS-записей.

## 2. Получение проекта и secrets

```sh
git clone <REPOSITORY_URL> applyon
cd applyon
cp .env.example .env
chmod 600 .env
```

Заполните `.env`:

- `DOMAIN` и `ACME_EMAIL`;
- `TELEGRAM_BOT_TOKEN`;
- `OPENROUTER_API_KEY` и `OPENROUTER_MODEL`;
- `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`;

Для production оставьте:

```dotenv
MINIAPP_DEV_MODE=false
MINIAPP_DEV_CANDIDATE_ID=
```

Не добавляйте `.env` в Git и не передавайте secrets во frontend.

## 3. DNS и запуск

После того как DNS уже указывает на VPS:

```sh
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml up -d postgres redis
./scripts/migrate.sh
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```

Caddy автоматически запросит и продлит Let's Encrypt certificates. Публичные адреса будут доступны только через HTTPS после выпуска certificates.

## 4. Migrations

Production не полагается на `docker-entrypoint-initdb.d`. Для новой и существующей базы используйте отдельный идемпотентный runner, который ведёт таблицу `schema_migrations`:

```sh
chmod +x scripts/migrate.sh
./scripts/migrate.sh
```

Runner применяет migrations по имени в лексикографическом порядке и отмечает успешно применённые версии. Повторный запуск пропускает уже отмеченные migrations.

## 5. Проверка

```sh
docker compose -f docker-compose.prod.yml ps
curl -fsS https://api.<DOMAIN>/health
curl -I https://app.<DOMAIN>/
docker compose -f docker-compose.prod.yml logs --tail=100 api bot searcher caddy
```


## 6. Telegram Mini App

В @BotFather настройте Menu Button или Web App URL на:

```text
https://app.<DOMAIN>/
```

Telegram production flow использует `initData`; dev headers в production отключены.

## 7. Backup PostgreSQL

Из корня проекта на VPS:

```sh
chmod +x scripts/backup-postgres.sh
./scripts/backup-postgres.sh
```

Файл dump появится в `./backups/`. Скопируйте его на отдельное хранилище и периодически проверяйте восстановление. Каталог backups не коммитится.

Восстановление выполняйте только после остановки application writers и проверки backup-файла:

```sh
chmod +x scripts/restore-postgres.sh
./scripts/restore-postgres.sh backups/jobagent-<timestamp>.dump
docker compose -f docker-compose.prod.yml restart api bot searcher
```

Команда `pg_restore --clean` перезаписывает существующие объекты базы. Перед restore сохраните текущий backup.

## 8. Обновление deployment

```sh
git pull --ff-only
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml build
docker compose -f docker-compose.prod.yml up -d
```

## 9. Автоматический GitHub deploy

Файл `.github/workflows/applyon.yml` запускает CI на push/PR и production deploy после успешных проверок. Deploy выполняется на push в `main` или вручную через GitHub Actions `Run workflow`.

В GitHub Secrets добавьте:

- `VPS_HOST` — адрес VPS;
- `VPS_USER` — SSH-пользователь;
- `VPS_APP_DIR` — абсолютный путь к checkout ApplyOn;
- `VPS_SSH_KEY` — приватный deploy key;
- `VPS_KNOWN_HOSTS` — заранее проверенная строка `ssh-keyscan`.

SSH-пользователь должен иметь доступ к Docker и checkout проекта. Production `.env` остаётся только на VPS. Workflow не передаёт server secrets в GitHub job и не создаёт `.env`.

Для первого запуска настройте GitHub Environment `production`; при необходимости включите required reviewers. После этого новый push в `main` автоматически выполнит pull, migrations, Docker build, restart и HTTPS healthcheck.

После обновления проверьте `/health`, status контейнеров и логи. PostgreSQL и Redis volumes не удаляйте при обновлении.
