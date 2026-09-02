import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")
os.environ.setdefault("RESUME_DIR", str(Path(tempfile.gettempdir()) / "applyon-bot-tests"))
sys.path.insert(0, str(Path(__file__).parents[1]))

try:
    import aiogram  # noqa: F401
    import docx  # noqa: F401
except ModuleNotFoundError as exc:
    raise unittest.SkipTest(f"bot runtime dependency is unavailable: {exc.name}")

from app.main import _decision_questions, normalize_remote_only_answer


class OnboardingTests(unittest.TestCase):
    def test_remote_answers_are_tri_state(self):
        self.assertIs(normalize_remote_only_answer("удаленная работа"), True)
        self.assertIs(normalize_remote_only_answer("гибрид"), False)
        self.assertIsNone(normalize_remote_only_answer("не знаю"))

    def test_decision_questions_prioritize_search_critical_fields(self):
        result = _decision_questions({}, [], [
            {"key": "work_authorization", "question": "Разрешение?"},
            {"key": "work_format", "question": "Формат?"},
            {"key": "minimum_income", "question": "Минимум?"},
        ])
        self.assertEqual([item["key"] for item in result], ["work_format", "minimum_income", "work_authorization"])


if __name__ == "__main__":
    unittest.main()
