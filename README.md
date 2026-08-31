# Job Agent

Основа автономного Telegram Job Agent.

## Сервисы
- PostgreSQL — состояние пользователей, профилей, вакансий, откликов и подписок
- Redis — очередь/кэш для следующих модулей
- FastAPI — API ядра агента
- n8n — orchestration и интеграции
- Telegram Bot — onboarding и управление агентом

## Локальный запуск
1. Создайте Telegram-бота через @BotFather и получите token.
2. Скопируйте `.env.example` в `.env`.
3. Заполните локальные secrets в `.env`. Не публикуйте token и не коммитьте `.env`.
4. Запустите dev compose:

   `docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build`

5. Проверка:
   - FastAPI: http://localhost:8000/health
   - Swagger: http://localhost:8000/docs
   - n8n: http://localhost:5679
6. Откройте своего Telegram-бота и отправьте `/start`.

Production deployment через Docker Compose, Caddy и HTTPS описан в [DEPLOY.md](DEPLOY.md). Локальный compose не используйте для production.

## Следующий модуль
Resume ingestion: реальное скачивание PDF/DOCX из Telegram, хранение оригинала, извлечение текста, CandidateProfile и onboarding-вопросы.
