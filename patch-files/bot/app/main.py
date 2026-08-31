import asyncio
import json
import os
import re
from pathlib import Path

import psycopg
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from docx import Document
from pypdf import PdfReader

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
DATABASE_URL = os.environ["DATABASE_URL"]
RESUME_DIR = Path(os.environ.get("RESUME_DIR", "/data/resumes"))
RESUME_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_EXTRACTED_CHARS = 120_000

dp = Dispatcher()


def normalize_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pdf_text(path: Path) -> str:
    reader = PdfReader(str(path))
    chunks: list[str] = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        if page_text.strip():
            chunks.append(page_text)
    return normalize_text("\n\n".join(chunks))[:MAX_EXTRACTED_CHARS]


def extract_docx_text(path: Path) -> str:
    doc = Document(str(path))
    chunks: list[str] = []
    for paragraph in doc.paragraphs:
        if paragraph.text.strip():
            chunks.append(paragraph.text)
    for table in doc.tables:
        for row in table.rows:
            cells = [normalize_text(cell.text) for cell in row.cells if cell.text.strip()]
            if cells:
                chunks.append(" | ".join(cells))
    return normalize_text("\n".join(chunks))[:MAX_EXTRACTED_CHARS]


def upsert_user(message: Message) -> tuple[int, int]:
    user = message.from_user
    if not user:
        raise RuntimeError("Telegram user is missing")

    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app_users (telegram_user_id, telegram_username, first_name, last_name)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (telegram_user_id)
                DO UPDATE SET
                    telegram_username = EXCLUDED.telegram_username,
                    first_name = EXCLUDED.first_name,
                    last_name = EXCLUDED.last_name,
                    updated_at = NOW()
                RETURNING id
                """,
                (user.id, user.username, user.first_name, user.last_name),
            )
            app_user_id = cur.fetchone()[0]
            full_name = " ".join(x for x in [user.first_name, user.last_name] if x)
            cur.execute(
                """
                INSERT INTO candidate_profiles (telegram_user_id, user_id, full_name)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    telegram_user_id = EXCLUDED.telegram_user_id,
                    full_name = CASE
                        WHEN candidate_profiles.full_name IS NULL OR candidate_profiles.full_name = ''
                        THEN EXCLUDED.full_name
                        ELSE candidate_profiles.full_name
                    END,
                    updated_at = NOW()
                RETURNING id
                """,
                (user.id, app_user_id, full_name),
            )
            candidate_id = cur.fetchone()[0]
        conn.commit()
    return app_user_id, candidate_id


def save_resume(candidate_id: int, filename: str, path: Path, parsed_text: str, file_type: str) -> int:
    metadata = {
        "parser": "local-v1",
        "file_type": file_type,
        "character_count": len(parsed_text),
    }
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE resumes SET is_primary = FALSE WHERE candidate_id = %s",
                (candidate_id,),
            )
            cur.execute(
                """
                INSERT INTO resumes (
                    candidate_id, original_filename, storage_path, parsed_text, parsed_json, is_primary
                )
                VALUES (%s, %s, %s, %s, %s::jsonb, TRUE)
                RETURNING id
                """,
                (candidate_id, filename, str(path), parsed_text, json.dumps(metadata, ensure_ascii=False)),
            )
            resume_id = cur.fetchone()[0]
            cur.execute(
                """
                UPDATE candidate_profiles
                SET profile_json = profile_json || %s::jsonb,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (
                    json.dumps(
                        {
                            "resume_status": "text_extracted",
                            "primary_resume_id": resume_id,
                            "resume_filename": filename,
                        },
                        ensure_ascii=False,
                    ),
                    candidate_id,
                ),
            )
        conn.commit()
    return resume_id


@dp.message(CommandStart())
async def start(message: Message):
    upsert_user(message)
    await message.answer(
        "Я ваш Job Agent.\n\n"
        "Отправьте сюда актуальное резюме в PDF или DOCX. "
        "Я сохраню его, извлеку текст и подготовлю профиль для анализа."
    )


@dp.message(F.document)
async def resume_received(message: Message):
    _, candidate_id = upsert_user(message)
    document = message.document
    filename = document.file_name or "resume"
    lower = filename.lower()

    if not (lower.endswith(".pdf") or lower.endswith(".docx")):
        await message.answer("Принимаю резюме только в PDF или DOCX.")
        return

    if document.file_size and document.file_size > MAX_FILE_BYTES:
        await message.answer("Файл слишком большой. Максимальный размер резюме сейчас — 15 МБ.")
        return

    safe_name = re.sub(r"[^A-Za-zА-Яа-яЁё0-9._ -]+", "_", filename).strip() or "resume"
    user_dir = RESUME_DIR / str(candidate_id)
    user_dir.mkdir(parents=True, exist_ok=True)
    destination = user_dir / f"{document.file_unique_id}_{safe_name}"

    await message.answer("Резюме получил. Извлекаю текст…")

    try:
        await message.bot.download(document, destination=destination)
        if lower.endswith(".pdf"):
            parsed_text = await asyncio.to_thread(extract_pdf_text, destination)
            file_type = "pdf"
        else:
            parsed_text = await asyncio.to_thread(extract_docx_text, destination)
            file_type = "docx"
    except Exception as exc:
        print(f"Resume parse error: {exc!r}")
        await message.answer(
            "Не смог прочитать этот файл. Попробуйте отправить другую версию PDF/DOCX."
        )
        return

    if len(parsed_text) < 80:
        await message.answer(
            "Файл сохранил, но текста почти не извлеклось. Возможно, PDF состоит из сканов. "
            "Отправьте DOCX или текстовый PDF — OCR добавим отдельным fallback-модулем."
        )
        return

    resume_id = save_resume(candidate_id, filename, destination, parsed_text, file_type)
    await message.answer(
        "✅ Резюме сохранено и прочитано.\n\n"
        f"Извлечено примерно {len(parsed_text):,} символов. Resume ID: {resume_id}.\n\n"
        "Следующий шаг — AI разберёт этот текст на опыт, навыки, достижения и факты, "
        "а затем задаст только недостающие вопросы."
    )


@dp.message()
async def fallback(message: Message):
    await message.answer("Отправьте резюме в PDF или DOCX.")


async def main():
    bot = Bot(BOT_TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
