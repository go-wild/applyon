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

from app.main import _decision_questions


class OnboardingFlowTests(unittest.TestCase):
    def test_known_fact_is_removed_from_deferred_questions(self):
        result = _decision_questions(
            {"remote_only": True},
            [],
            [
                {"key": "work_format", "question": "Формат?"},
                {"key": "minimum_income", "question": "Минимум?"},
            ],
        )
        self.assertEqual([item["key"] for item in result], ["minimum_income"])


if __name__ == "__main__":
    unittest.main()
